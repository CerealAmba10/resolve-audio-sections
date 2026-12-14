"""Subtitles: speech in a clip is recognised word by word and burned in a few words at a time, the word being
spoken highlighted. Recognition runs in a separate program (whisper.cpp built with Vulkan, so it uses an NVIDIA,
AMD or Intel graphics card); it and its model are downloaded once, each checked against a pinned SHA-256."""
import hashlib
import json
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path

from PIL import ImageFont

from media import Cancelled, run, tool
from thumbnail import find_font

ENGINE = dict(name='AudioSectionsSpeech.exe', size=44179968,
              url='https://github.com/CerealAmba10/resolve-audio-sections/releases/download/speech-engine-1/AudioSectionsSpeech.exe',
              sha256='888c5be89eb961efe1c612da29185cfd7592fdfb2a27ccf83c142d00d2561895')
MODEL = dict(name='ggml-large-v3.bin', size=3095033483,
             url='https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3.bin',
             sha256='64d182b440b98d5203c4f9bd541544d84c605196c4f7b845dfa11fb23594d1e2')
# Fillers and false starts are dropped unless the recogniser is shown that they belong in the text.
VERBATIM = 'Verbatim transcript with every filler and false start: Um, uh, I- I mean, th- the, wai- wait, so- sorry, ret-, bi-, okay.'
MARK_LAG = 0.1          # the engine's time for a word sits about this long after the word begins (checked against the sound)
HOLD = 1.2              # a word stays lit at most this long while nothing follows it
GROUP = 3               # words shown at a time


def folder(home):
    return Path(home) / 'speech'


def ready(home):
    return all((folder(home) / part['name']).is_file() for part in (ENGINE, MODEL))


def fetch(part, target, progress=lambda done, size: None, cancel=None, opener=None):
    """Download one part, resuming a partial file, and keep it only if its SHA-256 matches."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + '.part')
    have = partial.stat().st_size if partial.is_file() else 0
    if have > part['size']:
        partial.unlink()
        have = 0
    if have < part['size']:
        request = urllib.request.Request(part['url'], headers={'User-Agent': 'AudioSections', 'Range': f'bytes={have}-'})
        with (opener or (lambda r: urllib.request.urlopen(r, timeout=60)))(request) as source:
            if have and getattr(source, 'status', 206) != 206:       # the server sent the whole file again
                have = 0
            with open(partial, 'ab' if have else 'wb') as out:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    block = source.read(1024 * 1024)
                    if not block:
                        break
                    out.write(block)
                    have += len(block)
                    progress(have, part['size'])
    digest = hashlib.sha256()
    with open(partial, 'rb') as done:
        for block in iter(lambda: done.read(4 * 1024 * 1024), b''):
            digest.update(block)
    if digest.hexdigest() != part['sha256']:
        partial.unlink()
        raise ValueError(f"The download of {part['name']} did not pass verification. Try again.")
    partial.replace(target)


def ensure(home, progress=lambda message, fraction: None, cancel=None):
    """Download the speech program and its model on first use."""
    for part, label in ((ENGINE, 'the speech program'), (MODEL, 'the speech model (3.1 GB, once)')):
        target = folder(home) / part['name']
        if not target.is_file():
            fetch(part, target, lambda done, size, label=label: progress(
                f'Downloading {label}: {done / 1e6:,.0f} of {size / 1e6:,.0f} MB', done / size), cancel)


def words_from(result):
    """The engine's JSON as [{'start', 'end', 'text'}]: tokens joined into words, times moved to where words begin."""
    tokens = [t for segment in result.get('transcription', []) for t in segment.get('tokens', [])
              if not t['text'].startswith('[_') and t.get('t_dtw', -1) >= 0]
    words = []
    for token in tokens:
        if token['text'].startswith(' ') or not words:
            words.append(dict(text=token['text'].strip(), at=token['t_dtw'] / 100))
        else:
            words[-1]['text'] += token['text']          # a later piece of the same word, or punctuation
    words = [w for w in words if w['text']]
    starts = [max(0.0, w['at'] - MARK_LAG) for w in words]
    return [dict(start=round(start, 2), text=w['text'],
                 end=round(min(starts[n + 1] if n + 1 < len(words) else start + 0.5, start + HOLD), 2))
            for n, (w, start) in enumerate(zip(words, starts))]


def transcribe(clip, home, cancel=None, language='en'):
    """Recognise the speech of a clip: its words with the time each one is said."""
    scratch = Path(tempfile.mkdtemp(prefix='audio-sections-speech-'))
    try:
        sound = scratch / 'sound.wav'
        made = run([tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-y', '-i', str(clip), '-vn', '-ac', '1',
                    '-ar', '16000', '-c:a', 'pcm_s16le', str(sound)], timeout=3600, cancel=cancel)
        if made.returncode or not sound.is_file():
            raise ValueError(f'Could not read the sound of {Path(clip).name}:\n{made.stderr[-400:]}')
        # --dtw with flash attention off gives real per-word times; the default spreads them evenly, out of sync
        heard = run([str(folder(home) / ENGINE['name']), '-m', str(folder(home) / MODEL['name']), '-f', str(sound),
                     '-l', language, '--prompt', VERBATIM, '-ojf', '-of', str(scratch / 'heard'), '--dtw', 'large.v3',
                     '-nfa', '-bs', '5', '-np'], timeout=24 * 3600, cancel=cancel)
        if heard.returncode or not (scratch / 'heard.json').is_file():
            raise ValueError(f'Speech recognition failed for {Path(clip).name}:\n{heard.stderr[-600:]}')
        return words_from(json.loads((scratch / 'heard.json').read_text(encoding='utf-8', errors='replace')))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def groups_of(words):
    """Words a few at a time: a new group after GROUP words, a pause, or the end of a sentence."""
    groups, group = [], []
    for word in words:
        if group and (len(group) >= GROUP or word['start'] - group[-1]['end'] > 0.6 or group[-1]['text'][-1:] in '.?!'):
            groups.append(group)
            group = []
        group.append(word)
    return groups + ([group] if group else [])


def stamp(seconds):
    return f'{int(seconds // 3600)}:{int(seconds // 60 % 60):02d}:{seconds % 60:05.2f}'


def bgr(colour):
    """'#rrggbb' as the colour code of a subtitle file (blue first)."""
    return f'&H{colour[5:7]}{colour[3:5]}{colour[1:3]}&'.upper()


def write(words, target, width, height, lift=0, highlight='#fe4ec8', font_path=None):
    """Save the subtitle file and return the folder holding its font. Text sits bottom centre, `lift` pixels
    up (above the visualizer strip), in the thumbnail's font: white with a black edge on a white outline,
    the spoken word in `highlight`."""
    target = Path(target)
    font_path = font_path or find_font('title')[0]
    family = ImageFont.truetype(font_path, 20).getname()[0]
    fonts = target.parent / 'fonts'
    fonts.mkdir(parents=True, exist_ok=True)
    shutil.copy(font_path, fonts / Path(font_path).name)
    size, margin = round(height * 0.072), lift + round(height * 0.035)
    style = (f'{family},{size},&H00FFFFFF,&H00FFFFFF,{{edge}},&H96000000,0,0,0,0,100,100,0,0,1,{{outline}},{{shadow}},2,40,40,'
             f'{margin},1')
    lines = ['[Script Info]', 'ScriptType: v4.00+', f'PlayResX: {width}', f'PlayResY: {height}', '', '[V4+ Styles]',
             'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, '
             'Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, '
             'MarginV, Encoding',
             'Style: Back,' + style.format(edge='&H00FFFFFF', outline=round(size * 0.14, 1), shadow=round(size * 0.06, 1)),
             'Style: Front,' + style.format(edge='&H00000000', outline=round(size * 0.05, 1), shadow=0),
             '', '[Events]', 'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']
    clean = lambda text: text.upper().replace('{', '').replace('}', '').replace('\\', '')
    groups = groups_of(words)
    for g, group in enumerate(groups):
        limit = groups[g + 1][0]['start'] if g + 1 < len(groups) else float('inf')
        for n, word in enumerate(group):
            end = group[n + 1]['start'] if n + 1 < len(group) else min(limit, max(word['end'], word['start'] + 0.3))
            if end <= word['start']:
                continue
            lit = ' '.join(('{\\c' + bgr(highlight) + '}' if m == n else '{\\c&HFFFFFF&}') + clean(w['text'])
                           for m, w in enumerate(group))
            lines.append(f"Dialogue: 0,{stamp(word['start'])},{stamp(end)},Back,,0,0,0,,{' '.join(clean(w['text']) for w in group)}")
            lines.append(f"Dialogue: 1,{stamp(word['start'])},{stamp(end)},Front,,0,0,0,,{lit}")
    target.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return fonts
