"""Background helper: receives a timeline from Resolve, opens the editor, then finishes teasers."""
import base64
import ctypes
import json
import os
import re
import shutil
import tempfile
import sys
import threading
import queue
import time
import traceback
import tkinter as tk
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from tkinter import messagebox, ttk

import detection as d
import media
import textplus
import theme
from editor import Editor
import updater
from media import Cancelled, clip_complete, finish_full, frame_count, make_teaser, resource_path, video_size
from thumbnail import deal_titles, for_job, load_titles, render as render_thumbnail

PRESET = 'Audio Sections High'
SETTINGS_SCHEMA = 2      # bump when cutting defaults change, so saved old values are reset


def home_directory():
    return Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent / 'test-output/native-worker'


def read_pref(path, key):
    try:
        text = Path(path).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    match = re.search(r'\b' + re.escape(key) + r'\s*=\s*"([A-Za-z0-9+/=]+)"', text)
    if not match:
        return None
    try:
        value = json.loads(base64.b64decode(match.group(1), validate=True))
        return value if isinstance(value, dict) else None
    except ValueError:
        return None


def resolve_heartbeat(path):
    try:
        match = re.search(r'AudioSectionsHeartbeatV1\s*=\s*(\d+)', Path(path).read_text(encoding='utf-8', errors='replace'))
    except OSError:
        return 0
    return int(match.group(1)) if match else 0


def lua_value(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, dict):
        return '{' + ','.join(f'[{lua_value(str(k))}]={lua_value(v)}' for k, v in value.items()) + '}'
    if isinstance(value, (list, tuple)):
        return '{' + ','.join(lua_value(v) for v in value) + '}'
    return '"' + ''.join('\\' + ch if ch in '"\\' else f'\\{ord(ch):03d}' if ord(ch) < 32 else ch
                         for ch in str(value)) + '"'


def atomic_text(path, text):
    path = Path(path)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(text, encoding='utf-8')
    for attempt in range(10):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.01)


def write_state(home, request_id, status, **fields):
    atomic_text(Path(home) / 'state.lua', 'return ' + lua_value(dict(id=request_id, status=status, **fields)) + '\n')


def log(home, message):
    # Plain run log in the install folder, for checking what happened after a render.
    try:
        with open(Path(home) / 'log.txt', 'a', encoding='utf-8') as handle:
            handle.write(datetime.now().strftime('%Y-%m-%d %H:%M:%S  ') + message + '\n')
    except OSError:
        pass


def result_key(result):
    """Identity of one message from Resolve: commands in one session share an id, so status and seq count too."""
    return result and (result.get('id'), result.get('status'), result.get('seq'), result.get('progress'))


def project_key(request):
    """Resolve's project id survives renames; older Resolve scripts only send the name."""
    return request.get('project_id') or request.get('project') or ''


def pieces_of(timeline):
    """Clips of a reviewed cuts timeline: enabled items on its first non-empty track (video first), with markers."""
    track = next((t for k in ('video', 'audio') for t in timeline[k] if t['items']), None)
    items = [i for i in (track['items'] if track else []) if i.get('enabled', True)]
    return d.pieces_from(items, timeline.get('markers') or [], int(timeline['start']), d.parse_fps(timeline['fps']))


def finish_clip(batch, job, cancel=None, home=None, tell=lambda step: None):
    """Cut one teaser from its rendered full clip, then finish the clip (fade-out, thumbnail). Returns a warning or None.
    With a thumbnail, both files open on it for the clip's chosen seconds and get it as their cover (saved beside them
    as .png only if asked); the teaser shows "TEASER: N", the full clip only if asked. `tell` hears each step begin."""
    fps, output = Fraction(batch['fps']), Path(batch['output'])
    full = output / (job['name'] + '.mp4')
    if not full.is_file():
        raise ValueError(f'Resolve did not produce {full.name}.')
    frames = frame_count(full)
    thumb, seconds = batch.get('thumb'), job.get('thumb_seconds', 0)
    # The thumbnail pictures are kept beside the videos only if asked; otherwise they only feed the encodes.
    folder = Path(tempfile.mkdtemp(prefix='audio-sections-thumbs-')) if thumb and not thumb.get('save_png') else output
    try:
        return _finish_clip(batch, job, full, frames, fps, output, thumb, seconds, folder, cancel, home, tell)
    finally:
        if folder != output:
            shutil.rmtree(folder, ignore_errors=True)


def _finish_clip(batch, job, full, frames, fps, output, thumb, seconds, folder, cancel=None, home=None, tell=lambda step: None):
    teaser_thumb = full_thumb = None
    # The audio visualizer: on every clip, or only where the thumbnail stands in for the video.
    wanted = batch.get('visualizer', 'off')
    lined = wanted == 'all' or (wanted == 'still' and thumb and job.get('thumb_all'))
    if thumb:
        tell('drawing its thumbnail')
        width, height = video_size(full)
        from visualizer import area
        label = job.get('label') or ('' if job.get('whole') else f"TEASER: {job['teaser_index']}")
        layout = for_job(job.get('layout') or thumb.get('layout'), job)
        teaser_thumb, full_thumb = folder / (job['teaser'] + '.png'), folder / (job['name'] + '.png')
        fonts = dict(font_path=thumb.get('title_font') or None, label_font=thumb.get('label_font') or None,
                     layout=layout, logo=thumb.get('logo') or None, character=job.get('character') or None,
                     clear=area(width, height, batch.get('visualizer_style')) if lined else None)   # text stays clear of it
        background = job.get('background') or thumb['background']
        if not job.get('skip_teaser'):
            render_thumbnail(background, job.get('title', ''), label, width, height, **fonts).save(teaser_thumb)
        render_thumbnail(background, job.get('title', ''), label if thumb.get('full_label') or job.get('whole') else '',
                         width, height, **fonts).save(full_thumb)
    teaser = output / (job['teaser'] + '.mp4')
    scratch = strip = subs = None
    if lined or batch.get('subtitles'):
        scratch = Path(tempfile.mkdtemp(prefix='audio-sections-extras-'))
        width, height = video_size(full)
    try:
        if lined:
            from visualizer import render_strip
            tell('drawing the visualizer')
            strip = render_strip(full, scratch / 'strip.mkv', width, height, fps, cancel, batch.get('visualizer_style'))
        if batch.get('subtitles'):
            # Words are recognised from the untouched clip and burned into it and its teaser, above the visualizer.
            import subtitles
            tell('listening for subtitles')
            words, sounds = subtitles.transcribe(full, home, cancel)
            if words or sounds:
                subs = scratch / 'subs.ass'
                colour = for_job(job.get('layout') or (thumb or {}).get('layout'), job)['title']['fill'] if thumb else '#fe4ec8'
                subtitles.write(words, subs, width, height, lift=lift_for(strip, width, height, batch) if strip else 0, highlight=colour,
                                font_path=(thumb or {}).get('title_font') or None, sounds=sounds,
                                look=textplus.read(batch['subtitle_style']) if batch.get('subtitle_style') else None,
                                colours=batch.get('subtitle_colours'), place=batch.get('subtitle_place'))
        if not job.get('skip_teaser'):      # the whole-timeline clip only gets a teaser when asked
            tell('making its teaser')
            make_teaser(full, teaser, job.get('teaser_frames', batch['teaser_frames']), fps, batch['fade'], teaser_thumb,
                        seconds, cancel=cancel, strip=strip, subs=subs,
                        intro=batch.get('intro') if batch.get('intro_teasers') else None)
        # After the teaser, so the teaser is cut from the untouched clip.
        tell('finishing the video')
        try:
            finish_full(full, frames or job['frames'], fps, batch.get('clip_fade', 0), full_thumb, seconds, cancel=cancel,
                        strip=strip, subs=subs, intro=batch.get('intro') if batch.get('intro_videos') else None)
        except Cancelled:
            teaser.unlink(missing_ok=True)      # stopped halfway: without its teaser the clip is offered again, whole
            raise
    finally:
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)
    if frames is not None and frames != job['frames']:
        return f"{full.name}: {frames} frames rendered, {job['frames']} expected."


def lift_for(strip, width, height, batch):
    """How far subtitles move up: past the visualizer when it runs along the bottom."""
    from visualizer import area, look_of
    return area(width, height, batch.get('visualizer_style'))[3] if look_of(batch.get('visualizer_style'))['edge'] == 'bottom' else 0


QUEUED_NOTE = ('\n\nAudio Sections opens in Resolve when these are done. Click Stop to open it now; '
               'clips left unfinished are offered again.')


def timeline_key(request):
    """Teasers are counted per project and timeline; a cuts timeline counts toward the timeline it came from."""
    name = request['timeline']['name']
    while re.search(r' \(cuts( \d+)?\)$', name):
        name = re.sub(r' \(cuts( \d+)?\)$', '', name)
    return f'{project_key(request)}|{name}'


class Worker:
    def __init__(self, home):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True)
        preset = resource_path(f'integration/{PRESET}.xml')
        if preset.is_file():
            shutil.copyfile(preset, self.home / f'{PRESET}.xml')
        self.settings_file = self.home / 'settings.json'
        try:
            self.settings = json.loads(self.settings_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            self.settings = {}
        if self.settings.get('schema') != SETTINGS_SCHEMA:
            # Cutting defaults changed: drop saved cutting values once, keep track roles.
            self.settings = dict(roles=self.settings.get('roles', {}), schema=SETTINGS_SCHEMA)
        self.prefs = Path(os.environ['APPDATA']) / 'Blackmagic Design/DaVinci Resolve/Support/Fusion/Profiles/Default/Fusion.prefs'
        self.seen = (read_pref(self.prefs, 'AudioSectionsRequestV2') or {}).get('id')
        self.result_seen = result_key(read_pref(self.prefs, 'AudioSectionsResultV1'))
        self.request = self.batch = self.editor = self.record = None
        self.seq, self.waiting = 0, None
        self.queued_note, self.queued_request = '', None
        try:        # timelines added to the queue wait here (and survive a helper restart) until one Render starts them
            self.queue = json.loads((self.home / 'queue.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            self.queue = []
        self.batches, self.installing = [], False
        self.stage = 'idle'     # idle → editing → rendering → teasers → idle
        self.cancel = threading.Event()
        self.events = queue.Queue()
        self.root = tk.Tk()
        self.root.withdraw()
        theme.apply(self.root, self.settings.get('dark', False))
        self.window = tk.Toplevel(self.root)
        self.window.title('Audio Sections')
        self.window.minsize(480, 210)      # grows with a long message, so the button stays in view
        self.window.resizable(False, False)
        self.window.withdraw()
        self.window.protocol('WM_DELETE_WINDOW', self.close_window)
        frame = ttk.Frame(self.window, padding=24)
        frame.pack(fill='both', expand=True)
        self.title = tk.StringVar()
        self.message = tk.StringVar()
        ttk.Label(frame, textvariable=self.title, font=('Segoe UI', 16, 'bold')).pack(anchor='w')
        ttk.Label(frame, textvariable=self.message, wraplength=430).pack(anchor='w', pady=(10, 16))
        self.progress = ttk.Progressbar(frame, maximum=100)
        self.progress.pack(fill='x')
        # What is being done right now, with a bar that keeps moving: one step can take minutes without the count changing.
        self.doing = tk.StringVar()
        self.activity = ttk.Frame(frame)
        ttk.Label(self.activity, textvariable=self.doing, wraplength=430).pack(anchor='w', pady=(12, 4))
        self.moving = ttk.Progressbar(self.activity, maximum=100)
        self.moving.pack(fill='x')
        self.button = ttk.Button(frame, text='Stop', command=self.stop)
        self.button.pack(anchor='e', pady=(14, 0))
        self.root.after(250, self.poll)
        threading.Thread(target=self.check_updates, daemon=True).start()
        threading.Thread(target=self.beat, daemon=True).start()

    def check_updates(self):
        # Offline or rate-limited checks just try again later; scans never wait on the network.
        while True:
            try:
                found = updater.latest()
                if found:
                    self.events.put(('update', found))
            except Exception:
                pass
            time.sleep(6 * 3600)

    def offer_update(self, found):
        self.show('Update available', f"Audio Sections {found['version']} is ready (you have {updater.VERSION}). "
                  'Updating takes a few seconds; close this window to update later.', 0,
                  ('Update', lambda: self.install_update(found)))

    def check_now(self):
        """The window's Check for updates button: ask GitHub straight away, off the window's thread."""
        if self.editor:
            self.editor.status.set('Checking for updates…')
            self.editor.outside = None
        def work():
            try:
                self.events.put(('checked', updater.latest()))
            except Exception as error:
                self.events.put(('checked', f'Could not reach GitHub: {error}'))
        threading.Thread(target=work, daemon=True).start()

    def answer_check(self, found):
        editor = self.editor
        parent = editor.win if editor else self.window
        if editor:
            editor.status.set('')
            editor.outside = False
        if isinstance(found, str):
            return messagebox.showerror('Check for updates', found, parent=parent)
        if not found:
            # Check for updates also fetches what the app needs beyond itself: the subtitle program and speech model.
            import subtitles
            if subtitles.ready(self.home) and subtitles.sounds_ready(self.home):
                return messagebox.showinfo('Check for updates', f'You have the latest version ({updater.VERSION}), and the '
                                           'subtitle engine is installed.', parent=parent)
            if getattr(self, 'speech_busy', False):
                return messagebox.showinfo('Check for updates', 'The subtitle engine is still downloading.', parent=parent)
            if messagebox.askyesno('Check for updates', f'You have the latest version ({updater.VERSION}).\n\nSubtitles need a '
                                   'one-time download: the speech program (44 MB), the speech model (3.1 GB) and the sound tagger for laughs, '
                                   'moans and the like (80 MB). What is already here is not downloaded again.\n\n'
                                   'Download them now? You can keep working meanwhile.', parent=parent):
                self.download_speech()
            return
        if messagebox.askyesno('Update available', f"Audio Sections {found['version']} is available (you have "
                               f"{updater.VERSION}).\n\nUpdate now? This closes this window and restarts the helper; "
                               'anything already in Resolve, such as a cuts timeline, stays.', parent=parent):
            if editor and self.stage == 'editing':
                editor.close_quietly()
                self.cancelled()          # lets the waiting Resolve script finish cleanly
            self.install_update(found)

    def get_speech(self, ask=True):
        """From the window: download the subtitle engine (asking first). True if a download is running."""
        if getattr(self, 'speech_busy', False):
            if self.editor:
                self.editor.status.set('The subtitle engine is still downloading…')
            return True
        parent = self.editor.win if self.editor else self.window
        if ask and not messagebox.askyesno('Subtitles', 'Subtitles need a one-time download: the speech program (44 MB), the '
                                           'speech model (3.1 GB) and the sound tagger (80 MB). Anything already here is not '
                                           'downloaded again.\n\nDownload it now? You can keep working meanwhile.', parent=parent):
            return False
        self.download_speech()
        return True

    def download_speech(self):
        self.speech_busy = True
        log(self.home, 'downloading the speech program and model for subtitles')
        def work():
            import subtitles
            try:
                subtitles.ensure(self.home, lambda message, fraction: self.events.put(('speech', message, fraction)))
                self.events.put(('speech_done', 'The subtitle engine is installed. Tick Add subtitles to use it.'))
            except Exception as error:
                self.events.put(('speech_done', f'The subtitle download stopped: {error} Click Check for updates to resume it.'))
        threading.Thread(target=work, daemon=True).start()

    def install_update(self, found):
        self.stage = 'updating'
        self.show('Updating', f"Downloading Audio Sections {found['version']}…", 0, ('Close', self.window.withdraw))
        def work():
            try:
                updater.apply(found, self.home)
                self.events.put(('updated', None))
            except Exception as error:
                self.events.put(('error', f'Could not update: {error}'))
        threading.Thread(target=work, daemon=True).start()

    def show(self, title, message, progress=0, button=('Stop', None)):
        self.title.set(title)
        self.message.set(message)
        self.progress['value'] = progress
        self.button.configure(text=button[0], command=button[1] or self.stop)
        self.window.deiconify()
        self.window.lift()

    def show_activity(self):
        """The moving bar, while clips are rendered or finished or an update is fetched."""
        if self.stage in ('rendering', 'teasers', 'updating') or self.installing:
            theme.show_share(self.moving, None)
            if not self.activity.winfo_manager():
                self.activity.pack(fill='x', before=self.button)
        elif self.activity.winfo_manager():
            self.activity.pack_forget()
            theme.show_share(self.moving, 0)
            self.doing.set('')

    def done(self, title, message, folder=None):
        self.stage = 'idle'
        self.show(title, message, 100 if folder else 0,
                  ('Open export folder', lambda: os.startfile(folder)) if folder else ('Close', self.window.withdraw))

    def stop(self):
        self.cancel.set()
        if self.request:
            write_state(self.home, self.request['id'], 'cancelled', cancel=True)
        self.message.set('Stopping…')

    def close_window(self):
        self.window.withdraw()

    def cuts_registry(self):
        try:
            return json.loads((self.home / 'cuts.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}

    def unfinished_batch(self, request):
        """The last batch rendered from this same timeline (unchanged) if some of its clips never finished:
        (batch file, saved batch, jobs Resolve must render, jobs that only need their teaser)."""
        name, timeline = request['timeline']['name'], request['timeline']
        for path in sorted((self.home / 'batches').glob('2*.json'), reverse=True)[:20]:
            try:
                saved = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            batch, earlier = saved.get('batch'), saved.get('request') or {}
            if not batch or 'jobs' not in batch or saved.get('resumed'):
                continue
            rendered_from = batch.get('timeline') or earlier.get('timeline', {}).get('name')
            if project_key(earlier) != project_key(request) or rendered_from != name:
                continue
            if batch.get('timeline') is None and (earlier['timeline'].get('start'), earlier['timeline'].get('end')) != \
                    (timeline.get('start'), timeline.get('end')):
                return None
            output = Path(batch['output'])
            render = [j for j in batch['jobs'] if not clip_complete(output / (j['name'] + '.mp4'), j['frames'])]
            finish = [j for j in batch['jobs'] if j not in render and not j.get('skip_teaser')
                      and not (output / (j['teaser'] + '.mp4')).exists()]
            return (path, saved, render, finish) if render or finish else None
        return None

    def offer_resume(self, request):
        found = self.unfinished_batch(request)
        if not found:
            return False
        path, saved, render, finish = found
        count = len(render) + len(finish)
        if not messagebox.askyesno('Finish the last batch?', f'{count} clip(s) from your last render of '
                                   f'"{request["timeline"]["name"]}" did not finish ({", ".join(j["name"] for j in render + finish)}).'
                                   '\n\nRender and finish them now, with the same names, titles and thumbnails?',
                                   parent=self.window):
            saved['resumed'] = 'declined'
            path.write_text(json.dumps(saved, indent=1), encoding='utf-8')
            return False
        saved['resumed'] = 'yes'
        path.write_text(json.dumps(saved, indent=1), encoding='utf-8')
        self.request, self.seen, self.seq, self.waiting = request, request['id'], 0, None
        self.cancel.clear()
        output = Path(saved['batch']['output'])
        for job in render:       # a clip cut off by a crash cannot be read; Resolve renders it again from the start
            partial = output / (job['name'] + '.mp4')
            if partial.is_file() and frame_count(partial) is None:
                partial.unlink()
        order = {j['name']: n for n, j in enumerate(saved['batch']['jobs'])}
        batch = dict(saved['batch'], jobs=sorted(render + finish, key=lambda j: order[j['name']]))
        log(self.home, f"resuming: render {', '.join(j['name'] for j in render) or 'nothing'}; "
            f"finish {', '.join(j['name'] for j in finish) or 'nothing'}")
        self.render(batch, render=[j['name'] for j in render])
        return True

    def open_editor(self, request):
        try:
            if self.offer_resume(request):
                return
        except Exception:
            log(self.home, 'resume check failed:\n' + traceback.format_exc())
        self.request, self.seen, self.stage, self.seq, self.waiting = request, request['id'], 'editing', 0, None
        self.cancel.clear()
        self.window.withdraw()
        write_state(self.home, request['id'], 'editing')
        try:
            # A cuts timeline made earlier opens with its pieces as the clips, and its saved name and folder.
            record = self.cuts_registry().get(request['timeline']['name'])
            pieces = record and pieces_of(request['timeline'])
            # Only a real cuts timeline of this project opens that way: a new timeline that merely reuses an old
            # cuts timeline's name (one uncut recording, or another project's) is cut automatically like any other.
            if record and (len(pieces) < 2 or record.get('project', project_key(request)) != project_key(request)):
                log(self.home, f"ignoring a stale cuts record for \"{request['timeline']['name']}\"")
                record = pieces = None
            # The project has the authority over clip name and folder: what was last used in this project wins
            # over a cuts timeline's record; a project's first run is named after the project.
            remembered = self.settings.get('projects', {}).get(project_key(request), {})
            # Each timeline keeps its own file name and folder once it has been rendered or queued.
            own = self.settings.get('timelines', {}).get(timeline_key(request), {})
            names = {**(record or {}), **remembered, **own}
            others = [k for k in self.settings.get('timelines', {}) if k.startswith(project_key(request) + '|')]
            if not own and others:
                # Another timeline of this project already has its own name and folder: start this one under its
                # own name, in its own folder beside it, so two timelines never land on each other's files.
                label = re.sub(r'[\\/:*?"<>|]', ' ', request['timeline']['name']).strip() or 'Timeline'
                names['stem'] = label
                if remembered.get('output'):
                    names['output'] = str(Path(remembered['output']).parent / label)
            waiting = [b for b in self.queue if b['project'] == project_key(request)]
            names['queue'] = [f"{b['source_timeline']} → {b['output']}" for b in waiting
                              if b['source_timeline'] != request['timeline']['name']]
            names['queued_files'] = [str(Path(b['output']) / n).lower() for b in waiting for j in b['jobs']
                                     for n in (j['name'], j['teaser'])]
            names.setdefault('stem', request.get('project') or '')
            names['teaser_next'] = self.settings.get('teaser_counts', {}).get(timeline_key(request), 0) + 1
            self.editor = Editor(self.root, request, self.settings, self.render, self.cancelled, self.send,
                                 pieces=pieces, defaults=names, home=self.home,
                                 check_updates=self.check_now, clear_queue=self.clear_queue, get_speech=self.get_speech)
        except Exception as error:
            write_state(self.home, request['id'], 'error', message=f'Could not read the timeline: {error}')
            self.done('Could not open', str(error))

    def send(self, command, record=None):
        """A command from the open window to the waiting Resolve script; its reply goes back to the window."""
        if record:
            self.remember_project(record['stem'], record['output'])
        if command['action'] == 'cuts':      # keep what was asked for, to check against Resolve later
            batches = self.home / 'batches'
            batches.mkdir(exist_ok=True)
            stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
            (batches / f'{stamp} cuts.json').write_text(json.dumps(dict(request=self.request, command=command), indent=1),
                                                        encoding='utf-8')
        self.seq += 1
        self.waiting, self.record = time.time(), record
        write_state(self.home, self.request['id'], 'ready', seq=self.seq, **command)
        log(self.home, f"sent {command['action']} to Resolve")

    def reply(self, result):
        self.waiting = None
        if result['status'] == 'undone':
            registry = self.cuts_registry()
            registry.pop(result['timeline'], None)
            atomic_text(self.home / 'cuts.json', json.dumps(registry, indent=1))
            if result.get('ended'):
                write_state(self.home, self.request['id'], 'cancelled')
                self.stage, self.editor = 'idle', None
                self.done('Cuts timeline deleted', result.get('message', ''))
        if result['status'] == 'cuts_ready' and self.record:
            registry = self.cuts_registry()
            registry[result['timeline']] = dict(self.record, project=project_key(self.request))
            atomic_text(self.home / 'cuts.json', json.dumps(registry, indent=1))
        log(self.home, f"Resolve: {result['status']} {result.get('message', '')}")
        if self.editor:
            self.editor.on_result(result)

    def cancelled(self):
        write_state(self.home, self.request['id'], 'cancelled')
        self.stage, self.editor = 'idle', None

    def remember_project(self, stem, output, thumb=None):
        remembered = self.settings.setdefault('projects', {}).setdefault(project_key(self.request), {})
        remembered.update(stem=stem, output=output)
        self.settings.setdefault('timelines', {})[timeline_key(self.request)] = dict(stem=stem, output=output)
        if thumb:
            remembered.update(thumb_background='|'.join(thumb.get('backgrounds') or [thumb['background']]),
                              thumb_characters='|'.join(thumb.get('characters') or []),
                              thumb_title_colors=' '.join(thumb.get('title_colors') or []), thumb_titles=thumb['titles'],
                              thumb_seconds=thumb['seconds'], thumb_full_label=thumb['full_label'],
                              title_font=thumb.get('title_font', ''), label_font=thumb.get('label_font', ''),
                              thumb_logo=thumb.get('logo', ''), thumb_layout=thumb.get('layout'),
                              thumb_save_png=thumb.get('save_png', False))
        try:
            self.settings_file.write_text(json.dumps(self.settings, indent=2), encoding='utf-8')
        except OSError:
            pass

    def save_queue(self):
        atomic_text(self.home / 'queue.json', json.dumps(self.queue, indent=1))

    def clear_queue(self):
        self.queue = [b for b in self.queue if b['project'] != project_key(self.request)]
        self.save_queue()

    def render(self, batch, render=None):
        """Render the batch (with every timeline of this project waiting in the queue before it), or only add it to
        the queue. `render` limits what Resolve renders (a resumed batch whose other clips only need their teasers)."""
        self.editor = None
        self.prepare(batch, render)
        if batch.pop('queue_only', False):
            same = (batch['project'], batch['source_timeline'])
            self.queue = [b for b in self.queue if (b['project'], b['source_timeline']) != same] + [batch]
            self.save_queue()
            write_state(self.home, self.request['id'], 'cancelled')        # this run of the Resolve script is over
            waiting = [b['source_timeline'] for b in self.queue if b['project'] == batch['project']]
            log(self.home, f"queued {len(batch['jobs'])} clips of {batch['source_timeline']} -> {batch['output']}")
            return self.done('Added to the queue', f"{len(waiting)} timeline(s) waiting: {', '.join(waiting)}.\n\nOpen the "
                             'next timeline in Resolve and run Audio Sections. Render there starts the whole queue; Add to '
                             'queue keeps collecting.')
        waiting = [b for b in self.queue if b['project'] == batch['project']] if render is None else []
        self.queue = [b for b in self.queue if b not in waiting]
        self.save_queue()
        self.start(waiting + [batch], render)

    def prepare(self, batch, render=None):
        """Settle a batch's TEASER numbers and titles, remember its settings and save it for a later resume."""
        batch.update(project=project_key(self.request),
                     source_timeline=batch.get('timeline') or self.request['timeline']['name'])
        if not batch.get('timeline'):       # rendered from the scanned timeline: its length must still match later
            batch.update(t_start=int(self.request['timeline']['start']), t_end=int(self.request['timeline']['end']))
        if batch.get('thumb'):
            # Next "TEASER: N" numbers for this timeline, and one title per clip pair from the titles file.
            counts = self.settings.setdefault('teaser_counts', {})
            key = timeline_key(self.request)
            if not all('teaser_index' in job for job in batch['jobs']):     # reviewed jobs already carry them
                titles = deal_titles(load_titles(batch['thumb']['titles']), len(batch['jobs'])) if batch['thumb']['titles'] else []
                for n, job in enumerate(batch['jobs']):
                    job.update(teaser_index=None if job.get('whole') else counts.get(key, 0) + n + 1,
                               title=titles[n] if n < len(titles) else '')
            counts[key] = max([job['teaser_index'] for job in batch['jobs'] if not job.get('whole')]
                              + ([counts[key]] if render is not None and key in counts else []), default=counts.get(key, 0))
        self.remember_project(batch['stem'], batch['output'], batch.get('thumb'))     # also saves the other settings
        batches = self.home / 'batches'
        batches.mkdir(exist_ok=True)
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
        (batches / f'{stamp}.json').write_text(json.dumps(dict(request=self.request, batch=batch), indent=1), encoding='utf-8')

    def start(self, batches, render=None):
        """Send every clip of these batches to Resolve as one render (the last batch is the open timeline's; the
        others name their own timeline and folder) and start finishing them."""
        batch = batches[-1]
        self.batches, self.batch, self.stage = batches, batch, 'rendering'
        self.all_jobs = [j for b in batches for j in b['jobs']]
        for n, job in enumerate(self.all_jobs):
            job['id'] = str(n)          # names can repeat across timelines; Resolve reports finished clips by this
        jobs = []
        for b in batches:
            place = dict(output=Path(b['output']).as_posix())
            if b is not batch:
                place.update(timeline=b['source_timeline'], **{k: b[k] for k in ('t_start', 't_end') if k in b})
            jobs += [dict(place, id=j['id'], name=j['name'], mark_in=j['mark_in'], mark_out=j['mark_out']) for j in b['jobs']
                     if b is not batch or render is None or j['name'] in render]
        self.seq += 1
        target = {'timeline': batch['timeline']} if batch.get('timeline') else {}
        if jobs:
            write_state(self.home, self.request['id'], 'ready', seq=self.seq, action='render', preset=PRESET,
                        output=Path(batch['output']).as_posix(), jobs=jobs, **target)
        else:
            write_state(self.home, self.request['id'], 'cancelled')       # nothing for Resolve; only teasers to make
        self.last_update = time.time()
        self.finished_names, self.render_over, self.render_problem, self.teasers_made = set(), False, '', 0
        self.render_over_at = self.last_growth = 0.0
        self.queued_note = ''
        self.doing.set('Waiting for the first clip from Resolve…')
        self.resolve_states, self.resolve_restarts = '', 0
        threading.Thread(target=self.make_teasers, args=(batches,), daemon=True).start()
        if not jobs:
            self.finished_names.update(j['id'] for j in self.all_jobs)
            self.end_render()
            return
        self.swapped = [j['name'] for b in batches for j in b['jobs'] if j.get('thumb_all') and b.get('thumb')]
        if self.swapped:
            log(self.home, f"thumbnail as the whole video: {', '.join(self.swapped)}")
        if any(b.get('gpu') for b in batches):
            log(self.home, f"graphics card encoding: {(media.gpu_encoder() or ['not available, using the processor'])[0]}")
        for b in batches:
            log(self.home, f"render requested: {', '.join(j['name'] for j in b['jobs'])} from "
                f"{b['source_timeline']} -> {b['output']}")
        self.show('Rendering your clips', f'Queuing {len(jobs)} clips in Resolve…')

    def make_teasers(self, batches):
        """Teaser worker: finishes the clips in render order, each as soon as it is ready: Resolve reported it
        finished, or its file is complete. Resolve's messages are not needed (they once stopped arriving mid-batch),
        so clips keep getting teasers while Resolve renders even if the script in Resolve has given up."""
        warnings = []
        try:
            if any(b.get('subtitles') for b in batches):
                import subtitles
                if not (subtitles.ready(self.home) and subtitles.sounds_ready(self.home)):       # first use: fetch them
                    log(self.home, 'downloading the speech program and model for subtitles')
                    subtitles.ensure(self.home, lambda message, fraction: self.events.put(('speech', message, fraction)), self.cancel)
            for batch, job in [(b, j) for b in batches for j in b['jobs']]:
                media.use_gpu = bool(batch.get('gpu'))
                full = Path(batch['output']) / (job['name'] + '.mp4')
                if not self.wait_for_clip(job, full):
                    if self.cancel.is_set():
                        break
                    warnings.append(f"{job['name']}: not rendered")
                    log(self.home, f"skipped {job['name']}: Resolve did not finish it")
                    continue
                self.events.put(('teaser', job['name']))
                try:
                    warning = finish_clip(batch, job, self.cancel, self.home,
                                          lambda step, name=job['name']: self.events.put(('doing', f'{name}: {step}…')))
                except Cancelled:
                    break
                except Exception as error:      # one bad clip must not stop the teasers of the rest
                    warning = f"{job['name']}: {error}"
                    log(self.home, f'teaser failed: {warning}')
                warnings += [warning] if warning else []
                self.events.put(('teaser_done', job['teaser']))
                self.events.put(('doing', 'Waiting for the next clip from Resolve…'))
        except Exception as error:
            self.events.put(('error', f'{error}\n{traceback.format_exc()}'))
            return
        self.events.put(('finished', warnings))

    def wait_for_clip(self, job, full, poll=2.0, patience=180.0):
        """Wait until a clip is ready. Once rendering is over (or Resolve is gone), give up when no clip file has
        grown for `patience` seconds, so after a crash the clips that never rendered are skipped quickly."""
        size = None
        while not self.cancel.is_set():
            if job['id'] in self.finished_names:
                return True
            now = full.stat().st_size if full.is_file() else None
            if now and now == size and clip_complete(full, job['frames']):
                return True
            if now != size:
                self.last_growth = time.time()
            size = now
            if self.render_over and time.time() - max(self.last_growth, self.render_over_at) >= patience:
                return False
            time.sleep(poll)
        return False

    def end_render(self, problem=''):
        """Resolve is done (or gone): finish the clips that rendered, then report."""
        self.render_over, self.render_problem, self.stage = True, problem, 'teasers'
        self.render_over_at = time.time()
        count = len(self.all_jobs)
        self.show('Making teasers', f'{self.teasers_made} of {count} teasers made…{self.queued_note}',
                  self.teasers_made / count * 100)

    def resolve_restarted(self):
        """Audio Sections was started again in Resolve while this helper was still on an earlier run. Only one
        script runs at a time, so the earlier one is gone (Resolve crashed or was closed): let go of it so the new
        run can open instead of waiting on a dead one."""
        log(self.home, f'Audio Sections was started again in Resolve during "{self.stage}"; the earlier run is gone')
        if self.stage == 'editing':
            if self.editor:
                self.editor.close_quietly()
            self.editor, self.stage = None, 'idle'
        elif self.stage == 'rendering':
            self.queued_note = QUEUED_NOTE
            self.end_render('Resolve was closed or crashed before every clip was rendered.')
        elif self.stage == 'teasers':
            self.queued_note = QUEUED_NOTE
            self.message.set(self.message.get() + QUEUED_NOTE)

    def beat(self):
        # Resolve's script treats a heartbeat older than 15 s as a dead helper. Writing it from its own thread
        # keeps it fresh while the window is busy or a dialog is open.
        while True:
            try:
                atomic_text(self.home / 'heartbeat.lua', f'return {{time={int(time.time())}}}\n')
            except OSError:
                pass
            time.sleep(2)

    def poll(self):
        if (self.home / 'shutdown.request').exists() and self.stage == 'idle':
            (self.home / 'worker.stopped').write_text('stopped', encoding='utf-8')
            self.root.destroy()
            return
        try:
            self.step()
            self.show_activity()
        except Exception:
            # One bad message must never stop the helper: it would miss "render complete" and the teasers.
            log(self.home, 'helper error:\n' + traceback.format_exc())
        self.root.after(500, self.poll)

    def step(self):
        while not self.events.empty():
            kind, value, *share = self.events.get_nowait()
            if kind == 'progress':
                self.progress['value'] = value[0] * 100
                self.message.set(value[1])
            elif kind in ('speech', 'speech_done'):          # download progress: in the open window, else the helper's
                if kind == 'speech_done':
                    self.speech_busy = False
                    log(self.home, value)
                if self.editor and self.editor.win.winfo_exists():
                    self.editor.status.set(value)
                    self.editor.outside = share[0] if share else False
                else:
                    (self.doing if self.stage in ('rendering', 'teasers') else self.message).set(value)
            elif kind == 'checked':
                self.root.after(0, self.answer_check, value)     # dialogs never hold up the loop
            elif kind == 'update':
                if self.stage == 'idle':
                    self.offer_update(value)
            elif kind == 'updated':
                # The new setup now asks this idle helper to exit, replaces it and starts the new one.
                self.stage, self.installing = 'idle', True
                self.message.set('Installing the update. Audio Sections restarts by itself.')
            elif kind == 'doing':
                self.doing.set(value)
            elif kind == 'teaser':
                log(self.home, f'cutting teaser of {value}')
            elif kind == 'teaser_done':
                self.teasers_made += 1
                if self.stage == 'teasers':
                    count = len(self.all_jobs)
                    self.progress['value'] = self.teasers_made / count * 100
                    self.message.set(f'{self.teasers_made} of {count} teasers made…{self.queued_note}')
            elif kind == 'finished':
                if self.stage != 'teasers':
                    continue          # the worker was stopped because Resolve failed; that is already shown
                count = len(self.all_jobs)
                teasers = [j['teaser'] for j in self.all_jobs if not j.get('skip_teaser')]
                log(self.home, f"done: {count} clips, teasers {', '.join(teasers)}"
                    + (f" (warnings: {' '.join(value)})" if value else ''))
                note = ('\n\nCheck: ' + ' '.join(value) if value else '') + \
                    (f'\n\nResolve: {self.render_problem}' if self.render_problem else '') + \
                    ('\n\nRun Audio Sections again on this timeline to render the rest.'
                     if any(w.endswith('not rendered') for w in value) else '')
                title = 'Stopped' if self.cancel.is_set() else 'Finished with problems' if value else 'All done'
                swapped = getattr(self, 'swapped', [])
                note += f"\n\nThumbnail as the whole video: {', '.join(swapped)}." if swapped else ''
                folders = list(dict.fromkeys(b['output'] for b in self.batches))
                note += ('\n\nSaved in: ' + ', '.join(folders)) if len(folders) > 1 else ''
                self.done(title, f'{count} clips and {len(teasers)} teasers saved.{note}' if title == 'All done' else
                          f'{count - len(value)} of {count} clips finished.{note}', self.batch['output'])
            else:
                log(self.home, f'error: {value}')
                self.done('Could not finish', value)
        result = read_pref(self.prefs, 'AudioSectionsResultV1')
        if result and result_key(result) != self.result_seen:
            self.result_seen = result_key(result)
            mine = result.get('id') == self.seen
            if result['status'] in ('cuts_ready', 'pieces', 'undone', 'reel_ready', 'command_error') and mine and self.stage == 'editing':
                self.reply(result)
            elif result['status'] == 'error' and self.stage != 'teasers':
                log(self.home, f"Resolve error: {result.get('message', '')}")
                if self.editor:
                    self.editor.close_quietly()
                    self.editor = None
                if self.stage == 'rendering':
                    self.end_render(result.get('message', ''))     # clips that rendered still get their teasers
                else:
                    self.done('Could not finish', result.get('message', ''))
            elif result['status'] == 'complete' and self.stage == 'rendering' and mine:
                log(self.home, 'Resolve finished rendering; finishing teasers')
                self.finished_names.update(j['id'] for j in self.all_jobs)
                self.end_render()
            elif result['status'] == 'rendering' and self.stage == 'rendering' and mine:
                self.finished_names.update(result.get('finished') or [])
                if result.get('restarts', 0) > self.resolve_restarts:
                    self.resolve_restarts = result['restarts']
                    log(self.home, f"Resolve stalled or failed; {result.get('message', '')}")
                if result.get('states') and result['states'] != self.resolve_states:
                    self.resolve_states = result['states']
                    log(self.home, f"Resolve jobs: {self.resolve_states}")
                self.message.set(result.get('message', '') + (f' · {self.teasers_made} teasers made' if self.teasers_made else ''))
                self.progress['value'] = result.get('progress', 0)
        if self.waiting and time.time() - self.waiting > 120 and self.editor:
            self.waiting = None
            self.editor.on_result(dict(status='command_error', message='Resolve did not answer. Is it still open with '
                                       'the Audio Sections script running? Close this window and run it again.'))
        # Queueing many jobs and saving a big project can take minutes; Resolve reports each queued job.
        if self.stage == 'rendering' and time.time() - max(self.last_update, resolve_heartbeat(self.prefs)) > 300:
            log(self.home, 'no word from Resolve for 5 minutes; finishing the clips that render')
            self.end_render('Resolve stopped responding. Check its render queue.')
        request = read_pref(self.prefs, 'AudioSectionsRequestV2')
        if request and request.get('id') != self.seen:
            if self.stage not in ('idle', 'updating') and request['id'] != self.queued_request:
                self.queued_request = request['id']
                self.resolve_restarted()
            if self.stage == 'idle':
                self.open_editor(request)


def main():
    # One helper per signed-in Windows session; never kill or replace other programs.
    kernel = ctypes.windll.kernel32
    kernel.CreateMutexW.restype = ctypes.c_void_p
    mutex = kernel.CreateMutexW(None, False, 'Local\\AudioSectionsWorkerV3')
    if kernel.GetLastError() == 183:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    try:
        Worker(home_directory()).root.mainloop()
    finally:
        kernel.CloseHandle(ctypes.c_void_p(mutex))


if __name__ == '__main__':
    main()
