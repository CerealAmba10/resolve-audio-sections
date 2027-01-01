"""FFmpeg/FFprobe calls: per-track loudness envelopes, teaser cutting and output checks."""
import array
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from detection import FLOOR_DB, HOP
from ffmpeg_tools import tool_path

SAMPLE_RATE = 16000


class Cancelled(Exception):
    pass


def resource_path(name):
    return Path(getattr(sys, '_MEIPASS', Path(__file__).parent)) / name


def tool(name):
    return str(tool_path(name, resource_path('')))


def run(args, cancel=None, timeout=None, **kwargs):
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0)
    if cancel is None:
        return subprocess.run(args, capture_output=True, encoding='utf-8', errors='replace', creationflags=flags,
                              timeout=timeout, **kwargs)
    # Stoppable: `cancel` is checked every second, so Stop ends even an hours-long encode (raises Cancelled).
    process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding='utf-8', errors='replace',
                               creationflags=flags, **kwargs)
    deadline = time.time() + timeout if timeout else None
    while True:
        try:
            out, err = process.communicate(timeout=1)
            return subprocess.CompletedProcess(args, process.returncode, out, err)
        except subprocess.TimeoutExpired:
            late = deadline is not None and time.time() > deadline
            if cancel.is_set() or late:
                process.kill()
                process.communicate()
                if late:
                    raise subprocess.TimeoutExpired(args, timeout)
                raise Cancelled()


def audio_channels(path):
    """Channel count of each embedded audio stream, in file order."""
    result = run([tool('ffprobe'), '-v', 'error', '-select_streams', 'a', '-show_entries',
                  'stream=channels', '-of', 'json', str(path)], timeout=60)
    if result.returncode:
        raise ValueError(f'Cannot read audio from {Path(path).name}: {result.stderr[-500:]}')
    return [int(s.get('channels', 0)) for s in json.loads(result.stdout).get('streams', [])]


def mapped_channels(mapping, streams):
    """0-based flattened channel indexes Resolve routes into a timeline item, or None for all.

    Resolve's channel_idx values are 1-based over the file's embedded channels, stream by
    stream. Links to separate audio files (indexes past the embedded count) fall back to all.
    """
    try:
        track = next(iter(json.loads(mapping)['track_mapping'].values()))
    except (TypeError, ValueError, KeyError, StopIteration, AttributeError):
        return None
    if track.get('mute'):
        return []
    picked = sorted({int(i) - 1 for i in track.get('channel_idx', []) if int(i) > 0})
    if not picked or picked[-1] >= sum(streams):
        return None
    return picked


def item_filter(streams, channels):
    """Decode only the streams holding the routed channels, stack them, then pick those channels."""
    offsets = [sum(streams[:i]) for i in range(len(streams))]
    used = [i for i, n in enumerate(streams) if n and (channels is None or
                                                      any(offsets[i] <= c < offsets[i] + n for c in channels))]
    # Generic "Nc" layouts let amerge stack streams whose named layouts overlap (stereo + stereo, mono + 5.1).
    chain = ''.join(f'[0:a:{i}]aresample={SAMPLE_RATE},channelmap=map={"|".join(map(str, range(streams[i])))}:'
                    f'channel_layout={streams[i]}c[s{i}];' for i in used)
    chain += ''.join(f'[s{i}]' for i in used)
    chain += f'amerge=inputs={len(used)},' if len(used) > 1 else 'anull,'
    if channels is not None:
        base = {i: sum(streams[j] for j in used if j < i) - offsets[i] for i in used}
        stream_of = lambda c: next(i for i in used if offsets[i] <= c < offsets[i] + streams[i])
        picked = [c + base[stream_of(c)] for c in channels]
        chain += f'pan={len(picked)}c|' + '|'.join(f'c{n}=c{c}' for n, c in enumerate(picked)) + ','
    # RMS over all selected channels together: stereo antiphase cannot cancel out.
    return chain + (f'highpass=f=60,asetnsamples=n={round(SAMPLE_RATE * HOP)}:p=0,'
                    'astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=RMS_level,'
                    'ametadata=mode=print:key=lavfi.astats.Overall.RMS_level:file=-')


def item_envelope(path, source_start, duration, mapping, cancel=None, progress=lambda fraction: None):
    """RMS dBFS every HOP seconds for [source_start, source_start + duration) of one file."""
    streams = audio_channels(path)
    count = round(duration / HOP)
    if not streams:
        return array.array('f', [FLOOR_DB] * count)
    channels = mapped_channels(mapping, streams)
    if channels == []:
        return array.array('f', [FLOOR_DB] * count)
    args = [tool('ffmpeg'), '-hide_banner', '-nostdin', '-nostats', '-v', 'error',
            '-protocol_whitelist', 'file,pipe', '-ss', f'{source_start:.6f}', '-t', f'{duration:.6f}',
            '-i', str(path), '-vn', '-sn', '-dn', '-filter_complex', item_filter(streams, channels),
            '-f', 'null', '-']
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding='utf-8',
                            errors='replace', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    errors = []
    reader = threading.Thread(target=lambda: errors.append(proc.stderr.read()), daemon=True)
    reader.start()
    values = array.array('f')
    try:
        for line in proc.stdout:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            if line.startswith('lavfi.astats.Overall.RMS_level='):
                text = line.split('=', 1)[1].strip()
                value = float(text) if text not in ('-inf', 'inf', 'nan') else FLOOR_DB
                values.append(max(FLOOR_DB, value))
                if len(values) % 2000 == 0:
                    progress(min(1.0, len(values) / max(1, count)))
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        reader.join(5)
        proc.stdout.close()
        proc.stderr.close()
    if proc.returncode:
        raise ValueError(f'Audio scan failed for {Path(path).name}:\n' + ''.join(errors)[-800:])
    values.extend([FLOOR_DB] * max(0, count - len(values)))
    return values[:count]


def track_envelope(track, timeline, cancel=None, progress=lambda fraction: None):
    """Rebuild one Resolve audio track's loudness over timeline time from its items."""
    fps, start = timeline['fps'], timeline['start']
    total = round(float((timeline['end'] - start) / fps) / HOP)
    envelope = array.array('f', [FLOOR_DB] * total)
    items = [i for i in track['items'] if i.get('enabled', True) and i.get('path')]
    for n, item in enumerate(items):
        offset = round(float((item['start'] - start) / fps) / HOP)
        duration = float((item['end'] - item['start']) / fps)
        values = item_envelope(item['path'], item['source_seconds'], duration, item.get('mapping'), cancel,
                               lambda share, n=n: progress((n + share) / len(items)))
        for i, value in enumerate(values, offset):
            if 0 <= i < total and value > envelope[i]:
                envelope[i] = value
        progress((n + 1) / len(items))
    return envelope


def frame_count(path):
    """Video frames in a file: from its header, else counted packet by packet (some MP4s leave it out)."""
    for entries in (['-show_entries', 'stream=nb_frames'], ['-count_packets', '-show_entries', 'stream=nb_read_packets']):
        result = run([tool('ffprobe'), '-v', 'error', '-select_streams', 'v:0', *entries, '-of', 'default=nw=1:nk=1',
                      str(path)], timeout=600)
        try:
            return int(result.stdout.strip().splitlines()[0])
        except (ValueError, IndexError):
            continue
    return None


def clip_complete(path, frames):
    """Whether a clip Resolve is writing is finished: its header lists (nearly) all `frames` frames. An unfinished
    MP4 has no header yet, so this stays False until Resolve closes the file."""
    if not Path(path).is_file():
        return False
    result = run([tool('ffprobe'), '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=nb_frames',
                  '-of', 'default=nw=1:nk=1', str(path)], timeout=60)
    try:
        found = int(result.stdout.strip().splitlines()[0])
    except (ValueError, IndexError):
        return False
    return found >= frames - max(3, round(frames * 0.005))


def video_size(path):
    result = run([tool('ffprobe'), '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height',
                  '-of', 'csv=p=0', str(path)], timeout=60)
    width, height = result.stdout.strip().splitlines()[0].split(',')[:2]
    return int(width), int(height)


CPU_ENCODER = ['libx264', '-preset', 'medium', '-crf', '16']
GPU_ENCODERS = (['h264_nvenc', '-preset', 'p5', '-rc', 'vbr', '-cq', '22', '-b:v', '0'],          # NVIDIA
                ['h264_amf', '-quality', 'quality', '-rc', 'cqp', '-qp_i', '21', '-qp_p', '21', '-qp_b', '23'],   # AMD
                ['h264_qsv', '-global_quality', '21'])                                            # Intel
use_gpu = False           # set from the batch: encode on the graphics card when one of the encoders works
_gpu_encoder = []


def gpu_encoder():
    """The first graphics-card H.264 encoder that really works on this computer (tried once), or None."""
    if not _gpu_encoder:
        _gpu_encoder.append(None)
        for choice in GPU_ENCODERS:
            try:
                tried = run([tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                             'color=black:s=640x360:r=30:d=0.5', '-c:v', *choice, '-pix_fmt', 'yuv420p', '-f', 'null', '-'],
                            timeout=60)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if tried.returncode == 0:
                _gpu_encoder[0] = choice
                break
    return _gpu_encoder[0]


def encode(source, target, fps, frames=None, fade=0.0, thumb=None, thumb_seconds=0.0, total=None, cancel=None, strip=None, subs=None,
           intro=None):
    """Re-encode (optionally only the first `frames` frames) with: the thumbnail picture shown for the first
    `thumb_seconds` (sound keeps playing), a fade-out over the last `fade` seconds, and the thumbnail as the
    MP4 cover image. `thumb` must be a picture at the video's size. `strip` is (video, x, y): the audio visualizer,
    laid along the bottom, over the thumbnail too. `subs` is a subtitle file (.ass, with a "fonts" folder beside
    it) burned in on top of everything. `intro` is a sound file played over the start, along with the clip's own
    sound; the clip gets no longer."""
    # The fade-out starts `fade` before the end, so the length must be right: the frames kept, else the clip's
    # known length (`total`), else counted from the file.
    length = frames or total or frame_count(source)
    if fade > 0 and not length:
        raise ValueError(f'Could not tell how long {Path(source).name} is, so its fade-out was not applied.')
    seconds = float((length or 0) / fps)
    chain, current = [], '[0:v]'
    if thumb and thumb_seconds > 0:
        chain.append(f"{current}[1:v]overlay=0:0:enable='lt(t,{thumb_seconds:.6f})'[shown]")
        current = '[shown]'
    if strip:
        chain.append(f'{current}[{2 if thumb else 1}:v]overlay={strip[1]}:{strip[2]}:eof_action=pass[lined]')
        current = '[lined]'
    if subs:
        # named relative to its folder (FFmpeg runs there): Windows paths need awkward escaping inside a filter
        chain.append(f'{current}ass={Path(subs).name}:fontsdir=fonts[worded]')
        current = '[worded]'
    start = max(0.0, seconds - fade)
    untouched = not frames and fade <= 0 and current == '[0:v]'        # only the sound changes: keep the picture as it is
    if not untouched:
        chain.append(f'{current}' + (f'fade=t=out:st={start:.6f}:d={fade:.6f}' if fade > 0 else 'null') + '[v]')
    quieten = f'afade=t=out:st={start:.6f}:d={fade:.6f}' if fade > 0 else ''
    sound = ['-map', '0:a?', *(['-af', quieten] if quieten else [])]
    if intro:
        def even(path):      # stereo at 48 kHz; mono is copied to both sides, as FFmpeg's own conversion makes it 3 dB quieter
            return ('pan=stereo|c0=c0|c1=c0,' if audio_channels(path)[0] == 1 else '') + \
                'aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo'
        chain.append(f'[{1 + bool(thumb) + bool(strip)}:a:0]{even(intro)}' + (f',atrim=0:{seconds:.6f}' if length else '') + '[intro]')
        mixed = '[intro]'
        if audio_channels(source):
            # both at full volume; the limiter only steps in where the two together would clip
            chain.append(f'[0:a:0]{even(source)}[own];[own][intro]amix=inputs=2:duration=first:normalize=0,'
                         'alimiter=limit=0.97:level=0:latency=1[both]')
            mixed = '[both]'
        chain.append(f"{mixed}{quieten or 'anull'}[a]")
        sound = ['-map', '[a]']
    args = [tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-protocol_whitelist', 'file,pipe', '-y',
            '-i', str(source), *(['-i', str(thumb)] if thumb else []), *(['-i', str(strip[0])] if strip else []),
            *(['-i', str(intro)] if intro else []), *(['-filter_complex', ';'.join(chain)] if chain else []),
            '-map', '0:v:0' if untouched else '[v]', *sound,
            *(['-frames:v:0', str(frames), '-t', f'{seconds:.6f}'] if frames else []),
            '-c:v:0', 'ENCODER', *([] if untouched else ['-pix_fmt', 'yuv420p']), '-c:a', 'aac', '-b:a', '320k', '-ar', '48000']
    if thumb:
        args += ['-map', '1:v', '-c:v:1', 'mjpeg', '-q:v:1', '2', '-disposition:v:1', 'attached_pic']
    args += ['-movflags', '+faststart', str(target)]
    at = args.index('ENCODER')
    # On the graphics card if asked and possible; the processor encoder is also the fallback if that fails.
    for encoder in [['copy']] if untouched else ([gpu_encoder()] if use_gpu and gpu_encoder() else []) + [CPU_ENCODER]:
        # A whole-timeline clip can be hours long; allow well beyond real time before calling FFmpeg stuck.
        try:
            result = run(args[:at] + encoder + args[at + 1:], timeout=max(3600, seconds * 4), cancel=cancel,
                         cwd=str(Path(subs).parent) if subs else None)
        except Cancelled:
            Path(target).unlink(missing_ok=True)
            raise
        if result.returncode == 0:
            break
    if result.returncode:
        Path(target).unlink(missing_ok=True)
        raise ValueError(f'Could not make {Path(target).name}:\n{result.stderr[-800:]}')


def screencap(source, seconds, target):
    """One full-size frame of `source` at `seconds`, saved as a JPEG (written whole or not at all)."""
    partial = Path(target).with_name(Path(target).stem + '.part.jpg')
    result = run([tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-y',
                  *(['-ss', f'{seconds:.3f}'] if seconds > 0 else []), '-i', str(source), '-frames:v', '1', '-q:v', '2',
                  str(partial)], timeout=120)
    if result.returncode or not partial.is_file():
        partial.unlink(missing_ok=True)
        raise ValueError(f'Could not grab a frame of {Path(source).name}:\n{result.stderr[-500:]}')
    partial.replace(target)


def tiny_frame(source, seconds):
    """A 32x18 greyscale miniature of the frame at `seconds` (576 bytes), for telling whether a picture changes."""
    result = subprocess.run([tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error',
                             *(['-ss', f'{seconds:.3f}'] if seconds > 0 else []), '-i', str(source), '-frames:v', '1',
                             '-vf', 'scale=32:18,format=gray', '-f', 'rawvideo', '-'], capture_output=True, timeout=120,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return result.stdout if len(result.stdout) == 576 else None


def duration(path):
    """Length of a media file in seconds, or None."""
    result = run([tool('ffprobe'), '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', str(path)],
                 timeout=60)
    try:
        return float(result.stdout.strip().splitlines()[0])
    except (ValueError, IndexError):
        return None


def make_reel(clips, target, fade=0.5, cancel=None, gpu=False, lead_in=False):
    """Join clips back to back into one video: each fades out to black and silence over `fade` seconds and the next
    fades in (the first too with `lead_in`). All are fitted to the first clip's size and frame rate; a clip
    without sound gets silence."""
    clips = [Path(clip) for clip in clips]
    lengths = [duration(clip) for clip in clips]
    if not all(lengths):
        raise ValueError('Could not read ' + ', '.join(c.name for c, length in zip(clips, lengths) if not length) + '.')
    width, height = video_size(clips[0])
    rate = run([tool('ffprobe'), '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=r_frame_rate',
                '-of', 'default=nw=1:nk=1', str(clips[0])], timeout=60).stdout.strip().splitlines()[0]
    inputs, chain, joined = [], [], ''
    for n, (clip, length) in enumerate(zip(clips, lengths)):
        inputs += ['-i', str(clip)]
        soft = min(fade, length / 2)
        fades = ([f'fade=t=in:st=0:d={soft:.3f}'] if (n or lead_in) and soft else []) + \
            ([f'fade=t=out:st={length - soft:.3f}:d={soft:.3f}'] if soft else [])
        chain.append(f'[{n}:v:0]scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,'
                     f'setsar=1,fps={rate},format=yuv420p' + ''.join(',' + f for f in fades) + f'[v{n}]')
        sound = f'[{n}:a:0]' if audio_channels(clip) else f'aevalsrc=0:d={length:.3f}[q{n}];[q{n}]'
        afades = ([f'afade=t=in:st=0:d={soft:.3f}'] if (n or lead_in) and soft else []) + \
            ([f'afade=t=out:st={length - soft:.3f}:d={soft:.3f}'] if soft else [])
        chain.append(f'{sound}aresample=48000,aformat=channel_layouts=stereo' + ''.join(',' + f for f in afades) + f'[a{n}]')
        joined += f'[v{n}][a{n}]'
    chain.append(f'{joined}concat=n={len(clips)}:v=1:a=1[v][a]')
    args = [tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-y', *inputs, '-filter_complex', ';'.join(chain),
            '-map', '[v]', '-map', '[a]', '-c:v', 'ENCODER', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '320k',
            '-movflags', '+faststart', str(target)]
    at = args.index('ENCODER')
    for encoder in ([gpu_encoder()] if gpu and gpu_encoder() else []) + [CPU_ENCODER]:
        try:
            result = run(args[:at] + encoder + args[at + 1:], timeout=max(3600, sum(lengths) * 4), cancel=cancel)
        except Cancelled:
            Path(target).unlink(missing_ok=True)
            raise
        if result.returncode == 0:
            return
    Path(target).unlink(missing_ok=True)
    raise ValueError(f'Could not make {Path(target).name}:\n{result.stderr[-800:]}')


def make_teaser(full, teaser, frames, fps, fade, thumb=None, thumb_seconds=0.0, cancel=None, strip=None, subs=None, intro=None):
    """First `frames` frames of a rendered full clip, fading out at the end, with the thumbnail at the start."""
    if Path(teaser).exists():
        raise ValueError(f'{Path(teaser).name} already exists.')
    encode(full, teaser, fps, frames, fade, thumb, thumb_seconds, cancel=cancel, strip=strip, subs=subs, intro=intro)


def finish_full(path, frames, fps, fade=0.0, thumb=None, thumb_seconds=0.0, cancel=None, strip=None, subs=None, intro=None):
    """Apply the fade-out, thumbnail, intro sound and visualizer strip to a rendered full clip in place. Without a fade, a
    shown thumbnail or a strip the picture is untouched: the cover image is just added (no re-encode)."""
    path = Path(path)
    if not (fade > 0 or thumb or strip or subs or intro):
        return
    temporary = path.with_name(path.stem + '.finishing.mp4')
    if fade > 0 or thumb_seconds > 0 or strip or subs or intro:
        encode(path, temporary, fps, None, fade, thumb, thumb_seconds, total=frames, cancel=cancel, strip=strip, subs=subs,
               intro=intro)
    else:
        result = run([tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-y', '-i', str(path), '-i', str(thumb),
                      '-map', '0:v:0', '-map', '0:a?', '-map', '1:v', '-c', 'copy', '-c:v:1', 'mjpeg', '-q:v:1', '2',
                      '-disposition:v:1', 'attached_pic', '-movflags', '+faststart', str(temporary)], timeout=3600)
        if result.returncode:
            temporary.unlink(missing_ok=True)
            raise ValueError(f'Could not add the thumbnail to {path.name}:\n{result.stderr[-800:]}')
    temporary.replace(path)    # only replace the render once the finished copy is complete


STILL_TYPES = {'.png', '.jpg', '.jpeg', '.tif', '.tiff', '.bmp', '.webp', '.gif', '.psd', '.exr', '.dpx', '.tga', '.heic'}


def still_video(image, frames, fps, width, height, target):
    """A video of `frames` frames showing one still image, so a cuts timeline can hold it for its full length.
    The image is scaled once, one minute is encoded, and copies are joined without re-encoding: a 3-hour
    still takes seconds instead of re-scaling the image for every frame."""
    target = Path(target)
    if target.is_file():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    rate = f'{fps.numerator}/{fps.denominator}'
    work = target.with_suffix('.parts')
    work.mkdir(exist_ok=True)
    try:
        scaled = work / 'scaled.png'
        fit = (f'scale={width}:{height}:force_original_aspect_ratio=decrease,'
               f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2')
        steps = [[tool('ffmpeg'), '-v', 'error', '-y', '-i', str(image), '-vf', fit, '-frames:v', '1', str(scaled)]]
        minute = max(1, round(60 * fps))
        whole, rest = divmod(int(frames), minute)
        parts = []
        for name, count in (('minute.mp4', minute if whole else 0), ('rest.mp4', rest)):
            if count:
                steps.append([tool('ffmpeg'), '-v', 'error', '-y', '-loop', '1', '-framerate', rate, '-i', str(scaled),
                              '-frames:v', str(count), '-vf', 'format=yuv420p', '-c:v', 'libx264', '-preset', 'medium',
                              '-tune', 'stillimage', '-crf', '18', '-g', str(minute), '-r', rate, str(work / name)])
        parts = ['minute.mp4'] * whole + (['rest.mp4'] if rest else [])
        (work / 'list.txt').write_text(''.join(f"file '{p}'\n" for p in parts), encoding='utf-8')
        partial = target.with_suffix('.partial.mp4')
        steps.append([tool('ffmpeg'), '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', str(work / 'list.txt'),
                      '-c', 'copy', '-movflags', '+faststart', str(partial)])
        for args in steps:
            result = run(args, timeout=3600)
            if result.returncode:
                raise ValueError(f'Could not prepare the still {Path(image).name}:\n{result.stderr[-800:]}')
        partial.replace(target)
        return target
    finally:
        for leftover in work.glob('*'):
            leftover.unlink(missing_ok=True)
        work.rmdir()
