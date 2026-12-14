"""Audio visualizer strip: glowing rounded bars on black that follow the sound, their colour cycling
pink -> purple -> light blue. Made as a small video that is laid over the bottom of a clip."""
import subprocess
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from media import Cancelled, tool

BARS, ROWS = 36, 64
PALETTE = ((255, 79, 216), (155, 92, 255), (127, 216, 255))          # pink, purple, light blue
CYCLE = 9.0                                                          # seconds for one full colour cycle


def colour(phase):
    """The cycle's colour at `phase` (0..1 and around again): pink, purple, light blue, purple, back to pink."""
    stops = PALETTE + (PALETTE[1], PALETTE[0])
    x = (phase % 1.0) * (len(stops) - 1)
    i = min(int(x), len(stops) - 2)
    return tuple(round(a + (b - a) * (x - i)) for a, b in zip(stops[i], stops[i + 1]))


def strip_frame(levels, seconds, width, height):
    """One frame: a bar per level (0..1) with a near-white core and a soft glow in the cycle's colour."""
    glow = Image.new('RGB', (width, height), (0, 0, 0))
    core = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    paint_glow, paint_core = ImageDraw.Draw(glow), ImageDraw.Draw(core)
    slot = width / len(levels)
    thick, foot = max(2, int(slot * 0.42)), max(2, height // 14)
    for i, level in enumerate(levels):
        tall = thick + level * (height - 3 * foot - thick)
        left = int(i * slot + (slot - thick) / 2)
        box = (left, height - foot - tall, left + thick, height - foot)
        tint = colour(seconds / CYCLE + i / len(levels) * 0.35)
        paint_glow.rounded_rectangle((box[0] - 2, box[1] - 2, box[2] + 2, box[3] + 2), radius=thick, fill=tint)
        paint_core.rounded_rectangle(box, radius=thick // 2, fill=tuple(round(c + (255 - c) * 0.72) for c in tint) + (255,))
    soft = max(2, height // 16)
    frame = Image.blend(glow.filter(ImageFilter.GaussianBlur(soft)), glow.filter(ImageFilter.GaussianBlur(max(1, soft // 3))), 0.45)
    frame.paste(core, (0, 0), core)
    return frame


def render_strip(source, target, width, height, fps, cancel=None):
    """A `width` x `height` visualizer video for the sound of `source`, as long as its sound.

    FFmpeg measures the loudness of BARS frequency bands for every video frame (as a tiny bar picture, read
    column by column); the bars are drawn at half size, where the glow is cheap, and scaled up while encoding."""
    fps = Fraction(fps)
    rate = f'{fps.numerator}/{fps.denominator}'
    small = (max(2, width // 4 * 2), max(2, height // 4 * 2))
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0)
    listen = subprocess.Popen(
        [tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-i', str(source), '-filter_complex',
         f'[0:a:0]aformat=channel_layouts=mono,showfreqs=s={BARS}x{ROWS}:mode=bar:fscale=log:ascale=log:win_size=2048:'
         f'colors=white:rate={rate},format=gray[bars]', '-map', '[bars]', '-f', 'rawvideo', '-'],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=flags)
    draw = subprocess.Popen(
        [tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24',
         '-s', f'{small[0]}x{small[1]}', '-r', rate, '-i', '-', '-vf', f'scale={width}:{height}:flags=bicubic',
         '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '14', '-pix_fmt', 'yuv420p', str(target)],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    held, frame = [0.0] * BARS, 0
    try:
        while True:
            raw = listen.stdout.read(BARS * ROWS)
            if len(raw) < BARS * ROWS:
                break
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            # a column's mean brightness is how far its bar reaches; bars jump up at once and sink back slowly
            heights = Image.frombytes('L', (BARS, ROWS), raw).resize((BARS, 1), Image.BOX).tobytes()
            held = [max(h / 255, was * 0.82) for h, was in zip(heights, held)]
            draw.stdin.write(strip_frame(held, float(frame / fps), *small).tobytes())
            frame += 1
        draw.stdin.close()
        problem = draw.stderr.read().decode('utf-8', 'replace')
        if draw.wait() or not frame:
            raise ValueError(f'Could not make the visualizer for {Path(source).name}:\n{problem[-500:] or "it has no sound."}')
    except BaseException:
        for process in (listen, draw):
            process.kill()
        Path(target).unlink(missing_ok=True)
        raise
    finally:
        listen.wait()
        for pipe in (listen.stdout, draw.stderr):
            pipe.close()
    return target
