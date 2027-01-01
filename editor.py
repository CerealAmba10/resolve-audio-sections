"""Choose primary/background tracks, preview the cuts and pick which clips to render."""
import hashlib
import json
import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import detection as d
import theme
from updater import VERSION
from media import STILL_TYPES, Cancelled, still_video, tiny_frame, track_envelope
from review import ThumbnailReview
from thumbnail import changed_at, layout_with

ROLES = ('Primary', 'Background')
RULER, CLIP_LANE, LANE, SLIM_LANE = 22, 30, 58, 22       # a track is LANE high, down to SLIM_LANE when there are many
DB_MIN = -80.0
VISUALIZER = (('off', 'Off'), ('still', 'On clips shown as their thumbnail'), ('all', 'On every clip'))
STILL_DIFFERENCE = 6.0      # mean grey-level difference (0-255) between miniatures below which a clip's video is "still"
COLORS = dict(bg='#1c1d21', lane='#25272d', grid='#34363d', text='#c9ccd3', dim='#7c808a', primary='#4fb3ff',
              background='#5d616b', threshold='#ffb547', keep='#3ddc97', quiet='#a78bfa', short='#6b6f78', off='#a8443f', select='#ffffff')
PAUSE_ONLY = {'min_silence', 'min_burst', 'min_quiet'}
SETTINGS = [('min_silence', 'Split at silence of at least (s)', 0.1, 0.1, 600),
            ('padding', 'Padding around speech (s)', 0.05, 0, 10),
            ('min_burst', 'Ignore sounds shorter than (s)', 0.05, 0, 5),
            ('min_clip', 'Keep clips longer than (s)', 1, 0, 36000),
            ('max_length', 'Longest clip (s, 0 = no limit)', 10, 0, 36000),
            ('min_quiet', 'Also export quiet over (s, 0 = never)', 5, 0, 36000),
            ('min_dead', 'Cut out dead silence over (s, 0 = off)', 0.5, 0, 600),
            ('cut_window', 'Cut at quietest point in last (s)', 5, 1, 600),
            ('teaser', 'Teaser length (s)', 1, 1, 600),
            ('fade', 'Teaser fade-out (s)', 0.25, 0, 30),
            ('clip_fade', 'Fade out end of each clip (s)', 0.25, 0, 30)]


def clock(seconds):
    hours, rest = divmod(max(0.0, seconds), 3600)
    minutes, seconds = divmod(rest, 60)
    return f'{int(hours)}:{int(minutes):02}:{seconds:05.2f}'


class Editor:
    def __init__(self, master, request, settings, on_render, on_cancel, send=None, pieces=None, defaults=None,
                 home=None, check_updates=None, clear_queue=None, get_speech=None):
        self.request, self.settings = request, settings
        self.on_render, self.on_cancel = on_render, on_cancel
        self.clear_queue, self.queue_only = clear_queue, False
        timeline = request['timeline']
        self.fps = d.parse_fps(timeline['fps'])
        self.timeline = dict(fps=self.fps, start=int(timeline['start']), end=int(timeline['end']))
        self.duration = float((self.timeline['end'] - self.timeline['start']) / self.fps)
        self.untrusted = 0
        for track in timeline['audio']:
            for item in track['items']:
                item['source_seconds'], trusted = d.source_seconds(item, self.fps)
                self.untrusted += not trusted
        roles = settings.get('roles', {})
        self.tracks = [dict(track, label=f"A{track['index']}" + (f" · {track['name']}" if track['name'] else ''),
                            role=tk.StringVar(value=roles.get(track['name'] or f"A{track['index']}",
                                                              'Primary' if track['enabled'] else 'Background')),
                            threshold=tk.DoubleVar(value=-40.0), envelope=None, auto=None)
                       for track in timeline['audio']]
        self.sections, self.selected, self.edited = [], None, False
        # Review in Resolve: send() talks to the waiting script. `loaded` holds pieces read from a cuts
        # timeline (they replace detection until a setting changes); `target` is where they render from.
        self.send, self.defaults, self.quiet, self.busy = send, defaults or {}, False, False
        self.loaded = [dict(p) for p in pieces] if pieces else None
        self.cuts_name = request['timeline']['name'] if pieces else None
        self.target = None
        self.check_updates, self.get_speech = check_updates, get_speech
        self.home = Path(home) if home else Path.home() / 'Documents/Audio Sections Plugin'
        self.view = [0.0, max(self.duration, 1.0)]
        self.drag = None
        self.events, self.cancel = queue.Queue(), threading.Event()
        self.pending = None

        self.win = tk.Toplevel(master)
        self.win.withdraw()       # shown once built and themed, so it never flashes white in dark mode
        self.win.title(f"Audio Sections · {timeline['name']}")
        self.win.geometry('1280x960')
        self.win.minsize(980, 640)
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        self.build(timeline)
        self.win.update_idletasks()
        # tall enough for everything, where the screen allows
        tall = min(self.win.winfo_reqheight(), self.win.winfo_screenheight() - 90)        # room for the title bar and taskbar
        self.win.geometry(f'1280x{tall}+{max(0, (self.win.winfo_screenwidth() - 1280) // 2)}+5')
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()
        for n in range(len(self.tracks)):
            threading.Thread(target=self.scan, args=(n,), daemon=True).start()
        self.win.after(100, self.poll)

    # ---------- layout ----------
    def build(self, timeline):
        outer = ttk.Frame(self.win, padding=14)
        outer.pack(fill='both', expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)
        head = ttk.Frame(outer)
        head.grid(row=0, column=0, sticky='ew')
        ttk.Label(head, text=timeline['name'], font=('Segoe UI', 16, 'bold')).pack(side='left')
        videos = sum(1 for t in timeline['video'] if t['items'])
        ttk.Label(head, foreground=COLORS['dim'], text=f"   {clock(self.duration)} · {float(self.fps):g} fps · "
                  f"{len(self.tracks)} audio / {videos} video tracks · all tracks render as mixed in Resolve").pack(side='left')

        top = ttk.Frame(outer)
        top.grid(row=1, column=0, sticky='nsew', pady=(10, 8))
        top.columnconfigure(0, weight=1)
        top.rowconfigure(0, weight=1)
        # The waveform sits under the track list, in the height the thumbnail panel beside it needs anyway.
        left = ttk.Frame(top)
        left.grid(row=0, column=0, sticky='nsew')
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        tracks = ttk.LabelFrame(left, text='Audio tracks: cut around Primary, ignore Background', padding=8)
        tracks.grid(row=0, column=0, sticky='nsew')
        for row, track in enumerate(self.tracks):
            ttk.Label(tracks, text=track['label'] + ('' if track['enabled'] else '  (off in Resolve)'),
                      width=18).grid(row=row, column=0, sticky='w')
            box = ttk.Combobox(tracks, textvariable=track['role'], values=ROLES, state='readonly', width=11)
            box.grid(row=row, column=1, padx=6, pady=2)
            ttk.Label(tracks, text='Silence below').grid(row=row, column=2, padx=(10, 4))
            ttk.Spinbox(tracks, textvariable=track['threshold'], from_=-90, to=-5, increment=1,
                        width=7).grid(row=row, column=3)
            ttk.Label(tracks, text='dBFS').grid(row=row, column=4, padx=(4, 8))
            ttk.Button(tracks, text='Auto', width=6, command=lambda t=track: self.auto(t)).grid(row=row, column=5)
            track['status'] = ttk.Label(tracks, text='scanning…', foreground=COLORS['dim'], width=16)
            track['status'].grid(row=row, column=6, padx=8)
        if not self.tracks:
            ttk.Label(tracks, text='This timeline has no audio tracks.').grid(row=0, column=0)

        options = ttk.LabelFrame(top, text='Cutting', padding=8)
        options.grid(row=0, column=1, sticky='nsew', padx=(10, 0))
        self.build_thumbnail_panel(top)
        self.values, self.pause_widgets = {}, []
        for row, (key, label, step, low, high) in enumerate(SETTINGS):
            self.values[key] = tk.DoubleVar(value=self.settings.get(key, d.DEFAULTS[key]))
            text = ttk.Label(options, text=label)
            text.grid(row=row, column=0, sticky='w')
            spin = ttk.Spinbox(options, textvariable=self.values[key], from_=low, to=high, increment=step, width=7)
            spin.grid(row=row, column=1, padx=(8, 0), pady=1)
            if key in PAUSE_ONLY:
                self.pause_widgets += [text, spin]
        self.pauses = tk.BooleanVar(value=self.settings.get('pauses', False))
        ttk.Checkbutton(options, text='Also split at pauses in Primary tracks', variable=self.pauses
                        ).grid(row=len(SETTINGS), column=0, columnspan=2, sticky='w', pady=(4, 0))
        # Re-cut whenever anything changes, however it was changed (typing, arrows, wheel, paste, drag).
        for var in [*self.values.values(), self.pauses, *(t[k] for t in self.tracks for k in ('role', 'threshold'))]:
            var.trace_add('write', lambda *args: self.changed())
        self.pauses.trace_add('write', lambda *args: self.show_mode())
        self.show_mode()

        self.canvas = tk.Canvas(left, width=400, background=COLORS['bg'], highlightthickness=0, height=
                                RULER + CLIP_LANE + max(LANE, SLIM_LANE * len(self.tracks)) + 8)
        self.canvas.grid(row=1, column=0, sticky='nsew', pady=(8, 0))
        self.canvas.bind('<Configure>', lambda e: self.draw())
        self.canvas.bind('<MouseWheel>', self.wheel)
        self.canvas.bind('<ButtonPress-1>', self.press)
        self.canvas.bind('<B1-Motion>', self.motion)
        self.canvas.bind('<ButtonRelease-1>', self.release)
        self.canvas.bind('<Motion>', self.hover)
        hint = ttk.Frame(left)
        hint.grid(row=2, column=0, sticky='ew', pady=(4, 0))
        ttk.Label(hint, foreground=COLORS['dim'], wraplength=520, text='Wheel: zoom · drag: scroll · drag clip edges to trim · '
                  'drag the orange line to set a track\'s silence level · click a clip to select').pack(side='left')
        ttk.Button(hint, text='Show all', command=self.fit).pack(side='right')

        bottom = ttk.Frame(outer)
        bottom.grid(row=4, column=0, sticky='nsew')
        bottom.columnconfigure(0, weight=1)
        self.table = ttk.Treeview(bottom, columns=('use', 'name', 'start', 'end', 'length', 'thumb'), show='headings',
                                  height=7, selectmode='browse')
        for column, label, width in [('use', 'Render', 60), ('name', 'Name', 180), ('start', 'Start', 95),
                                     ('end', 'End', 95), ('length', 'Length', 80), ('thumb', 'Thumbnail', 150)]:
            self.table.heading(column, text=label)
            self.table.column(column, width=width, anchor='w')
        self.table.grid(row=0, column=0, sticky='nsew')
        self.table.tag_configure('short', foreground=COLORS['dim'])
        self.table.bind('<<TreeviewSelect>>', self.table_selected)
        self.table.bind('<Double-1>', lambda e: self.toggle())
        self.table.bind('<space>', lambda e: self.toggle())
        bar = ttk.Scrollbar(bottom, orient='vertical', command=self.table.yview)
        bar.grid(row=0, column=1, sticky='ns')
        self.table.configure(yscrollcommand=bar.set)

        out = ttk.LabelFrame(bottom, text='Output', padding=8)
        out.grid(row=0, column=2, sticky='nsew', padx=(10, 0))
        source = self.main_source()
        self.stem = tk.StringVar(value=self.defaults.get('stem') or (Path(source).stem if source else timeline['name']))
        self.folder = tk.StringVar(value=self.defaults.get('output') or (
            str(Path(source).parent / 'Audio Sections Exports') if source else str(Path.home() / 'Videos/Audio Sections Exports')))
        ttk.Label(out, text='File name').grid(row=0, column=0, sticky='w')
        ttk.Entry(out, textvariable=self.stem, width=34).grid(row=0, column=1, columnspan=2, sticky='ew', pady=2)
        ttk.Label(out, text='Folder').grid(row=1, column=0, sticky='w')
        ttk.Entry(out, textvariable=self.folder, width=28).grid(row=1, column=1, sticky='ew', pady=2)
        ttk.Button(out, text='…', width=3, command=self.browse).grid(row=1, column=2, padx=(4, 0))
        self.stem.trace_add('write', lambda *a: self.refresh_table())
        self.folder.trace_add('write', lambda *a: self.refresh_table())
        self.whole = tk.BooleanVar(value=self.settings.get('whole', False))
        self.whole_section = {}
        self.whole_teaser = tk.BooleanVar(value=self.settings.get('whole_teaser', False))
        extras = ttk.Frame(out)
        extras.grid(row=2, column=0, columnspan=3, sticky='w', pady=(6, 0))
        ttk.Checkbutton(extras, text='Also render the whole timeline as one clip', variable=self.whole,
                        command=self.refresh_table).pack(anchor='w')
        whole = ttk.Frame(extras)
        whole.pack(anchor='w', padx=(20, 0))
        self.whole_teaser_box = ttk.Checkbutton(whole, text='and make a teaser of it too', variable=self.whole_teaser,
                                                command=self.refresh_table)
        self.whole_teaser_box.pack(side='left')
        self.whole_all = tk.BooleanVar(value=False)
        self.whole_all_box = ttk.Checkbutton(whole, text='and show its thumbnail as its whole video',
                                             variable=self.whole_all, command=self.set_whole_all)
        self.whole_all_box.pack(side='left', padx=(12, 0))
        self.gpu = tk.BooleanVar(value=self.settings.get('gpu', False))
        ttk.Checkbutton(extras, text='Use the graphics card for teasers and thumbnails (faster)',
                        variable=self.gpu).pack(anchor='w')
        row = ttk.Frame(extras)
        row.pack(anchor='w', pady=(2, 0))
        ttk.Label(row, text='Sound at the start of').pack(side='left')
        self.intro = tk.StringVar(value=self.settings.get('intro', ''))
        self.intro_videos = tk.BooleanVar(value=self.settings.get('intro_videos', False))
        self.intro_teasers = tk.BooleanVar(value=self.settings.get('intro_teasers', False))
        for text, var in (('videos', self.intro_videos), ('teasers', self.intro_teasers)):
            ttk.Checkbutton(row, text=text, variable=var, command=lambda v=var: self.want_intro(v)).pack(side='left', padx=(6, 0))
        ttk.Entry(row, textvariable=self.intro, width=18).pack(side='left', padx=6)
        ttk.Button(row, text='…', width=3, command=self.pick_intro).pack(side='left')
        bars = ttk.Frame(extras)
        bars.pack(anchor='w', pady=(2, 0))
        ttk.Label(bars, text='Audio visualizer').pack(side='left')
        self.visualizer = ttk.Combobox(bars, state='readonly', width=34, values=[label for _, label in VISUALIZER])
        self.visualizer.current([key for key, _ in VISUALIZER].index(self.settings.get('visualizer', 'off')))
        self.visualizer.pack(side='left', padx=(6, 0))
        from visualizer import look_of, style_window
        self.visualizer_look = look_of(self.settings.get('visualizer_style'))
        ttk.Button(bars, text='Style…', command=lambda: style_window(self.win, self.visualizer_look)).pack(side='left', padx=(6, 0))
        self.subtitles = tk.BooleanVar(value=self.settings.get('subtitles', False))
        ttk.Checkbutton(extras, text='Add subtitles (downloads its engine once, 3.2 GB)',
                        variable=self.subtitles, command=self.offer_speech).pack(anchor='w')
        look = ttk.Frame(extras)
        look.pack(anchor='w', padx=(20, 0))
        ttk.Label(look, text='Look from a Text+ file').pack(side='left')
        self.subtitle_style = tk.StringVar(value=self.settings.get('subtitle_style', ''))
        ttk.Entry(look, textvariable=self.subtitle_style, width=18).pack(side='left', padx=6)
        ttk.Button(look, text='…', width=3, command=lambda: self.pick_file(
            self.subtitle_style, [('Text+ setting', '*.setting *.txt')])).pack(side='left')
        # Subtitle colours, outermost in: shadow, outline, text; plus the word being spoken and the [LAUGHS] tags.
        import subtitles
        self.subtitle_colours = {**subtitles.COLOURS, **self.settings.get('subtitle_colours', {})}
        self.subtitle_place = dict(self.settings.get('subtitle_place') or {})       # empty: bottom centre; set in the review
        self.colour_row = ttk.Frame(extras)
        self.colour_row.pack(anchor='w', padx=(20, 0), pady=(2, 0))
        self.show_subtitle_colours()
        self.summary = tk.StringVar(value='Scanning audio…')
        ttk.Label(out, textvariable=self.summary, wraplength=500).grid(row=3, column=0, columnspan=3, sticky='w', pady=(8, 8))
        buttons = ttk.Frame(out)
        buttons.grid(row=4, column=0, columnspan=3, sticky='e')
        ttk.Button(buttons, text='Cancel', command=self.close).pack(side='left')
        self.cuts_button = ttk.Button(buttons, text='Make cuts in Resolve', state='disabled',
                                      command=lambda: self.render('cuts'))
        self.cuts_button.pack(side='left', padx=(8, 0))
        self.load_button = ttk.Button(buttons, text='Load edits from Resolve', state='disabled', command=self.load_edits)
        self.load_button.pack(side='left', padx=(8, 0))
        self.undo_button = ttk.Button(buttons, text='Undo cuts', state='disabled', command=self.undo_cuts)
        self.undo_button.pack(side='left', padx=(8, 0))
        self.render_button = ttk.Button(buttons, text='Render', command=self.render, state='disabled')
        self.render_button.pack(side='left', padx=(8, 0))
        # Queue: collect several timelines of this project, each with its own name and folder, then render them all.
        line = ttk.Frame(out)
        line.grid(row=5, column=0, columnspan=3, sticky='ew', pady=(6, 0))
        self.queue_button = ttk.Button(line, text='Add to queue', state='disabled', command=lambda: self.render('queue'))
        self.queue_button.pack(side='right')
        ttk.Button(line, text='Teaser reel…', command=self.open_reel).pack(side='right', padx=(0, 6))
        self.waiting = list(self.defaults.get('queue', []))
        self.queue_text = tk.StringVar()
        ttk.Label(line, textvariable=self.queue_text, wraplength=250, foreground=COLORS['dim']).pack(side='left')
        self.unqueue_button = ttk.Button(line, text='Clear queue', command=self.empty_queue)
        self.show_queue()
        self.status = tk.StringVar(value='')
        footer = ttk.Frame(outer)
        footer.grid(row=5, column=0, sticky='ew', pady=(6, 0))
        ttk.Label(footer, foreground=COLORS['dim'], text=f'Audio Sections {VERSION}').pack(side='left')
        if self.check_updates:
            ttk.Button(footer, text='Check for updates', command=self.check_updates).pack(side='left', padx=(8, 16))
        self.status_label = ttk.Label(footer, textvariable=self.status, foreground=COLORS['dim'])
        self.status_label.pack(side='left')
        self.dark = tk.BooleanVar(value=theme.dark)
        ttk.Checkbutton(footer, text='Dark mode', variable=self.dark, command=self.set_dark).pack(side='right')
        self.loading = ttk.Progressbar(footer, maximum=100, length=240)       # shown while something is being worked on
        self.outside = False        # the helper's own work (update check, download): its share done, None if unknown
        self.looked = 0.0
        theme.window(self.win)
        if self.loaded is not None:
            self.status.set(f'Showing the {len(self.loaded)} pieces of this cuts timeline as they are in Resolve. '
                            'Change any setting to cut automatically instead.')
        if self.untrusted:
            self.status.set(f'{self.untrusted} audio item(s) are retimed or report unusual source times; '
                            'their detection may be slightly offset.')

    def show_mode(self):
        """Grey out the settings that only apply when splitting at pauses."""
        for widget in self.pause_widgets:
            widget.state(['!disabled'] if self.pauses.get() else ['disabled'])

    def build_thumbnail_panel(self, top):
        """Background picture, titles file and how long the thumbnail opens each video (all clips, or per clip)."""
        panel = ttk.LabelFrame(top, text='Thumbnail', padding=8)
        panel.grid(row=0, column=2, sticky='nsew', padx=(10, 0))
        self.thumb_background = tk.StringVar(value=self.defaults.get('thumb_background', ''))
        self.thumb_characters = tk.StringVar(value=self.defaults.get('thumb_characters', ''))
        self.title_colors = self.defaults.get('thumb_title_colors', '').split()
        self.thumb_titles = tk.StringVar(value=self.defaults.get('thumb_titles', ''))
        self.thumb_seconds = tk.DoubleVar(value=self.defaults.get('thumb_seconds', 1.0))
        self.thumb_full_label = tk.BooleanVar(value=self.defaults.get('thumb_full_label', False))
        self.title_font = tk.StringVar(value=self.defaults.get('title_font', ''))
        self.label_font = tk.StringVar(value=self.defaults.get('label_font', ''))
        self.thumb_logo = tk.StringVar(value=self.defaults.get('thumb_logo', ''))
        self.thumb_layout = layout_with(self.defaults.get('thumb_layout'))
        self.extra_text = tk.StringVar(value=self.thumb_layout['text'].get('value', ''))
        self.extra_text2 = tk.StringVar(value=self.thumb_layout['text2'].get('value', ''))
        fonts = [('Fonts', '*.ttf *.otf *.ttc')]
        pictures = [('Pictures', '*.png *.jpg *.jpeg *.webp')]
        for row, (label, var, types, many) in enumerate([('Background', self.thumb_background, pictures, True),
                                                         ('Character', self.thumb_characters, [('Cut-out pictures', '*.png *.webp')], True),
                                                         ('Titles (.txt)', self.thumb_titles, [('Text', '*.txt')], False),
                                                         ('Logo', self.thumb_logo, pictures, False),
                                                         ('Title font', self.title_font, fonts, False),
                                                         ('Label font', self.label_font, fonts, False)]):
            ttk.Label(panel, text=label).grid(row=row, column=0, sticky='w')
            ttk.Entry(panel, textvariable=var, width=22).grid(row=row, column=1, sticky='ew', pady=1)
            ttk.Button(panel, text='…', width=3, command=lambda v=var, t=types, m=many: self.pick_file(v, t, m)).grid(
                row=row, column=2, padx=(4, 0))
        self.thumb_hint = ttk.Label(panel, foreground=COLORS['dim'], text='')
        self.thumb_hint.grid(row=14, column=0, columnspan=3, sticky='w')
        whole = ttk.Frame(panel)
        whole.grid(row=13, column=0, columnspan=3, sticky='ew', pady=(4, 0))
        self.clip_all = tk.BooleanVar(value=False)
        self.clip_all_box = ttk.Checkbutton(whole, text='Thumbnail as its whole video', variable=self.clip_all,
                                            state='disabled', command=self.set_clip_all)
        self.clip_all_box.pack(side='left')
        self.still_button = ttk.Button(whole, text='Find still clips', command=self.find_still_clips)
        self.still_button.pack(side='right')
        self.still_found = self.still_checked = self.after_still = None
        self.auto_still = tk.BooleanVar(value=self.settings.get('auto_still', True))
        ttk.Checkbutton(panel, text='Always replace still video (a "thank you" card) with it',
                        variable=self.auto_still).grid(row=15, column=0, columnspan=3, sticky='w')
        ttk.Label(panel, text='Title colours').grid(row=7, column=0, sticky='w')
        self.color_strip = ttk.Frame(panel)
        self.color_strip.grid(row=7, column=1, columnspan=2, sticky='w', pady=1)
        self.show_title_colors()
        ttk.Label(panel, text='Extra text 1 / 2\n(up to 10 lines\neach)').grid(row=6, column=0, sticky='nw')
        texts = ttk.Frame(panel)
        texts.grid(row=6, column=1, columnspan=2, sticky='ew', pady=1)
        self.extra_text_boxes = []
        for var in (self.extra_text, self.extra_text2):
            lines = tk.Text(texts, width=13, height=3, font=('Segoe UI', 9), wrap='none')
            lines.pack(side='left', fill='x', expand=True, padx=(0, 3))
            lines.insert('1.0', var.get())
            lines.bind('<KeyRelease>', lambda e, v=var, box=lines: v.set(box.get('1.0', 'end-1c')))
            self.extra_text_boxes.append(lines)
        ttk.Label(panel, text='Show at start of all clips (s)').grid(row=8, column=0, columnspan=2, sticky='w')
        ttk.Spinbox(panel, textvariable=self.thumb_seconds, from_=0, to=60, increment=0.5, width=6).grid(row=8, column=2)
        self.thumb_save_png = tk.BooleanVar(value=self.defaults.get('thumb_save_png', False))
        toggles = ttk.Frame(panel)
        toggles.grid(row=9, column=0, columnspan=3, sticky='w')
        ttk.Checkbutton(toggles, text='TEASER on full clips', variable=self.thumb_full_label).pack(side='left')
        ttk.Checkbutton(toggles, text='Save as .png', variable=self.thumb_save_png).pack(side='left', padx=(10, 0))
        self.clip_thumb = tk.DoubleVar(value=1.0)
        self.clip_thumb_label = ttk.Label(panel, text='Selected clip (s)', foreground=COLORS['dim'])
        self.teaser_next = tk.IntVar(value=self.defaults.get('teaser_next', 1))
        self.teaser_next.trace_add('write', lambda *a: self.refresh_table())
        ttk.Label(panel, text='Next TEASER #').grid(row=10, column=0, sticky='w')
        counter = ttk.Frame(panel)
        counter.grid(row=10, column=1, columnspan=2, sticky='w', pady=1)
        ttk.Spinbox(counter, textvariable=self.teaser_next, from_=1, to=99999, increment=1, width=6).pack(side='left')
        ttk.Button(counter, text='Reset to 1', command=lambda: self.teaser_next.set(1)).pack(side='left', padx=(6, 0))
        self.clip_thumb_label.grid(row=11, column=0, columnspan=2, sticky='w')
        self.clip_thumb_box = ttk.Spinbox(panel, textvariable=self.clip_thumb, from_=0, to=60, increment=0.5, width=6,
                                          state='disabled')
        self.clip_thumb_box.grid(row=11, column=2)
        actions = ttk.Frame(panel)
        actions.grid(row=12, column=0, columnspan=3, sticky='ew', pady=(4, 0))
        self.clip_thumb_reset = ttk.Button(actions, text='Use all-clips value', state='disabled', command=self.reset_clip_thumb)
        self.clip_thumb_reset.pack(side='left')
        ttk.Button(actions, text='Edit thumbnails', command=lambda: self.render('thumbnails')).pack(side='right')
        ttk.Button(actions, text='Preview', command=self.preview_thumbnail).pack(side='right', padx=(0, 6))
        self.clip_thumb.trace_add('write', lambda *a: self.set_clip_thumb())
        for var in (self.thumb_background, self.thumb_titles, self.thumb_seconds):
            var.trace_add('write', lambda *a: self.refresh_table())
        for var in (self.thumb_background, self.thumb_characters):
            var.trace_add('write', lambda *a: self.show_thumb_hint())
        self.show_thumb_hint()

    def pick_file(self, var, types, many=False):
        """One file, or (Background, Character) several, kept as one line split by |."""
        first = var.get().split('|')[0]
        options = dict(parent=self.win, filetypes=types + [('All files', '*.*')],
                       initialdir=str(Path(first).parent) if first else None)
        chosen = filedialog.askopenfilenames(**options) if many else filedialog.askopenfilename(**options)
        if chosen:
            var.set('|'.join(chosen) if many else chosen)

    def pick_intro(self):
        self.pick_file(self.intro, [('Sound', '*.mp3 *.wav *.m4a *.aac *.flac *.ogg *.opus *.wma *.aif *.aiff')])

    def want_intro(self, var):
        """Ticked without a sound chosen yet: ask for one right away, and untick it if none is picked."""
        if var.get() and not self.intro.get().strip():
            self.pick_intro()
            var.set(bool(self.intro.get().strip()))

    @staticmethod
    def files(var):
        return [part.strip() for part in var.get().split('|') if part.strip()]

    def show_thumb_hint(self):
        backgrounds, characters = len(self.files(self.thumb_background)), len(self.files(self.thumb_characters))
        notes = ([f'{backgrounds} backgrounds'] if backgrounds > 1 else []) + \
            ([f'{characters} character pictures' if characters > 1 else '1 character picture'] if characters else [])
        self.thumb_hint.configure(text=' and '.join(notes) + ', dealt at random to the thumbnails.' if notes else '')

    def offer_speech(self, rendering=False):
        """Subtitles need their engine (downloaded once): offer it right here rather than sending people elsewhere."""
        import subtitles
        if not self.subtitles.get() or (subtitles.ready(self.home) and subtitles.sounds_ready(self.home)):
            return None
        if getattr(self, 'speech_asked', False) and not rendering:
            return None
        self.speech_asked = True
        if not self.get_speech:
            return messagebox.showerror('Subtitles', 'The subtitle engine is not installed yet.', parent=self.win)
        if self.get_speech(ask=True) and rendering:
            self.status.set('Downloading the subtitle engine. Click Render again when it says it is installed.')

    def show_subtitle_colours(self):
        for widget in self.colour_row.winfo_children():
            widget.destroy()
        for key, label in (('text', 'Text'), ('spoken', 'Spoken'), ('outline', 'Outline'), ('shadow', 'Shadow'), ('sounds', 'Sounds')):
            ttk.Label(self.colour_row, text=label).pack(side='left')
            colour = self.subtitle_colours[key]
            # no colour for the spoken word means "the thumbnail title's colour"
            tk.Button(self.colour_row, width=2, relief='solid', bd=1, background=colour or '#fe4ec8', activebackground=colour or '#fe4ec8',
                      text='' if colour else '=', command=lambda k=key: self.pick_subtitle_colour(k)).pack(side='left', padx=(3, 8))

    def pick_subtitle_colour(self, key):
        from tkinter import colorchooser
        chosen = colorchooser.askcolor(self.subtitle_colours[key] or '#fe4ec8', parent=self.win, title='Subtitle colour')[1]
        if chosen:
            self.subtitle_colours[key] = chosen
            self.show_subtitle_colours()

    def show_title_colors(self):
        """Swatches of the title colours (click one to remove it); several are dealt at random to the thumbnails."""
        for widget in self.color_strip.winfo_children():
            widget.destroy()
        for color in self.title_colors:
            tk.Button(self.color_strip, width=2, relief='solid', bd=1, background=color, activebackground=color,
                      command=lambda c=color: self.remove_title_color(c)).pack(side='left', padx=(0, 3))
        ttk.Button(self.color_strip, text='+', width=3, command=self.add_title_color).pack(side='left')
        ttk.Button(self.color_strip, text='Random', width=8, command=self.add_random_title_color).pack(side='left', padx=(3, 0))
        if not self.title_colors:
            ttk.Label(self.color_strip, text='pink (default)', foreground=COLORS['dim']).pack(side='left', padx=(4, 0))

    def add_title_color(self):
        from tkinter import colorchooser
        chosen = colorchooser.askcolor(self.title_colors[-1] if self.title_colors else '#fe4ec8', parent=self.win,
                                       title='Add a title colour')[1]
        if chosen and chosen not in self.title_colors:
            self.title_colors.append(chosen)
            self.show_title_colors()

    def add_random_title_color(self):
        from thumbnail import vivid_color
        self.title_colors.append(vivid_color())
        self.show_title_colors()

    def remove_title_color(self, color):
        self.title_colors.remove(color)
        self.show_title_colors()

    def thumb_default(self):
        try:
            return max(0.0, float(self.thumb_seconds.get()))
        except (tk.TclError, ValueError):
            return 1.0

    def clip_thumb_seconds(self, section):
        if section.get('thumb_all'):          # the thumbnail stays up for the whole clip (and its teaser)
            return section['end'] - section['start'] + 1.0
        return section.get('thumb', self.thumb_default())

    def set_whole_all(self):
        """The user decides for the whole-timeline clip; the automatic still-video check no longer changes it."""
        self.whole_section.update(thumb_all=bool(self.whole_all.get()), thumb_auto=False, thumb_manual=True)
        self.refresh_table()

    def set_clip_all(self):
        """The selected clip shows its thumbnail instead of its video from start to end (sound unchanged)."""
        if self.selected is not None and self.selected < len(self.sections):
            section = self.sections[self.selected]
            section['thumb_all'] = bool(self.clip_all.get())
            section.pop('thumb_auto', None)
            self.refresh_table()

    def working(self):
        """What the window is busy with, as the share done (0..1), None when that is not known, or False when idle."""
        unheard = [t for t in self.tracks if t['envelope'] is None and not t.get('failed')]
        if unheard:
            return sum(1.0 if t not in unheard else t.get('heard', 0.0) for t in self.tracks) / len(self.tracks) or None
        if 'disabled' in self.still_button.state():
            return self.looked or None
        return None if self.busy else self.outside

    def show_working(self):
        share = self.working()
        if share is False:
            self.loading.pack_forget()
            return
        theme.show_share(self.loading, share)
        if not self.loading.winfo_ismapped():
            self.loading.pack(side='right', padx=(8, 16), before=self.status_label)     # a long status never pushes it out

    def source_at(self, seconds):
        """The top enabled video item at a timeline time: (file, seconds into that file), or None."""
        fps, frame = float(self.fps), self.timeline['start'] + seconds * float(self.fps)
        for track in reversed(self.request['timeline'].get('video', [])):
            for item in track['items'] if track.get('enabled', True) else []:
                if item.get('enabled', True) and item.get('path') and item['start'] <= frame < item['end']:
                    if Path(item['path']).suffix.lower() in STILL_TYPES:
                        return item['path'], 0.0
                    return item['path'], round((item.get('source_start_frame') or 0) / float(item.get('media_fps') or fps)
                                               + (frame - item['start']) / fps, 3)

    def find_still_clips(self):
        """Look for clips whose video is a still card or loop (the picture hardly changes from start to end) and
        give them the thumbnail as their whole video. Runs in the background; the list marks what it found."""
        if not self.thumb_settings():
            return messagebox.showerror('Thumbnail', 'Choose a background picture first.', parent=self.win)
        clips = [(i, s['start'], s['end']) for i, s in enumerate(self.sections) if s['use'] and s['keep']]
        self.still_button.state(['disabled'])
        self.looked = 0.0
        self.status.set(f'Looking at the video of {len(clips)} clips…')

        def still(start, end, shares=(0.1, 0.3, 0.5, 0.7, 0.9)):
            frames = []
            for share in shares:
                place = self.source_at(start + (end - start) * share)
                try:
                    frames.append(place and tiny_frame(*place))
                except Exception:
                    frames.append(None)
                self.looked += 1 / (5 * len(clips) + 19)       # every frame looked at, the whole timeline's 19 included
            return all(frames) and max(sum(abs(a - b) for a, b in zip(frames[0], other)) / 576
                                       for other in frames[1:]) < STILL_DIFFERENCE

        def work():
            found = [i for i, start, end in clips if still(start, end)]
            # The whole-timeline clip is checked on its own, more finely: it also covers what lies between the clips.
            whole = still(0.0, self.duration, tuple(n / 20 for n in range(1, 20)))
            self.still_found = (found, [(i, s, e) for i, s, e in clips], whole)
        threading.Thread(target=work, daemon=True).start()

    def show_still_clips(self):
        found, clips, whole = self.still_found
        self.still_found = None
        if not self.whole_section.get('thumb_manual'):          # a box the user set themselves is left alone
            self.whole_section.update(thumb_all=whole, thumb_auto=whole)
            self.whole_all.set(whole)
        self.still_button.state(['!disabled'])
        same = [(i, s['start'], s['end']) for i, s in enumerate(self.sections) if s['use'] and s['keep']] == clips
        action, self.after_still = self.after_still, None
        if not same:
            return self.status.set('The clips changed while looking; click Find still clips again.')
        self.still_checked = clips
        for i in found:
            if self.sections[i].get('thumb_all') is not False:        # not a clip the user unticked
                self.sections[i].update(thumb_all=True, thumb_auto=True)
        if action:           # Render or Edit thumbnails was waiting for this check
            self.refresh_table()
            self.status.set(f'{len(found)} of {len(clips)} clips have a still video and show the thumbnail for their whole '
                            'length: marked "whole clip (auto)" in the list.' if found else '')
            return self.render(action)
        self.refresh_table()
        self.show_clip_thumb()
        self.status.set(f'{len(found)} of {len(clips)} clips have a still video and now show the thumbnail for their whole '
                        'length: marked "whole clip (auto)" in the list. Untick the box on any to undo.' if found else
                        f'None of the {len(clips)} clips has a still video.')

    def set_clip_thumb(self):
        """The per-clip spinbox: a value here overrides the all-clips value for the selected clip."""
        if self.quiet or self.selected is None or self.selected >= len(self.sections):
            return
        try:
            self.sections[self.selected]['thumb'] = max(0.0, float(self.clip_thumb.get()))
        except (tk.TclError, ValueError):
            return
        self.refresh_table()

    def reset_clip_thumb(self):
        if self.selected is not None and self.selected < len(self.sections):
            self.sections[self.selected].pop('thumb', None)
            self.show_clip_thumb()
            self.refresh_table()

    def show_clip_thumb(self):
        section = self.sections[self.selected] if self.selected is not None and self.selected < len(self.sections) else None
        self.quiet = True
        self.clip_thumb.set(self.clip_thumb_seconds(section) if section else self.thumb_default())
        self.quiet = False
        state = 'normal' if section else 'disabled'
        self.clip_all.set(bool(section and section.get('thumb_all')))
        self.clip_all_box.configure(state=state)
        self.clip_thumb_box.configure(state=state)
        self.clip_thumb_reset.configure(state='normal' if section and 'thumb' in section else 'disabled')
        self.clip_thumb_label.configure(text=f'Clip at {clock(section["start"])} (s)' if section else 'Selected clip (s)',
                                        foreground='' if section else COLORS['dim'])

    def thumb_settings(self):
        """What the helper needs to draw thumbnails, or None when no background is chosen."""
        backgrounds = self.files(self.thumb_background)
        if not backgrounds:
            return None
        layout = layout_with(self.thumb_layout, text=dict(value=self.extra_text.get()), text2=dict(value=self.extra_text2.get()))
        if len(self.title_colors) == 1:
            layout['title']['fill'] = self.title_colors[0]
        return dict(background=backgrounds[0], backgrounds=backgrounds, characters=self.files(self.thumb_characters),
                    title_colors=list(self.title_colors), titles=self.thumb_titles.get().strip(), seconds=self.thumb_default(),
                    full_label=bool(self.thumb_full_label.get()), save_png=bool(self.thumb_save_png.get()),
                    title_font=self.title_font.get().strip(),
                    label_font=self.label_font.get().strip(), logo=self.thumb_logo.get().strip(), layout=layout)

    def preview_thumbnail(self):
        thumb = self.thumb_settings()
        if not thumb or not Path(thumb['background']).is_file():
            return messagebox.showerror('Thumbnail', 'Choose a background picture first.', parent=self.win)
        try:
            import random
            from thumbnail import deal_titles, find_font, for_job, load_titles, render
            titles = load_titles(thumb['titles']) if thumb['titles'] else []
            title = (deal_titles(titles, 1) or ['Your title from the text file'])[0]
            pick = lambda choices: random.choice(choices) if choices else None
            width, height = int(self.request['timeline'].get('width') or 1920), int(self.request['timeline'].get('height') or 1080)
            target = self.home / 'thumbnail preview.png'
            target.parent.mkdir(parents=True, exist_ok=True)
            layout = for_job(thumb['layout'], dict(title_color=pick(thumb['title_colors'])))
            render(pick(thumb['backgrounds']), title, f'TEASER: {self.next_teaser()}', width, height, thumb['title_font'] or None,
                   label_font=thumb['label_font'] or None, layout=layout, logo=thumb['logo'] or None,
                   character=pick(thumb['characters'])).save(target)
            missing = [name for kind, name in (('title', 'Komika Axis'),) if not find_font(kind)[1]]
            if missing:
                self.status.set(f"{' and '.join(missing)} not installed on this computer, so a stand-in font is used.")
            os.startfile(target)
        except Exception as error:
            messagebox.showerror('Thumbnail', str(error), parent=self.win)

    def screencaps(self):
        """Alternate thumbnail backgrounds: a frame every few minutes of the timeline (up to 48), each from the top
        enabled video item there. Returns (timeline seconds, source file, source seconds, cached JPEG) per frame."""
        fps, start = float(self.fps), self.timeline['start']
        tracks = [t for t in reversed(self.request['timeline'].get('video', [])) if t.get('enabled', True)]
        step = max(30.0, self.duration / 48)
        points, t = [], step / 2
        while t < self.duration:
            frame = start + t * fps
            item = next((i for track in tracks for i in track['items'] if i.get('enabled', True) and i.get('path')
                         and i['start'] <= frame < i['end']), None)
            if item:
                still = Path(item['path']).suffix.lower() in STILL_TYPES
                source = 0.0 if still else (item.get('source_start_frame') or 0) / float(item.get('media_fps') or fps) \
                    + (frame - item['start']) / fps
                points.append((t, item['path'], round(source, 3)))
            t += step
        files = sorted({(path, changed_at(path)) for _, path, _ in points})       # a re-exported recording is grabbed again
        folder = self.home / 'screencaps' / hashlib.sha1(repr((points, files)).encode()).hexdigest()[:16]
        return [(t, path, source, str(folder / f'{n:03d}.jpg')) for n, (t, path, source) in enumerate(points)]

    def main_source(self):
        items = [i for t in self.tracks if t['role'].get() == 'Primary' for i in t['items'] if i.get('path')]
        items = items or [i for t in self.tracks for i in t['items'] if i.get('path')]
        return max(items, key=lambda i: i['end'] - i['start'])['path'] if items else None

    # ---------- scanning ----------
    def scan(self, n):
        # ponytail: one FFmpeg per track at once; queue them if a timeline ever has dozens of tracks.
        try:
            envelope = track_envelope(self.tracks[n], self.timeline, self.cancel,
                                      lambda f: self.events.put(('progress', n, f)))
            self.events.put(('track', n, envelope))
        except Cancelled:
            pass
        except Exception as error:
            self.events.put(('failed', n, str(error)))

    def poll(self):
        if not self.win.winfo_exists():
            return
        while not self.events.empty():
            kind, n, value = self.events.get_nowait()
            track = self.tracks[n]
            if kind == 'progress':
                track['heard'] = value
                track['status'].configure(text=f'scanning {value:.0%}')
            elif kind == 'track':
                track['envelope'], track['auto'] = value, d.auto_threshold(value)
                self.quiet = True                 # the automatic level is not a user change
                track['threshold'].set(track['auto'])
                self.quiet = False
                silent = max(value, default=d.FLOOR_DB) <= -90
                track['status'].configure(text='no sound found' if silent else f"auto {track['auto']:g} dB",
                                          foreground=COLORS['off'] if silent else COLORS['dim'])
                self.recompute()
            else:
                track['failed'] = True
                track['status'].configure(text='scan failed', foreground=COLORS['off'])
                self.win.after(0, lambda t=track['label'], v=value: messagebox.showerror(
                    'Audio scan failed', f'{t}:\n{v}', parent=self.win))
        if self.still_found:
            self.show_still_clips()
        self.show_working()
        if all(t['envelope'] is not None or 'failed' in str(t['status'].cget('text')) for t in self.tracks):
            busy = self.busy
            for button in (self.render_button, self.cuts_button, self.queue_button):
                button.configure(state='normal' if self.included() and not busy else 'disabled')
            for button in (self.load_button, self.undo_button):
                button.configure(state='normal' if self.cuts_name and not busy else 'disabled')
        self.win.after(100, self.poll)

    def threshold(self, track):
        try:
            return float(track['threshold'].get())
        except (tk.TclError, ValueError):
            return track['auto'] if track['auto'] is not None else -40.0

    def auto(self, track):
        if track['auto'] is not None:
            track['threshold'].set(track['auto'])

    # ---------- detection ----------
    def open_reel(self):
        """Join finished teasers of the output folder into one reel (they exist once a batch has been rendered)."""
        from reel import ReelWindow, teasers_in
        folder, stem = Path(self.folder.get().strip()), self.stem.get().strip()
        # This timeline first, then the project's other timelines, each with the name and folder it was rendered to.
        project = (self.request.get('project_id') or self.request.get('project') or '') + '|'
        sources = [(f"{self.request['timeline']['name']} (this timeline)", str(folder), stem)] + [
            (key[len(project):], saved['output'], saved['stem']) for key, saved in self.settings.get('timelines', {}).items()
            if key.startswith(project) and (saved['output'], saved['stem']) != (str(folder), stem)]
        sources = sorted(sources, key=lambda source: not teasers_in(source[1], source[2]))      # ones with teasers first
        if not teasers_in(sources[0][1], sources[0][2]):
            return messagebox.showinfo('Teaser reel', f'There are no finished teasers in\n{folder}\n\nA reel is made from '
                                       'teasers that are already rendered. Render first, or choose their folder under '
                                       'Folder.', parent=self.win)
        folder, stem = Path(sources[0][1]), sources[0][2]
        self.reel_window = ReelWindow(self.win, folder, stem, gpu=bool(self.gpu.get()), sources=sources,
                                      to_resolve=self.send and (lambda files, name: self.send(dict(
                                          action='reel', name=name, files=[Path(f).as_posix() for f in files]))))

    def show_queue(self):
        if self.waiting:
            self.queue_text.set(f'In the queue ({len(self.waiting)}), rendered first when you click Render:\n' + '\n'.join(self.waiting))
            self.unqueue_button.pack(side='right', padx=(0, 6))
        else:
            self.queue_text.set('Queue: render several timelines in one go.')
            self.unqueue_button.pack_forget()

    def empty_queue(self):
        if self.clear_queue:
            self.clear_queue()
        self.waiting, self.defaults['queued_files'] = [], []
        self.show_queue()
        self.refresh_table()

    def set_dark(self):
        self.settings['dark'] = bool(self.dark.get())
        theme.apply(self.win.master, self.settings['dark'])
        try:
            (self.home / 'settings.json').write_text(json.dumps(self.settings, indent=2), encoding='utf-8')
        except OSError:
            pass

    def setting(self, key):
        try:
            return max(0.0, float(self.values[key].get()))
        except (tk.TclError, ValueError):
            return d.DEFAULTS[key]

    def schedule(self):
        if self.pending:
            self.win.after_cancel(self.pending)
        self.pending = self.win.after(200, self.recompute)

    def recompute(self):
        self.pending = None
        primary = [t for t in self.tracks if t['envelope'] is not None and t['role'].get() == 'Primary']
        envelopes, thresholds = [t['envelope'] for t in primary], [self.threshold(t) for t in primary]
        audible = [t['envelope'] for t in self.tracks if t['envelope'] is not None and t['enabled']]
        min_length = self.setting('min_clip')
        if self.loaded is not None:
            self.sections = [dict(p, keep=True) for p in self.loaded]
        elif self.pauses.get():
            runs = d.active_runs(envelopes, thresholds)
            self.sections = d.find_sections(runs, self.duration, self.setting('min_silence'), self.setting('padding'),
                                            self.setting('min_burst'), min_length)
            self.sections = d.add_quiet(self.sections, self.duration, self.setting('min_quiet'))
            self.sections = d.cut_dead(self.sections, d.dead_spans(audible, self.setting('min_dead')), min_length)
            self.sections = d.split_long(self.sections, self.setting('max_length'), self.setting('cut_window'),
                                         envelopes, thresholds, min_length, runs, self.setting('padding'))
        else:
            self.sections = d.sound_clips(audible, envelopes, thresholds, self.duration, self.setting('min_dead'),
                                          min_length, self.setting('max_length'), self.setting('cut_window'),
                                          self.setting('padding'))
        for section in self.sections:
            section['use'] = section['keep']
        if self.edited and self.loaded is None:
            self.status.set('Settings changed, so manual trims were reset.')
        self.edited, self.selected = False, None
        self.refresh_table()
        self.draw()

    def included(self):
        return [s for s in self.sections if s['use'] and s['keep']]

    def first_number(self):
        """With thumbnails on, file numbers follow Next TEASER # (so the name matches the number on the thumbnail and
        Reset to 1 restarts both); otherwise they continue after the highest number in the folder or render queue."""
        if hasattr(self, 'teaser_next') and self.thumb_settings():
            return self.next_teaser()
        taken = d.existing_names(self.folder.get()) + list(self.request.get('queued', []))
        return d.next_number(self.stem.get().strip(), taken)

    def refresh_table(self):
        self.table.delete(*self.table.get_children())
        number = self.first_number()
        teaser_number = self.next_teaser() if hasattr(self, 'teaser_next') else 1
        for i, section in enumerate(self.sections):
            length = section['end'] - section['start']
            name = ''
            if section['use'] and section['keep']:
                marked = section.get('teaser_frames')
                teaser = f', teaser {float(marked / self.fps):.1f} s to marker' if marked else ''
                name, number = f'{self.stem.get().strip()} {number}  (+ {number}T{teaser})', number + 1
            use = ('✔ quiet' if section.get('quiet') else '✔') if section['use'] and section['keep'] else                 ('too short' if not section['keep'] else '—')
            shown = self.clip_thumb_seconds(section)
            thumb = ('—' if not self.thumb_settings() else 'cover only' if shown <= 0 else f'{shown:g} s') + \
                (' (this clip)' if 'thumb' in section and self.thumb_settings() else '')
            if section.get('thumb_all') and self.thumb_settings():
                thumb = 'whole clip (auto)' if section.get('thumb_auto') else 'whole clip'
            if self.thumb_settings() and section['use'] and section['keep']:
                thumb, teaser_number = f'TEASER {teaser_number} · {thumb}', teaser_number + 1
            self.table.insert('', 'end', iid=str(i), values=(use, name, clock(section['start']),
                                                              clock(section['end']), f'{length:.2f} s', thumb),
                              tags=() if section['keep'] else ('short',))
        if self.selected is not None and self.selected < len(self.sections):
            self.table.selection_set(str(self.selected))
        chosen = self.included()
        total = sum(s['end'] - s['start'] for s in chosen)
        plural = '' if len(chosen) == 1 else 's'
        self.whole_teaser_box.state(['!disabled'] if self.whole.get() else ['disabled'])
        self.whole_all_box.state(['!disabled'] if self.whole.get() and self.thumb_settings() else ['disabled'])
        swapped = ' shown as its thumbnail,' if self.whole_section.get('thumb_all') and self.thumb_settings() else ','
        whole = f' Plus "{self.stem.get().strip()} full"{" (+ fullT)" if self.whole_teaser.get() else ""}{swapped} the whole ' \
            'timeline.' if self.whole.get() else ''
        self.summary.set(f'{len(chosen)} clip{plural} + {len(chosen)} teaser{plural} · {clock(total)} total.{whole} '
                         f'Double-click a row to skip or include it.' if self.sections else 'No sound found on the primary tracks yet.')
        count = len(chosen) + self.whole.get()
        more = f' + queue ({len(self.waiting)})' if getattr(self, 'waiting', None) else ''
        self.render_button.configure(text=f"Render {count} clip{'' if count == 1 else 's'}{more}" if count else 'Render')

    def toggle(self):
        if self.selected is not None and self.sections[self.selected]['keep']:
            self.sections[self.selected]['use'] ^= True
            self.refresh_table()
            self.draw()

    def table_selected(self, event):
        chosen = self.table.selection()
        if chosen and int(chosen[0]) != self.selected:
            self.selected = int(chosen[0])
            self.show_clip_thumb()
            section = self.sections[self.selected]
            margin = max(5.0, (section['end'] - section['start']) * 0.1)
            self.view = [max(0.0, section['start'] - margin), min(self.duration, section['end'] + margin)]
            self.draw()

    # ---------- drawing ----------
    def x(self, seconds):
        width = self.canvas.winfo_width()
        return (seconds - self.view[0]) / (self.view[1] - self.view[0]) * width

    def t(self, x):
        width = max(1, self.canvas.winfo_width())
        return self.view[0] + x / width * (self.view[1] - self.view[0])

    def lane(self):
        free = self.canvas.winfo_height() - RULER - CLIP_LANE - 4
        return max(SLIM_LANE, min(160, free // max(1, len(self.tracks))))

    def lane_top(self, n):
        return RULER + CLIP_LANE + n * self.lane()

    def db_y(self, n, db):
        top = self.lane_top(n) + 4
        return top + (1 - (max(DB_MIN, min(0.0, db)) - DB_MIN) / -DB_MIN) * (self.lane() - 8)

    def draw(self):
        c = self.canvas
        c.delete('all')
        width, height = c.winfo_width(), c.winfo_height()
        span = self.view[1] - self.view[0]
        step = next((s for s in (0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600, 7200) if span / s <= width / 90), 7200)
        tick = (int(self.view[0] / step)) * step
        while tick <= self.view[1]:
            x = self.x(tick)
            c.create_line(x, RULER - 6, x, height, fill=COLORS['grid'])
            c.create_text(x + 3, 3, text=clock(tick)[:-3] if step >= 1 else clock(tick), anchor='nw',
                          fill=COLORS['dim'], font=('Segoe UI', 8))
            tick += step
        for n, track in enumerate(self.tracks):
            top = self.lane_top(n)
            c.create_rectangle(0, top + 2, width, top + self.lane() - 2, fill=COLORS['lane'], outline='')
        for i, s in enumerate(self.sections):
            if s['end'] < self.view[0] or s['start'] > self.view[1]:
                continue
            x0, x1 = self.x(s['start']), self.x(s['end'])
            color = COLORS['quiet' if s.get('quiet') else 'keep'] if s['keep'] and s['use'] else COLORS['off'] if s['keep'] else COLORS['short']
            c.create_rectangle(x0, RULER + 3, x1, RULER + CLIP_LANE - 3, fill=color, outline=COLORS['select']
                               if i == self.selected else '', width=2, stipple='' if s['keep'] else 'gray50')
            if s['keep'] and s['use']:
                marked = s.get('teaser_frames')
                teaser = s['start'] + float(marked / self.fps) if marked else min(s['end'], s['start'] + self.setting('teaser'))
                c.create_line(self.x(teaser), RULER + 3, self.x(teaser), RULER + CLIP_LANE - 3, fill=COLORS['bg'], dash=(2, 2))
        for n, track in enumerate(self.tracks):
            top = self.lane_top(n)
            primary = track['role'].get() == 'Primary'
            env = track['envelope']
            if env is not None and len(env):
                points, per = [], len(env) / self.duration * span / max(1, width)
                for px in range(0, width, 2):
                    a = int(self.t(px) / d.HOP)
                    b = max(a + 1, int(a + per * 2))
                    if a >= len(env) or b <= 0:
                        continue
                    points.append((px, self.db_y(n, max(env[max(0, a):b]))))
                if points:
                    base = top + self.lane() - 4
                    c.create_polygon([(points[0][0], base)] + points + [(points[-1][0], base)],
                                     fill=COLORS['primary'] if primary else COLORS['background'], outline='')
                if primary:
                    y = self.db_y(n, self.threshold(track))
                    c.create_line(0, y, width, y, fill=COLORS['threshold'], dash=(4, 3), width=2)
            c.create_text(6, top + 5, anchor='nw', fill=COLORS['text'], font=('Segoe UI', 9, 'bold'),
                          text=track['label'] + ('' if primary else '  (ignored)'))
        for s in self.sections:
            if s['keep'] and s['use']:
                for edge in (s['start'], s['end']):
                    c.create_line(self.x(edge), RULER + CLIP_LANE, self.x(edge), height, fill=COLORS['keep'], width=2)

    # ---------- mouse ----------
    def under(self, x, y):
        if RULER <= y < RULER + CLIP_LANE:
            for i, s in enumerate(self.sections):
                for edge in ('start', 'end'):
                    if abs(self.x(s[edge]) - x) <= 6:
                        return ('edge', i, edge)
        n = int((y - RULER - CLIP_LANE) // self.lane()) if y >= RULER + CLIP_LANE else -1
        if 0 <= n < len(self.tracks) and self.tracks[n]['role'].get() == 'Primary' and self.tracks[n]['envelope'] is not None:
            if abs(self.db_y(n, self.threshold(self.tracks[n])) - y) <= 6:
                return ('threshold', n, None)
        return ('pan', None, None)

    def hover(self, event):
        kind = self.under(event.x, event.y)[0]
        self.canvas.configure(cursor={'edge': 'sb_h_double_arrow', 'threshold': 'sb_v_double_arrow'}.get(kind, 'fleur'))

    def press(self, event):
        self.drag = self.under(event.x, event.y) + (event.x, list(self.view), False)

    def motion(self, event):
        if not self.drag:
            return
        kind, a, b, x0, view, _ = self.drag
        self.drag = self.drag[:5] + (True,)
        if kind == 'pan':
            shift = (x0 - event.x) / max(1, self.canvas.winfo_width()) * (view[1] - view[0])
            shift = max(-view[0], min(self.duration - view[1], shift))
            self.view = [view[0] + shift, view[1] + shift]
        elif kind == 'threshold':
            top = self.lane_top(a) + 4
            db = DB_MIN * ((event.y - top) / (self.lane() - 8))
            self.tracks[a]['threshold'].set(round(max(DB_MIN, min(0.0, db)), 1))
        else:
            s = self.sections[a]
            seconds = round(self.t(event.x) * float(self.fps)) / float(self.fps)
            low = self.sections[a - 1]['end'] if b == 'start' and a > 0 else 0.0
            high = self.sections[a + 1]['start'] if b == 'end' and a + 1 < len(self.sections) else self.duration
            cap = self.setting('max_length') or self.duration
            if b == 'start':
                s['start'] = max(low, s['end'] - cap, min(s['end'] - 1, seconds))
            else:
                s['end'] = min(high, s['start'] + cap, max(s['start'] + 1, seconds))
            s['keep'] = s['end'] - s['start'] > self.setting('min_clip')
            s.pop('frames', None)
            s.pop('teaser_frames', None)
            s['use'] = s['use'] or s['keep']
            self.edited, self.selected = True, a
            self.refresh_table()
        self.draw()

    def release(self, event):
        if self.drag and self.drag[0] == 'pan' and not self.drag[5] and RULER <= event.y < RULER + CLIP_LANE:
            seconds = self.t(event.x)
            hit = [i for i, s in enumerate(self.sections) if s['start'] <= seconds <= s['end']]
            if hit:
                self.selected = hit[0]
                self.table.selection_set(str(hit[0]))
                self.table.see(str(hit[0]))
                self.draw()
        self.drag = None

    def wheel(self, event):
        anchor = self.t(event.x)
        scale = 0.8 if event.delta > 0 else 1.25
        span = min(self.duration, max(2.0, (self.view[1] - self.view[0]) * scale))
        start = max(0.0, min(self.duration - span, anchor - (anchor - self.view[0]) * span / (self.view[1] - self.view[0])))
        self.view = [start, start + span]
        self.draw()

    def fit(self):
        self.view = [0.0, max(self.duration, 1.0)]
        self.draw()

    # ---------- finish ----------
    def browse(self):
        folder = filedialog.askdirectory(parent=self.win, initialdir=self.folder.get())
        if folder:
            self.folder.set(folder)

    def render(self, action='render'):
        """Render the chosen clips, or (action 'cuts') lay them out on a review timeline in Resolve."""
        stem, folder = self.stem.get().strip(), Path(self.folder.get().strip())
        if not stem or any(ch in stem for ch in '\\/:*?"<>|'):
            return messagebox.showerror('File name', 'Enter a file name without \\ / : * ? " < > |', parent=self.win)
        if not folder.is_absolute():
            return messagebox.showerror('Folder', 'Choose an output folder.', parent=self.win)
        if self.subtitles.get() and action != 'cuts':
            import subtitles
            if not (subtitles.ready(self.home) and subtitles.sounds_ready(self.home)):
                return self.offer_speech(rendering=True)
            if self.subtitle_style.get().strip():
                import textplus
                try:
                    textplus.read(self.subtitle_style.get().strip())
                except (OSError, ValueError) as problem:
                    return messagebox.showerror('Subtitles', f'The Text+ file for the subtitle look could not be used:\n{problem}',
                                                parent=self.win)
        if (self.intro_videos.get() or self.intro_teasers.get()) and action in ('render', 'queue'):
            from media import audio_channels
            sound = self.intro.get().strip()
            try:
                usable = Path(sound).is_file() and audio_channels(sound)
            except ValueError:
                usable = False
            if not usable:
                return messagebox.showerror('Sound at the start', f'This is not a sound file that can be used:\n{sound or "(none chosen)"}',
                                            parent=self.win)
        thumb = self.thumb_settings()
        if action == 'queue':            # the same as Render, but the batch waits in the helper's queue
            self.queue_only, action = True, 'render'
        elif action == 'render':
            self.queue_only = False
        clips = [(i, s['start'], s['end']) for i, s in enumerate(self.sections) if s['use'] and s['keep']]
        if thumb and action != 'cuts' and self.auto_still.get() and clips and clips != self.still_checked:
            # First find the clips whose video is only a still card, so the card is never shown; then carry on.
            if not self.after_still:
                self.after_still = 'queue' if self.queue_only else action
                self.find_still_clips()
            return
        pictures = [('background picture', p) for p in thumb['backgrounds']] + \
            [('character picture', p) for p in thumb['characters']] if thumb else []
        for label, path in pictures + [('titles file', thumb and thumb['titles']), ('logo', thumb and thumb['logo']),
                                       ('title font', thumb and thumb['title_font']), ('label font', thumb and thumb['label_font'])]:
            if path and not Path(path).is_file():
                return messagebox.showerror('Thumbnail', f'The {label} was not found:\n{path}', parent=self.win)
        teaser_frames = round(self.setting('teaser') * float(self.fps))
        jobs, number = [], self.first_number()
        for s in self.included():
            first, last = s.get('frames') or d.to_frames(s['start'], s['end'], self.fps)
            name = f'{stem} {number}'
            for output in (name, name + 'T'):
                if str(folder / output).lower() in self.defaults.get('queued_files', []):
                    return messagebox.showerror('Already in the queue', f'{output}.mp4 is already in the queue for that '
                                                'folder.\n\nGive this timeline its own file name or folder.', parent=self.win)
                if (folder / (output + '.mp4')).exists():
                    return messagebox.showerror('Already exists', f'{output}.mp4 already exists in that folder.\n\n'
                                                'Change the file name, the folder or Next TEASER #.', parent=self.win)
            base = self.target['start'] if self.target else self.timeline['start']
            jobs.append(dict(name=name, teaser=name + 'T', mark_in=base + first, thumb_seconds=self.clip_thumb_seconds(s),
                             thumb_all='auto' if s.get('thumb_auto') else bool(s.get('thumb_all')),
                             mark_out=base + last, frames=last - first + 1, first=first, last=last,
                             # a marker on the cuts timeline ends the teaser; else the setting (short clip: whole clip)
                             teaser_frames=s.get('teaser_frames') or min(teaser_frames, last - first + 1),
                             start=s['start'], end=s['end']))
            number += 1
        sections = self.included()
        if self.whole.get() and action != 'cuts':
            name, extra = f'{stem} full', 1
            with_teaser = bool(self.whole_teaser.get())
            while any((folder / (output + '.mp4')).exists() for output in (name, name + 'T')):
                extra += 1
                name = f'{stem} full {extra}'
            if self.target:
                first = min(p['frames'][0] for p in self.loaded)
                last = max(p['frames'][1] for p in self.loaded)
            else:
                first, last = 0, self.timeline['end'] - self.timeline['start'] - 1
            base = self.target['start'] if self.target else self.timeline['start']
            jobs.append(dict(name=name, teaser=name + 'T', mark_in=base + first, mark_out=base + last, whole=True,
                             skip_teaser=not with_teaser,
                             frames=last - first + 1, first=first, last=last,
                             thumb_all=self.whole_section.get('thumb_all') and
                             ('auto' if self.whole_section.get('thumb_auto') else True),
                             thumb_seconds=self.duration + 1.0 if self.whole_section.get('thumb_all') else self.thumb_default(),
                             teaser_frames=min(teaser_frames, last - first + 1), start=0.0, end=self.duration))
            sections.append(self.whole_section)
        if not jobs:
            return
        folder.mkdir(parents=True, exist_ok=True)
        if action == 'cuts':
            self.busy = True
            clips = [dict(first=j['first'], last=j['last']) for j in jobs]
            record = dict(stem=stem, output=str(folder), teaser_frames=teaser_frames,
                          fade=self.setting('fade'), clip_fade=self.setting('clip_fade'))
            threading.Thread(target=self.prepare_stills, args=(clips, teaser_frames, record), daemon=True).start()
            return
        if action == 'thumbnails' and not thumb:
            return messagebox.showerror('Thumbnail', 'Choose a background picture first.', parent=self.win)
        if thumb:
            # Titles and TEASER numbers are fixed now, so the review shows exactly what gets rendered. A clip keeps
            # the title and its own layout from an earlier Edit thumbnails.
            from thumbnail import deal_titles, load_titles
            # An edited or different titles file deals every clip a title again.
            titles_now = (thumb['titles'], changed_at(thumb['titles']))
            if titles_now != getattr(self, 'titles_dealt', titles_now):
                for section in self.sections + [self.whole_section]:
                    section.pop('thumb_title', None)
            self.titles_dealt = titles_now
            missing = sum(1 for s in sections if 'thumb_title' not in s)
            dealt = iter(deal_titles(load_titles(thumb['titles']), missing) if thumb['titles'] and missing else [])
            # Several backgrounds, character pictures or title colours: each clip gets one at random (all are used
            # before any repeats) and keeps it, like its title.
            for key, choices, least in (('thumb_background', thumb['backgrounds'], 2), ('thumb_character', thumb['characters'], 1),
                                        ('thumb_title_color', thumb['title_colors'], 2)):
                bare = [s for s in sections if not s.get(key)]
                if len(choices) >= least and bare:
                    for section, choice in zip(bare, deal_titles(choices, len(bare))):
                        section[key] = choice
            for n, (job, section) in enumerate(zip(jobs, sections)):
                if 'thumb_title' not in section:
                    section['thumb_title'] = next(dealt, '')
                job.update(title=section['thumb_title'], teaser_index=None if job.get('whole') else self.next_teaser() + n)
                if section.get('thumb_layout'):
                    job['layout'] = section['thumb_layout']
                if section.get('thumb_label'):
                    job['label'] = section['thumb_label']
                for key, field in (('thumb_background', 'background'), ('thumb_character', 'character'),
                                   ('thumb_title_color', 'title_color')):
                    if section.get(key):
                        job[field] = section[key]

            def keep_edits():
                for job, section in zip(jobs, sections):
                    section['thumb_title'] = job['title']
                    section['thumb_layout'] = job.get('layout')
                    section['thumb_label'] = job.get('label')
                    section['thumb_background'] = job.get('background')
                    section['thumb_character'] = job.get('character')
                    section['thumb_title_color'] = job.get('title_color')
                self.back_from_review(thumb)

            # The thumbnail editor shows (and keeps text out of) where the visualizer will be, and where subtitles go;
            # its red and yellow boxes change the visualizer's size and the subtitles' place right in these.
            thumb['visualizer'] = dict(mode=VISUALIZER[self.visualizer.current()][0], look=self.visualizer_look)
            thumb['subtitles'] = dict(on=bool(self.subtitles.get()), place=self.subtitle_place, colours=dict(self.subtitle_colours))
            screencaps = self.screencaps()
            # This window stays up until the thumbnail editor is there, so there is never a moment with nothing on screen.
            self.status.set('Opening the thumbnail editor…')
            self.win.update_idletasks()
            if action == 'thumbnails':
                ThumbnailReview(self.win, jobs, thumb, keep_edits, keep_edits, finish_label='Done', screencaps=screencaps)
            else:
                ThumbnailReview(self.win, jobs, thumb, lambda: self.send_render(stem, folder, teaser_frames, jobs, thumb),
                                keep_edits, screencaps=screencaps,
                                finish_label=f'Add {len(jobs)} clips to the queue' if self.queue_only else None)
            self.status.set('')
            return self.win.withdraw()
        self.send_render(stem, folder, teaser_frames, jobs, thumb)

    def back_from_review(self, thumb):
        """Keep the batch layout edited in the review (and its extra text) when going back to the window."""
        self.thumb_layout = thumb['layout']
        self.quiet = True
        if thumb['background'] not in thumb['backgrounds']:          # one picture was chosen for all in the editor
            self.thumb_background.set(thumb['background'])
        self.title_colors = list(thumb['title_colors'])
        self.show_title_colors()
        for kind, var, box in zip(('text', 'text2'), (self.extra_text, self.extra_text2), self.extra_text_boxes):
            var.set(thumb['layout'][kind].get('value', ''))
            box.delete('1.0', 'end')
            box.insert('1.0', var.get())
        self.quiet = False
        self.win.deiconify()

    def next_teaser(self):
        try:
            return max(1, int(self.teaser_next.get()))
        except (tk.TclError, ValueError):
            return 1

    def send_render(self, stem, folder, teaser_frames, jobs, thumb):
        visualizer = VISUALIZER[self.visualizer.current()][0]        # read before the window is closed
        roles = dict(self.settings.get('roles', {}))
        roles.update({t['name'] or f"A{t['index']}": t['role'].get() for t in self.tracks})
        self.settings.update({key: self.setting(key) for key in d.DEFAULTS}, roles=roles, pauses=self.pauses.get(),
                             whole=self.whole.get(), whole_teaser=self.whole_teaser.get(), gpu=self.gpu.get(),
                             visualizer=visualizer, visualizer_style=dict(self.visualizer_look), subtitles=self.subtitles.get(),
                             subtitle_style=self.subtitle_style.get().strip(), subtitle_colours=dict(self.subtitle_colours),
                             intro=self.intro.get().strip(), intro_videos=self.intro_videos.get(), intro_teasers=self.intro_teasers.get(),
                             subtitle_place=dict(self.subtitle_place), auto_still=self.auto_still.get())
        intro = dict(intro=self.intro.get().strip(), intro_videos=bool(self.intro_videos.get()),
                     intro_teasers=bool(self.intro_teasers.get()))
        self.cancel.set()
        self.win.destroy()
        self.on_render(dict(**intro, stem=stem, output=str(folder), fps=str(self.fps), teaser_frames=teaser_frames,
                            thumb=thumb, queue_only=self.queue_only,
                            fade=self.setting('fade'), clip_fade=self.setting('clip_fade'), jobs=jobs, gpu=bool(self.gpu.get()), subtitles=bool(self.subtitles.get()),
                            subtitle_style=self.subtitle_style.get().strip(), subtitle_colours=dict(self.subtitle_colours),
                            subtitle_place=dict(self.subtitle_place),
                            visualizer=visualizer, visualizer_style=dict(self.visualizer_look),
                            timeline=self.target['name'] if self.target else None,
                            tracks={t['label']: dict(role=t['role'].get(), threshold=self.threshold(t))
                                    for t in self.tracks}))

    def changed(self):
        """A setting, role or level changed: go back to automatic cuts on the scanned timeline."""
        if self.quiet:
            return
        if self.loaded is not None:
            self.status.set('Settings changed: showing automatic cuts again. Load edits to get your Resolve pieces back.')
        self.loaded = self.target = None
        self.schedule()

    def prepare_stills(self, clips, teaser_frames, record):
        """Turn still images on video tracks into videos of their item's length (cached), then ask Resolve
        to build the cuts timeline with them, so a still is not cut down to a single frame."""
        try:
            timeline, stills = self.request['timeline'], {}
            width, height = int(timeline.get('width') or 1920), int(timeline.get('height') or 1080)
            items = [(t['index'], i) for t in timeline['video'] for i in t['items']
                     if i.get('path') and Path(i['path']).suffix.lower() in STILL_TYPES]
            for n, (index, item) in enumerate(items, 1):
                self.win.after(0, self.status.set, f'Preparing still image {n} of {len(items)} for the cuts timeline…')
                frames = int(item['end'] - item['start'])
                path = Path(item['path'])
                stat = path.stat()
                key = hashlib.sha1(f'{path}|{stat.st_mtime_ns}|{stat.st_size}|{frames}|{self.fps}|{width}x{height}'
                                   .encode()).hexdigest()[:16]
                video = still_video(path, frames, self.fps, width, height, self.home / 'stills' / f'{path.stem} {key}.mp4')
                stills[f"video{index}:{int(item['start'])}"] = video.as_posix()
            command = dict(action='cuts', teaser=teaser_frames, clips=clips, **({'stills': stills} if stills else {}))
            self.win.after(0, self.status.set, 'Making the cuts timeline in Resolve…')
            self.win.after(0, lambda: self.send(command, record=record))
        except Exception as error:
            self.win.after(0, self.on_result, dict(status='command_error', message=str(error)))

    def undo_cuts(self):
        self.busy = True
        self.status.set(f'Deleting "{self.cuts_name}" from Resolve…')
        self.send(dict(action='undo', timeline=self.cuts_name))

    def load_edits(self):
        self.busy = True
        self.status.set(f'Reading "{self.cuts_name}" from Resolve…')
        self.send(dict(action='pieces', timeline=self.cuts_name))

    def on_result(self, result):
        """A reply from Resolve to Make cuts or Load edits."""
        if not self.win.winfo_exists():
            return
        self.busy = False
        if result['status'] == 'cuts_ready':
            self.cuts_name = result['timeline']
            self.status.set(f'Made "{self.cuts_name}" in Resolve. Edit it there (blade to cut, delete a through edit '
                            'to merge, delete a piece to skip it), then click Load edits from Resolve.')
        elif result['status'] == 'reel_ready':
            self.status.set(result.get('message', '') + ' Review it in Resolve; it is open now.')
            window = getattr(self, 'reel_window', None)
            if window and window.win.winfo_exists():
                window.status.set(f'"{result["timeline"]}" is open in Resolve for review. Render it from Resolve\'s Deliver '
                                  'page, or come back and click Make reel.')
        elif result['status'] == 'undone':
            if result.get('ended'):          # the window was opened on that cuts timeline: nothing left to render
                return self.close_quietly()
            self.cuts_name, self.loaded, self.target = None, None, None
            self.recompute()
            self.status.set(f'Deleted "{result["timeline"]}" and went back to your timeline. Showing automatic cuts.')
        elif result['status'] == 'pieces':
            start = int(result['start'])
            self.loaded = d.pieces_from(result['pieces'], result.get('markers') or [], start, self.fps)
            self.target = dict(name=result['timeline'], start=start)
            self.recompute()
            marked = sum(1 for p in self.loaded if p['teaser_frames'])
            self.status.set(f'Loaded {len(self.loaded)} pieces from "{result["timeline"]}"'
                            + (f', {marked} with a marker ending the teaser' if marked else '')
                            + '. Render renders them from that timeline. Changing a setting goes back to automatic cuts.')
        else:
            self.status.set('')
            message = result.get('message', 'Resolve could not do that.')
            self.status.set('Resolve: ' + message)
            # Shown after the helper's loop returns, so an open dialog never holds it up.
            self.win.after(0, lambda: messagebox.showerror('Resolve', message, parent=self.win))

    def close_quietly(self):
        self.cancel.set()
        if self.win.winfo_exists():
            self.win.destroy()

    def close(self):
        self.cancel.set()
        self.win.destroy()
        self.on_cancel()
