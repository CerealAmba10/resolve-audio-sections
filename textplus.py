"""Read the look of a DaVinci Resolve Text+ from a .setting file (a saved Text+ or title, or a Text+ node copied
from Fusion and pasted into a text file): font, fill colour, outline and shadow, for the subtitles.

Text+ only writes what differs from its defaults, so missing values are the defaults: element 1 a white fill,
element 2 a red outline (off), element 3 a black shadow (off)."""
import re
from pathlib import Path

from PIL import ImageFont

from thumbnail import font_folders

DEFAULTS = dict(Font='Open Sans', Style='Bold', Red1=1.0, Green1=1.0, Blue1=1.0, Enabled2=0.0, Red2=1.0, Green2=0.0, Blue2=0.0,
                Thickness2=0.2, Enabled3=0.0, Red3=0.0, Green3=0.0, Blue3=0.0)
_fonts = {}


def read(path):
    """{'font', 'style', 'fill', 'outline' (colour or None), 'thickness', 'shadow' (colour or None)} of the first
    Text+ in the file; colours as '#rrggbb'."""
    text = Path(path).read_text(encoding='utf-8-sig', errors='replace')
    at = text.find('= TextPlus')
    if at < 0:
        raise ValueError(f'{Path(path).name} has no Text+ in it. Save a Text+ title as a .setting file, or copy a Text+ '
                         'node in Fusion and paste it into a text file.')
    end = re.search(r'\n\s*\w+ = \w+ \{\s*\n\s*(?:CtrlWZoom|NameSet|Inputs|CustomData)', text[at + 10:])
    block = text[at:at + 10 + end.start()] if end else text[at:]
    found = dict(DEFAULTS)
    for key in DEFAULTS:
        match = re.search(r'\b' + key + r' = Input \{\s*Value = ("[^"]*"|-?[0-9.eE+-]+)', block)
        if match:
            value = match.group(1)
            found[key] = value.strip('"') if value.startswith('"') else float(value)
    colour = lambda n: '#%02x%02x%02x' % tuple(round(min(1.0, max(0.0, found[c + str(n)])) * 255) for c in ('Red', 'Green', 'Blue'))
    return dict(font=found['Font'], style=found['Style'], fill=colour(1), outline=colour(2) if found['Enabled2'] else None,
                thickness=found['Thickness2'], shadow=colour(3) if found['Enabled3'] else None)


def font_file(family, style='Regular'):
    """The installed font file for a family and style ('Bold', 'Italic'...), else the family's regular one, else None."""
    key = (family.lower(), style.lower())
    if key not in _fonts:
        same = []
        for folder in font_folders():
            for path in folder.glob('*.[ot]t[fc]') if folder.is_dir() else []:
                try:
                    name, cut = ImageFont.truetype(str(path), 20).getname()
                except OSError:
                    continue
                if name.lower() == family.lower():
                    same.append((cut.lower() != style.lower(), cut.lower() != 'regular', str(path)))
        _fonts[key] = min(same)[2] if same else None
    return _fonts[key]
