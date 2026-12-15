"""Audio visualizer: shapes that follow the sound along one edge of the video, on black or see-through, in a
chosen list of colours. Made as a small video (with transparency) that is laid over that edge of a clip."""
import array
import math
import subprocess
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageOps

from media import Cancelled, tool

ROWS = 64
CYCLE = 9.0                     # seconds for one colour cycle (Cycling) or one pass of the gradient (Rotating)
STYLES = (('slim', 'Slim waveform'), ('ribbon', 'Waveform ribbon'), ('bars', 'Neon bars'), ('mirrored', 'Mirrored bars'), ('thin', 'Thin bars'), ('led', 'LED equalizer'),
          ('wave', 'Wave line'), ('filled', 'Filled spectrum'))
EDGES = (('bottom', 'Bottom'), ('top', 'Top'), ('left', 'Left'), ('right', 'Right'))
MODES = (('base', 'Base to peak'), ('rotate', 'Rotating gradient'), ('cycle', 'Cycling colour'))
BACKGROUNDS = (('black', 'Black'), ('clear', 'Transparent'))
# bars per 1280 pixels of edge, and how wide each bar is in its slot
DENSITY = dict(bars=(36, 0.42), mirrored=(64, 0.55), thin=(128, 0.6), led=(32, 0.7), filled=(48, 0), wave=(160, 0),
               ribbon=(240, 0), slim=(160, 0))
HISTORY = ('ribbon',)             # styles that show the loudness of the last few seconds along the edge
RIBBON_SECONDS = 4.0            # how much loudness history the ribbon shows along the edge
PINCH = 5.0                     # how sharply the slim waveform's needles taper
SHARP = 2                       # shapes are drawn this many times larger and scaled down, for clean smooth edges
DEFAULT_LOOK = dict(style='slim', edge='bottom', size=16, background='black', colours=['#ff4fd8', '#9b5cff', '#7fd8ff'],
                    mode='base', glow=True, outline=True)
PALETTE = tuple(ImageColor.getrgb(c) for c in DEFAULT_LOOK['colours'])


def look_of(look):
    """A complete look: the defaults overlaid with what was chosen."""
    return {**DEFAULT_LOOK, **{k: v for k, v in (look or {}).items() if k in DEFAULT_LOOK}}


def area(width, height, look=None):
    """Where the visualizer sits on a `width` x `height` frame: (x, y, w, h), sizes even."""
    look = look_of(look)
    across = look['edge'] in ('bottom', 'top')
    thick = max(2, round((height if across else width) * float(look['size']) / 200) * 2)
    if across:
        return 0, height - thick if look['edge'] == 'bottom' else 0, width, thick
    return width - thick if look['edge'] == 'right' else 0, 0, thick, height


def colour(phase, colours=PALETTE):
    """The colour `phase` of the way round a closed loop through `colours` (0..1, and around again)."""
    stops = list(colours) + [colours[0]]
    x = (phase % 1.0) * (len(stops) - 1)
    i = min(int(x), len(stops) - 2)
    return tuple(round(a + (b - a) * (x - i)) for a, b in zip(stops[i], stops[i + 1]))


def ramp(fraction, colours):
    """The colour `fraction` (0..1) of the way from the first colour to the last, through the others."""
    if len(colours) == 1:
        return colours[0]
    x = min(1.0, max(0.0, fraction)) * (len(colours) - 1)
    i = min(int(x), len(colours) - 2)
    return tuple(round(a + (b - a) * (x - i)) for a, b in zip(colours[i], colours[i + 1]))


def curve(values, steps):
    """`values` with `steps` points between each pair on a smooth (Catmull-Rom) curve through them, kept within 0..1."""
    out = []
    for n in range(len(values) - 1):
        p0, p1, p2, p3 = (values[max(0, n - 1)], values[n], values[n + 1], values[min(len(values) - 1, n + 2)])
        for s in range(steps):
            t = s / steps
            out.append(min(1.0, max(0.0, 0.5 * (2 * p1 + (p2 - p0) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t
                                                + (3 * p1 - p0 - 3 * p2 + p3) * t ** 3))))
    return out + values[-1:]


def shapes(style, values, length, thick, drive=1.0):
    """The shapes as a mask (white on black), `length` along the edge and `thick` deep, the edge at the bottom.
    `drive` (0..1) is how loud the sound is: the slim waveform's needles are that tall."""
    mask = Image.new('L', (length, thick), 0)
    draw = ImageDraw.Draw(mask)
    foot = max(1, thick // 16)
    count = len(values)
    slot = length / count
    width = max(1, int(slot * DENSITY[style][1]))
    if style in ('bars', 'mirrored', 'thin', 'led'):
        rows = 10
        gap = max(1, thick // 50)
        cell = (thick - 2 * foot - gap * rows) / rows
        for i, value in enumerate(values):
            left = int(i * slot + (slot - width) / 2)
            if style == 'bars':
                rest = min(width, thick * 0.18)          # a resting pill stays low, however wide the bars are
                tall = rest + value * (thick - 3 * foot - rest)
                draw.rounded_rectangle((left, thick - foot - tall, left + width, thick - foot), radius=int(min(width, tall)) // 2,
                                       fill=255)
            elif style == 'mirrored':
                half = width / 2 + value * (thick / 2 - 2 * foot)
                draw.rounded_rectangle((left, thick / 2 - half, left + width, thick / 2 + half), radius=width // 2, fill=255)
            elif style == 'thin':
                draw.rectangle((left, thick - foot - 1 - value * (thick - 3 * foot), left + width, thick - foot), fill=255)
            else:
                lit = round(value * rows)
                for row in range(rows):
                    top = thick - foot - (row + 1) * (cell + gap)
                    draw.rectangle((left, top, left + width, top + cell), fill=255 if row < lit else 34)
    elif style == 'ribbon':
        # The loudness of the last few seconds, newest at the start of the edge: a smooth, sharp-edged shape
        # growing from the edge, like an audio waveform seen side on.
        smooth = [sum(values[max(0, n - 2):n + 3]) / len(values[max(0, n - 2):n + 3]) for n in range(count)]
        top = [(n * length / (count - 1), thick - foot - v * (thick - 2 * foot)) for n, v in enumerate(smooth)]
        draw.polygon([(0, thick)] + top + [(length, thick)], fill=255)
    elif style == 'slim':
        # A hairline along the edge and fine needles where the sound stands out. The outline is one continuous
        # curve of the levels pinched to points, so as levels ease the needles grow, lean and fade without popping.
        reach = thick - foot
        base = max(1.0, thick * 0.012)
        bell = (1, 4, 6, 4, 1)
        even = [sum(w * values[min(count - 1, max(0, n + k - 2))] for k, w in enumerate(bell)) / 16 for n in range(count)]
        # Only what stands out from its neighbourhood becomes a needle; a broad hum would otherwise fill the edge.
        ground = [sum(even[max(0, n - 9):n + 10]) / len(even[max(0, n - 9):n + 10]) for n in range(count)]
        raised = [math.tanh(max(0.0, (v - g - 0.01) * 9)) ** 1.3 for v, g in zip(even, ground)]
        # the tallest level nearby (fading with distance): a needle keeps its full height only where it is the tallest
        fine = 6
        level = curve(raised, fine)
        high = [max(level[max(0, (n - 1) * fine):(n + 1) * fine + 1]) for n in range(count)]
        near = [(k, min(1.0, 2 - abs(k) / 4)) for k in range(-7, 8)]
        crest = curve([max(high[n + k] * w for k, w in near if 0 <= n + k < count) for n in range(count)], fine)
        # away from a crest the height falls like exp(-distance): a narrow root tapering to a fine point
        pinched = [v * math.exp(-PINCH * math.sqrt(max(0.0, 1 - v / c))) if c > 0 else 0.0 for v, c in zip(level, crest)]
        step = length / (len(pinched) - 1)
        scale = 0.75 * drive * (reach - base) / max(0.3, max(pinched))   # the tallest needle is as tall as the sound is loud
        top = [(i * step, thick - base - h * scale) for i, h in enumerate(pinched)]
        draw.polygon([(0, thick)] + top + [(length, thick)], fill=255)
    elif style == 'filled':
        fine = max(2, length // 4)
        heights = [values[min(count - 1, int(n / fine * count))] for n in range(fine + 1)]
        heights = [sum(heights[max(0, n - 3):n + 4]) / len(heights[max(0, n - 3):n + 4]) for n in range(len(heights))]
        top = [(n * length / fine, thick - foot - h * (thick - 3 * foot)) for n, h in enumerate(heights)]
        draw.polygon([(0, thick)] + top + [(length, thick)], fill=200)
        draw.line(top, fill=255, width=max(2, thick // 30))
    else:
        points = [(n * length / (count - 1), thick / 2 - value * (thick / 2 - 2 * foot)) for n, value in enumerate(values)]
        draw.line(points, fill=255, width=max(2, thick // 22), joint='curve')
    return mask


def paint(style, mode, colours, seconds, length, thick):
    """The colours of the shapes: Base to peak runs from the first colour at the edge to the last at the tips
    (from the centre line out for centred styles); Rotating slides a gradient along the edge; Cycling is one
    colour changing over time."""
    if mode == 'cycle':
        return Image.new('RGB', (length, thick), colour(seconds / CYCLE, colours))
    if mode == 'rotate':
        line = Image.new('RGB', (length, 1))
        line.putdata([colour(n / length * 0.5 + seconds / CYCLE, colours) for n in range(length)])
        return line.resize((length, thick), Image.NEAREST)
    centred = style in ('mirrored', 'wave')
    column = Image.new('RGB', (1, thick))
    column.putdata([ramp(abs(row - thick / 2) / (thick / 2) if centred else (thick - row) / thick, colours) for row in range(thick)])
    return column.resize((length, thick), Image.NEAREST)


def frame_of(values, seconds, length, thick, look, drive=1.0):
    """One frame along the edge (edge at the bottom), RGBA: the shapes in their colours with a glow."""
    mask = shapes(look['style'], values, length * SHARP, thick * SHARP, drive).resize((length, thick), Image.LANCZOS)
    colours = [ImageColor.getrgb(c)[:3] for c in look['colours']] or list(PALETTE)
    rgb = paint(look['style'], look['mode'], colours, seconds, length, thick)
    alpha = mask
    if look['glow']:
        soft = mask.filter(ImageFilter.GaussianBlur(max(2, thick // 14))).point(lambda v: min(255, v * 2))
        alpha = ImageChops.lighter(mask, soft)
        if look['style'] == 'bars':           # neon: a bright core inside the coloured glow
            rgb = Image.composite(Image.blend(rgb, Image.new('RGB', rgb.size, (255, 255, 255)), 0.6), rgb, mask)
    frame = rgb.convert('RGBA')
    frame.putalpha(alpha)
    if look['background'] == 'black':
        frame = Image.alpha_composite(Image.new('RGBA', frame.size, (0, 0, 0, 255)), frame)
    return frame


def placed(frame, edge):
    """Turn a frame drawn with its edge at the bottom so its edge is on `edge` of the video."""
    if edge == 'top':
        return ImageOps.flip(frame)
    if edge == 'right':
        return frame.rotate(90, expand=True)
    if edge == 'left':
        return frame.rotate(-90, expand=True)
    return frame


def sample(width, height, look=None, seconds=2.0, backdrop=(70, 70, 78)):
    """A still of the look on a plain frame, for the style window's preview."""
    look = look_of(look)
    x, y, w, h = area(width, height, look)
    length, thick = (w, h) if look['edge'] in ('bottom', 'top') else (h, w)
    count = max(8, round(DENSITY[look['style']][0] * length / 1280))
    values = [0.25 + 0.6 * abs(math.sin(n * 0.37 + 0.8)) * (1 - n / count * 0.6) for n in range(count)]
    if look['style'] == 'wave':
        values = [0.8 * math.sin(n * 0.9) * math.sin(n / count * math.pi) for n in range(count)]
    if look['style'] in HISTORY:
        values = [min(1, max(0, 0.35 + 0.3 * math.sin(n * 0.21) + 0.25 * math.sin(n * 0.67 + 1) * math.sin(n * 0.05)))
                  for n in range(count)]
    picture = Image.new('RGBA', (width, height), backdrop + (255,))
    picture.alpha_composite(placed(frame_of(values, seconds, length, thick, look), look['edge']), (x, y))
    return picture.convert('RGB')


def render_strip(source, target, width, height, fps, cancel=None, look=None):
    """The visualizer video for the sound of `source` on a `width` x `height` clip, as long as its sound, with
    transparency (FFV1 in Matroska). Returns (file, x, y): where to lay it over the clip.

    FFmpeg measures the loudness of the frequency bands for every video frame (as a tiny bar picture read column
    by column) or, for the wave line and ribbon, passes the sound itself; frames are drawn at full size."""
    look = look_of(look)
    fps = Fraction(fps)
    rate = f'{fps.numerator}/{fps.denominator}'
    x, y, w, h = area(width, height, look)
    length, thick = (w, h) if look['edge'] in ('bottom', 'top') else (h, w)
    small = (length, thick)
    count = max(8, round(DENSITY[look['style']][0] * length / 1280))
    if look['style'] in HISTORY:
        count = max(8, round(RIBBON_SECONDS * float(fps)))          # one point per frame of history
    target = Path(target).with_suffix('.mkv')
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0)
    wave = look['style'] == 'wave' or look['style'] in HISTORY
    hearing = 8000
    listen = subprocess.Popen(
        [tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-i', str(source)] +
        (['-vn', '-ac', '1', '-ar', str(hearing), '-f', 's16le', '-'] if wave else
         ['-filter_complex', f'[0:a:0]aformat=channel_layouts=mono,showfreqs=s={count}x{ROWS}:mode=bar:fscale=log:ascale=log:'
          f'win_size=2048:colors=white:rate={rate},format=gray[bars]', '-map', '[bars]', '-f', 'rawvideo', '-']),
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=flags)
    draw = subprocess.Popen(
        [tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgba',
         '-s', '{}x{}'.format(*(small if look['edge'] in ('bottom', 'top') else small[::-1])), '-r', rate, '-i', '-',
         '-vf', 'format=bgra', '-c:v', 'ffv1', '-level', '3', str(target)],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    held, frame, heard = [0.0] * count, 0, array.array('h')
    eased, swell, drive = [[0.0] * count for _ in range(3)], [0.0, 0.0], 1.0
    # the slim waveform's easing trails the sound, so its picture runs this many frames ahead to stay in time
    lead, picture = round(0.05 * fps) if look['style'] == 'slim' else 0, b''
    per_frame = hearing / fps
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            if wave:
                want = int((frame + 1) * per_frame) - int(frame * per_frame)
                raw = listen.stdout.read(want * 2)
                if len(raw) < 2:
                    break
                heard.frombytes(raw[:len(raw) // 2 * 2])
                if look['style'] in HISTORY:
                    # this frame's loudness joins the history: about -50 dB (silence) to -5 dB (loud) as 0..1
                    now = heard[-max(1, len(raw) // 2):]
                    rms = math.sqrt(sum(v * v for v in now) / len(now)) / 32768
                    level = max(0.0, min(1.0, (20 * math.log10(rms + 1e-6) + 50) / 45))
                    held = [level] + held[:-1]
                    values = held
                    del heard[:]
                else:
                    del heard[:max(0, len(heard) - int(per_frame * 3))]          # the last three frames of sound
                    step = max(1, len(heard) // count)
                    values = [max(-1.0, min(1.0, heard[min(len(heard) - 1, n * step)] / 32768 * 3)) for n in range(count)]
            else:
                raw = listen.stdout.read(count * ROWS)
                if len(raw) < count * ROWS:
                    break
                # a column's mean brightness is how far its bar reaches; bars jump up at once and sink back slowly
                heights = Image.frombytes('L', (count, ROWS), raw).resize((count, 1), Image.BOX).tobytes()
                if look['style'] == 'slim':
                    # Where the needles stand comes from the bands, eased three times over so they do not flutter or
                    # wobble sideways; how tall they are comes from the loudness, which follows the sound closely.
                    # (All time-based, so it feels the same at any fps.)
                    pace = 30 / float(fps)
                    values = [v / 255 for v in heights]
                    # the loudest bands: about 0.505 at -50 dB (quiet) and 0.86 at -5 dB (loud)
                    drive = min(1.0, max(0.0, (sum(sorted(values)[-8:]) / 8 - 0.505) / 0.355))
                    for n, was in enumerate(swell):
                        drive = swell[n] = was + (drive - was) * (1 - (0.2 if drive > was else 0.65) ** pace)
                    rise, settle = 1 - 0.50 ** pace, 1 - 0.92 ** pace
                    for n, was in enumerate(eased):
                        values = eased[n] = [w + (v - w) * (rise if v > w else settle) for v, w in zip(values, was)]
                else:
                    values = held = [max(v / 255, was * 0.82) for v, was in zip(heights, held)]
            picture = placed(frame_of(values, float(frame / fps), *small, look, drive), look['edge']).tobytes()
            if frame >= lead:
                draw.stdin.write(picture)
            frame += 1
        draw.stdin.write(picture * min(lead, frame))
        draw.stdin.close()
        problem = draw.stderr.read().decode('utf-8', 'replace')
        if draw.wait() or not frame:
            raise ValueError(f'Could not make the visualizer for {Path(source).name}:\n{problem[-500:] or "it has no sound."}')
    except BaseException:
        for process in (listen, draw):
            process.kill()
        target.unlink(missing_ok=True)
        raise
    finally:
        listen.wait()
        for pipe in (listen.stdout, draw.stderr):
            pipe.close()
    return target, x, y


def style_window(master, look, on_change=lambda look: None):
    """The Visualizer style window: style, edge, size, background, colours and colour mode, with a preview.
    Changes `look` in place."""
    import tkinter as tk
    from tkinter import colorchooser, ttk
    import theme
    from PIL import ImageTk
    look.update(look_of(look))
    win = tk.Toplevel(master)
    win.withdraw()
    win.title('Visualizer style')
    win.resizable(False, False)
    body = ttk.Frame(win, padding=14)
    body.pack(fill='both', expand=True)
    preview = tk.Label(body, bd=0)
    preview.grid(row=0, column=0, columnspan=2, pady=(0, 10))
    holder = {}

    def show(*_):
        holder['image'] = ImageTk.PhotoImage(sample(480, 270, look))
        preview.configure(image=holder['image'])
        on_change(look)

    def choice(row, label, key, options):
        ttk.Label(body, text=label).grid(row=row, column=0, sticky='w', pady=2)
        box = ttk.Combobox(body, state='readonly', width=22, values=[text for _, text in options])
        box.current([k for k, _ in options].index(look[key]))
        box.grid(row=row, column=1, sticky='w', pady=2)
        box.bind('<<ComboboxSelected>>', lambda e: (look.update({key: options[box.current()][0]}), show()))

    choice(1, 'Style', 'style', STYLES)
    choice(2, 'Edge', 'edge', EDGES)
    choice(3, 'Background', 'background', BACKGROUNDS)
    choice(4, 'Colours', 'mode', MODES)
    ttk.Label(body, text='Size (% of the screen)').grid(row=5, column=0, sticky='w', pady=2)
    size = tk.IntVar(value=int(look['size']))
    ttk.Spinbox(body, from_=4, to=60, increment=1, width=6, textvariable=size,
                command=lambda: (look.update(size=size.get()), show())).grid(row=5, column=1, sticky='w', pady=2)
    ttk.Label(body, text='Colour list (click one to remove)').grid(row=6, column=0, sticky='w', pady=2)
    strip = ttk.Frame(body)
    strip.grid(row=6, column=1, sticky='w', pady=2)

    def swatches():
        for widget in strip.winfo_children():
            widget.destroy()
        for n, c in enumerate(look['colours']):
            tk.Button(strip, width=2, relief='solid', bd=1, background=c, activebackground=c,
                      command=lambda n=n: remove(n)).pack(side='left', padx=(0, 3))
        ttk.Button(strip, text='+', width=3, command=add).pack(side='left')
        ttk.Button(strip, text='Default', command=reset).pack(side='left', padx=(4, 0))

    def add():
        chosen = colorchooser.askcolor(look['colours'][-1] if look['colours'] else '#ff4fd8', parent=win, title='Add a colour')[1]
        if chosen:
            look['colours'] = look['colours'] + [chosen]
            swatches(); show()

    def remove(n):
        if len(look['colours']) > 1:
            look['colours'] = look['colours'][:n] + look['colours'][n + 1:]
            swatches(); show()

    def reset():
        look['colours'] = list(DEFAULT_LOOK['colours'])
        swatches(); show()

    glow = tk.BooleanVar(value=look['glow'])
    ttk.Checkbutton(body, text='Glow', variable=glow, command=lambda: (look.update(glow=glow.get()), show())).grid(
        row=7, column=0, sticky='w', pady=2)
    outline = tk.BooleanVar(value=look['outline'])
    ttk.Checkbutton(body, text='Show its area on thumbnails (red outline)', variable=outline,
                    command=lambda: (look.update(outline=outline.get()), show())).grid(row=7, column=1, sticky='w', pady=2)
    ttk.Button(body, text='Done', command=win.destroy).grid(row=8, column=1, sticky='e', pady=(10, 0))
    size.trace_add('write', lambda *a: _size())

    def _size():
        try:
            look['size'] = max(4, min(40, int(size.get())))
        except (tk.TclError, ValueError):
            return
        show()
    swatches()
    show()
    theme.window(win)
    win.update_idletasks()
    win.deiconify()
    win.lift()
    return win
