"""Subtitles: speech in a clip is recognised word by word and burned in a few words at a time, the word being
spoken highlighted. Recognition runs in a separate program (whisper.cpp built with Vulkan, so it uses an NVIDIA,
AMD or Intel graphics card); it and its model are downloaded once, each checked against a pinned SHA-256."""
import hashlib
import json
import re
import shutil
import tarfile
import tempfile
import urllib.request
from bisect import bisect
from concurrent.futures import ThreadPoolExecutor
from itertools import accumulate
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from media import Cancelled, run, tool
from thumbnail import find_font

ENGINE = dict(name='AudioSectionsSpeech.exe', size=44179968,
              url='https://github.com/CerealAmba10/resolve-audio-sections/releases/download/speech-engine-1/AudioSectionsSpeech.exe',
              sha256='888c5be89eb961efe1c612da29185cfd7592fdfb2a27ccf83c142d00d2561895')
MODEL = dict(name='ggml-large-v3.bin', size=3095033483,
             url='https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3.bin',
             sha256='64d182b440b98d5203c4f9bd541544d84c605196c4f7b845dfa11fb23594d1e2')
# Human sounds that are not words (laughing, moaning, sighing...) come from a sound-event tagger: sherpa-onnx's
# program with the CED model, each taken out of its official archive.
TAGGER = dict(name='sound-tagger.tar.bz2', size=32427158,
              url='https://github.com/k2-fsa/sherpa-onnx/releases/download/v2.0.4/'
                  'sherpa-onnx-v2.0.4-win-x64-shared-MT-Release-no-tts.tar.bz2',
              sha256='156c0bc9d11c2e487988af145b1884e52b407930e4fbe5f0ff16fb65c7a639a8',
              keep=('sherpa-onnx-offline-audio-tagging.exe', 'onnxruntime.dll', 'onnxruntime_providers_shared.dll'), inside='/bin/')
SOUNDS = dict(name='sound-model.tar.bz2', size=47658399,
              url='https://github.com/k2-fsa/sherpa-onnx/releases/download/audio-tagging-models/'
                  'sherpa-onnx-ced-mini-audio-tagging-2024-04-19.tar.bz2',
              sha256='bec8bfa0af2c20ec3a9e7c6dd6c92d0fb6e96d6b25370ebe7a48e7283a60a02c',
              keep=('model.int8.onnx', 'class_labels_indices.csv'), inside='/')
# What to write for which of the tagger's sound classes, and how sure it must be (their summed probability).
SOUND_WORDS = (('laughs', ('Laughter', 'Giggle', 'Snicker', 'Belly laugh', 'Chuckle, chortle'), 0.35),
               ('moans', ('Wail, moan',), 0.3), ('groans', ('Groan', 'Grunt'), 0.35), ('sighs', ('Sigh',), 0.35),
               ('gasps', ('Gasp',), 0.35), ('panting', ('Pant',), 0.35), ('whimpers', ('Whimper',), 0.35),
               ('crying', ('Crying, sobbing',), 0.4), ('screams', ('Screaming',), 0.4), ('coughs', ('Cough',), 0.4),
               ('humming', ('Humming',), 0.45), ('breathing', ('Breathing',), 0.5))
SLICE = 1.0             # seconds of sound judged at a time
REPEAT = 3.0            # the same sound heard again within this many seconds is not written again
BRIEF = 0.3             # the shortest time anything is shown

# Fillers and false starts are dropped unless the recogniser is shown that they belong in the text.
VERBATIM = 'Verbatim transcript with every filler and false start: Um, uh, I- I mean, th- the, wai- wait, so- sorry, ret-, bi-, okay.'
MARK_LAG = 0.1          # the engine's time for a word sits about this long after the word begins (checked against the sound)
HOLD = 1.2              # a word stays lit at most this long while nothing follows it
GROUP = 3               # words shown at a time
# The subtitle colours, outermost in: shadow, a blue outline, a black edge, then white text. 'spoken' is the word
# being said (pink) and 'sounds' the [LAUGHS] tags.
COLOURS = dict(text='#ffffff', spoken='#fe4ec8', outline='#27b3ff', shadow='#000000', sounds='#7fd8ff')


def folder(home):
    return Path(home) / 'speech'


def ready(home):
    return all((folder(home) / part['name']).is_file() for part in (ENGINE, MODEL))


def sounds_ready(home):
    return all((folder(home) / name).is_file() for part in (TAGGER, SOUNDS) for name in part['keep'])


def unpack(part, archive, target):
    """Copy only the named files out of a verified archive, never arbitrary paths."""
    with tarfile.open(archive, 'r:bz2') as bundle:
        for name in part['keep']:
            matches = [m for m in bundle.getmembers() if m.isfile() and m.name.endswith(part['inside'] + name)]
            if not matches:
                raise ValueError(f"The download {part['name']} is missing {name}.")
            with bundle.extractfile(matches[0]) as source, open(Path(target) / name, 'wb') as out:
                shutil.copyfileobj(source, out)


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
    for part, label in ((TAGGER, 'the sound tagger'), (SOUNDS, 'the sound model')):
        if not all((folder(home) / name).is_file() for name in part['keep']):
            archive = folder(home) / part['name']
            fetch(part, archive, lambda done, size, label=label: progress(
                f'Downloading {label}: {done / 1e6:,.0f} of {size / 1e6:,.0f} MB', done / size), cancel)
            unpack(part, archive, folder(home))
            archive.unlink()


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
    starts = list(accumulate((max(0.0, w['at'] - MARK_LAG) for w in words), max))       # never back in time: lines must not overlap
    return [dict(start=round(start, 2), text=w['text'],
                 end=round(min(starts[n + 1] if n + 1 < len(words) else start + 0.5, start + HOLD), 2))
            for n, (w, start) in enumerate(zip(words, starts))]


def sounds_in(words):
    """Split off the sounds the engine wrote as text, '*moans moans*' or a bare 'moans moans':
    (the spoken words, [(start, end, 'moans'), ...])."""
    names = {name: re.sub('(s|ing)$', '', name) for name, *_ in SOUND_WORDS}
    bare = lambda word: re.sub(r'[^\w\' ]', '', word['text']).lower()
    spoken, sounds, n = [], [], 0
    while n < len(words):
        run_of, close = 0, {'*': '*', '[': ']', '(': ')'}.get(words[n]['text'][0])
        if close:
            for m in range(n, min(n + 6, len(words))):
                text = words[m]['text'].rstrip('.,!?')
                if text.endswith(close) and (m > n or len(text) > 1):
                    run_of = m + 1 - n
                    break
        elif bare(words[n]) in names:
            while n + run_of < len(words) and bare(words[n + run_of]) == bare(words[n]):
                run_of += 1
            run_of = run_of if run_of > 1 else 0
        said = list(dict.fromkeys(' '.join(bare(w) for w in words[n:n + run_of]).split()))
        if said:
            known = next((name for name, stem in names.items() if any(s.startswith(stem) for s in said)), None)
            sounds.append((words[n]['start'], words[n + run_of - 1]['end'], known or ' '.join(said)))
            n += run_of
        else:
            spoken.append(words[n])
            n += 1
    return spoken, sounds


def once(sounds, words):
    """The sounds in order, one at a time, each written once: heard again within REPEAT seconds it carries on, or is
    left out when something else came between."""
    starts, kept, last = [w['start'] for w in words], [], {}
    for start, end, word in sorted(sounds):
        if word in last and start - last[word] <= REPEAT:
            if kept[-1][2] == word and bisect(starts, kept[-1][0]) == bisect(starts, start):
                last[word] = max(end, last[word])
                kept[-1] = (kept[-1][0], last[word], word)
            continue
        start = max(start, kept[-1][1]) if kept else start
        if end > start:
            kept.append((start, end, word))
            last[word] = end
    return kept


def sound_of(scores):
    """The sound word for one slice's {class: probability}, or None when nothing human is clear enough."""
    best = None
    for word, classes, least in SOUND_WORDS:
        sure = sum(scores.get(name, 0.0) for name in classes)
        if sure >= least and (best is None or sure > best[1]):
            best = (word, sure)
    return best and best[0]


def hear_sounds(sound, home, words, cancel=None):
    """Human sounds between the words: [(start, end, 'laughs'), ...]. The sound is judged a slice at a time (the
    tagger takes one file per run, a few at once); slices that hold speech are left to the words."""
    slices = Path(sound).parent / 'slices'
    slices.mkdir()
    cut = run([tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-y', '-i', str(sound), '-f', 'segment',
               '-segment_time', str(SLICE), '-c:a', 'pcm_s16le', str(slices / '%06d.wav')], timeout=3600, cancel=cancel)
    if cut.returncode:
        raise ValueError(f'Could not slice the sound:\n{cut.stderr[-300:]}')
    spoken = lambda start: any(w['start'] < start + SLICE and min(w['end'], w['start'] + 0.6) > start for w in words)
    quiet = [(n, path) for n, path in enumerate(sorted(slices.glob('*.wav'))) if not spoken(n * SLICE)]

    def judge(item):
        n, path = item
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        heard = run([str(folder(home) / TAGGER['keep'][0]), '--ced-model=' + str(folder(home) / 'model.int8.onnx'),
                     '--labels=' + str(folder(home) / 'class_labels_indices.csv'), '--top-k=8', '--num-threads=1',
                     '--print-args=false', str(path)], timeout=120)
        scores = {name: float(sure) for name, sure in re.findall(r'name="([^"]+)", index=\d+, prob=([0-9.eE+-]+)', heard.stdout)}
        return n, sound_of(scores)
    with ThreadPoolExecutor(max_workers=4) as pool:
        judged = sorted(pool.map(judge, quiet))
    found = []
    for n, word in judged:
        if word:
            found.append((n * SLICE, (n + 1) * SLICE, word))
    return found


def transcribe(clip, home, cancel=None, language='en'):
    """Recognise a clip: (its words with the time each one is said, the human sounds between them)."""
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
        words, written = sounds_in(words_from(json.loads((scratch / 'heard.json').read_text(encoding='utf-8', errors='replace'))))
        return words, written + (hear_sounds(sound, home, words, cancel) if sounds_ready(home) else [])
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def groups_of(words, breaks=()):
    """Words a few at a time: a new group after GROUP words, a pause, the end of a sentence, or one of the times in
    `breaks` (sorted)."""
    groups, group = [], []
    for word in words:
        if group and (len(group) >= GROUP or word['start'] - group[-1]['end'] > 0.6 or group[-1]['text'][-1:] in '.?!'
                      or bisect(breaks, group[-1]['start']) != bisect(breaks, word['start'])):
            groups.append(group)
            group = []
        group.append(word)
    return groups + ([group] if group else [])


def stamp(seconds):
    return f'{int(seconds // 3600)}:{int(seconds // 60 % 60):02d}:{seconds % 60:05.2f}'


def bgr(colour):
    """'#rrggbb' as the colour code of a subtitle file (blue first)."""
    return f'&H{colour[5:7]}{colour[3:5]}{colour[1:3]}&'.upper()


def box(place, width, height, lift=0):
    """Where the text may go on a `width` x `height` frame: how far its left, right and bottom edges are from the
    frame's (pixels), and the text's height. `place` is where the client put it, in fractions of the frame (x: the
    centre, y: the bottom of the text, width: the widest a line may get); without one it is bottom centre, `lift`
    pixels up."""
    size = round(height * 0.072)
    if not place:
        return round(width * 0.021), round(width * 0.021), lift + round(height * 0.035), size
    wide = min(1.0, max(0.3, place['width'])) * width
    centre = min(width - wide / 2, max(wide / 2, place['x'] * width))
    bottom = min(1.0, max(size / height, place['y']))
    return round(centre - wide / 2), round(width - centre - wide / 2), round(height * (1 - bottom)), size


def sample(height, font_path=None, colours=None, words=('SUBTITLES', 'GO', 'HERE')):
    """One subtitle line as it looks on a frame `height` pixels tall, the middle word lit: a see-through picture."""
    tint = {**COLOURS, **{k: v for k, v in (colours or {}).items() if v}}
    size = round(height * 0.072)
    font_path = font_path or find_font('title')[0]
    rise, sink = ImageFont.truetype(font_path, 100).getmetrics()
    font = ImageFont.truetype(font_path, max(4, round(size * 100 / (rise + sink))))
    text, wide, thin = ' '.join(words), max(1, round(size * 0.2)), max(1, round(size * 0.1))
    picture = Image.new('RGBA', (round(font.getlength(text)) + 2 * wide + 2, size + 2 * wide), (0, 0, 0, 0))
    draw = ImageDraw.Draw(picture)
    draw.text((wide, wide), text, font=font, fill=tint['outline'], stroke_width=wide, stroke_fill=tint['outline'])
    draw.text((wide, wide), text, font=font, fill=tint['text'], stroke_width=thin, stroke_fill='#000000')
    draw.text((wide + font.getlength(words[0] + ' '), wide), words[1], font=font, fill=tint['spoken'] or tint['text'])
    return picture


def write(words, target, width, height, lift=0, highlight='#fe4ec8', font_path=None, sounds=(), look=None, colours=None,
          place=None):
    """Save the subtitle file and return the folder holding its font. Text sits bottom centre, `lift` pixels
    up (above the visualizer strip), or where `place` puts it (see box), in the thumbnail's font: white with a
    black edge on a white outline, the spoken word in `highlight`. `sounds` are shown as [LAUGHS] in light blue
    while they last, never at the same time as words: lines that share the screen push each other's outline and text
    apart.

    `look` is a Text+ style (textplus.read): its font, fill colour, outline and shadow replace the thumbnail's
    look; a font that is not installed on this computer falls back to the thumbnail's font. `colours` (see
    COLOURS) set the text, spoken word, outline, shadow and sound-tag colours; a Text+ look's own colours win."""
    target = Path(target)
    tint = {**COLOURS, **{k: v for k, v in (colours or {}).items() if v}}
    highlight = tint['spoken'] or highlight
    solid = lambda colour: '&H00' + bgr(colour)[2:-1]
    if look:
        from textplus import font_file
        font_path = font_file(look['font'], look['style']) or font_path
    font_path = font_path or find_font('title')[0]
    family = ImageFont.truetype(font_path, 20).getname()[0]
    fonts = target.parent / 'fonts'
    fonts.mkdir(parents=True, exist_ok=True)
    shutil.copy(font_path, fonts / Path(font_path).name)
    left, right, margin, size = box(place, width, height, lift)
    style = (f'{family},{size},&H00FFFFFF,&H00FFFFFF,{{edge}},&H96000000,0,0,0,0,100,100,0,0,1,{{outline}},{{shadow}},2,'
             f'{left},{right},{margin},1')
    backed = style.replace('&H96000000', '&H50' + bgr(tint['shadow'])[2:-1])
    lines = ['[Script Info]', 'ScriptType: v4.00+', f'PlayResX: {width}', f'PlayResY: {height}', '', '[V4+ Styles]',
             'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, '
             'Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, '
             'MarginV, Encoding',
             'Style: Back,' + backed.format(edge=solid(tint['outline']), outline=round(size * 0.2, 1), shadow=round(size * 0.04, 1)),
             'Style: Front,' + style.format(edge='&H00000000', outline=round(size * 0.1, 1), shadow=0),
             '', '[Events]', 'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']
    plain, layers = '{\\c' + bgr(tint['text']) + '}', ('Back', 'Front')
    if look:
        # One layer in the Text+ colours: its fill, its outline (a thin black edge without one) and its shadow.
        edge = '&H00' + bgr(look['outline'] or '#000000')[2:-1]
        wide = round(size * min(0.3, look['thickness'] * 0.45), 1) if look['outline'] else round(size * 0.04, 1)
        styled = style.replace('&H96000000', '&H00' + bgr(look['shadow'] or '#000000')[2:-1])
        lines[7:9] = ['Style: Front,' + styled.format(edge=edge, outline=wide, shadow=round(size * 0.07, 1) if look['shadow'] else 0)]
        plain, layers = '{\\c' + bgr(look['fill']) + '}', ('Front',)
    clean = lambda text: text.upper().replace('{', '').replace('}', '').replace('\\', '')
    sounds = once(sounds, words)
    breaks, shown = [start for start, _, _ in sounds], []
    groups = groups_of(words, breaks)
    for g, group in enumerate(groups):
        limit = groups[g + 1][0]['start'] if g + 1 < len(groups) else float('inf')
        for n, word in enumerate(group):
            end = group[n + 1]['start'] if n + 1 < len(group) else min(limit, max(word['end'], word['start'] + BRIEF))
            tag = bisect(breaks, word['start'] + BRIEF)
            end = min(end, breaks[tag]) if tag < len(breaks) else end
            if end <= word['start']:
                continue
            shown.append((word['start'], end))
            lit = ' '.join(('{\\c' + bgr(highlight) + '}' if m == n else plain) + clean(w['text']) for m, w in enumerate(group))
            if 'Back' in layers:
                lines.append(f"Dialogue: 0,{stamp(word['start'])},{stamp(end)},Back,,0,0,0,,{' '.join(clean(w['text']) for w in group)}")
            lines.append(f"Dialogue: 1,{stamp(word['start'])},{stamp(end)},Front,,0,0,0,,{lit}")
    for start, end, word in sounds:
        before = bisect(shown, (start, float('inf')))
        start = max(start, shown[before - 1][1]) if before else start
        end = min(end, shown[before][0]) if before < len(shown) else end
        if end - start < BRIEF:
            continue
        if 'Back' in layers:
            lines.append(f'Dialogue: 0,{stamp(start)},{stamp(end)},Back,,0,0,0,,[{clean(word)}]')
        lines.append(f'Dialogue: 1,{stamp(start)},{stamp(end)},Front,,0,0,0,,' + '{\\c' + bgr(tint['sounds']) + '}' + f'[{clean(word)}]')
    target.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return fonts
