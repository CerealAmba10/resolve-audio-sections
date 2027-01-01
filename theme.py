"""Light (Windows) or dark look for every Audio Sections window."""
import ctypes
import tkinter as tk
from tkinter import ttk

DARK = dict(bg='#1f2126', panel='#2b2e36', hover='#3a3e48', field='#15171b', text='#e3e5ea', dim='#8b909b',
            accent='#4fb3ff', border='#3c4049')
OWN_CANVAS = ('#1c1d21', '#111')      # canvases that paint their own dark background in both modes
dark = False


def apply(root, on):
    """Switch the whole app: ttk styles, defaults for plain Tk widgets made later, and every open window."""
    global dark
    dark = bool(on)
    style = ttk.Style(root)
    root.option_clear()
    if not dark:
        style.theme_use('vista' if 'vista' in style.theme_names() else 'clam')
    else:
        c = DARK
        style.theme_use('clam')
        style.configure('.', background=c['bg'], foreground=c['text'], fieldbackground=c['field'], bordercolor=c['border'],
                        darkcolor=c['bg'], lightcolor=c['bg'], troughcolor=c['field'], insertcolor=c['text'],
                        selectbackground=c['accent'], selectforeground='#000000', arrowcolor=c['text'], focuscolor=c['accent'])
        style.map('.', foreground=[('disabled', c['dim'])], background=[('disabled', c['bg'])])
        style.configure('TButton', background=c['panel'], padding=(6, 1))
        style.map('TButton', background=[('disabled', c['bg']), ('active', c['hover'])])
        style.configure('TLabelframe', background=c['bg'], bordercolor=c['border'])
        style.configure('TLabelframe.Label', background=c['bg'], foreground=c['dim'])
        for name in ('TEntry', 'TSpinbox', 'TCombobox'):
            style.configure(name, fieldbackground=c['field'], foreground=c['text'], background=c['panel'])
            style.map(name, fieldbackground=[('disabled', c['bg']), ('readonly', c['field'])],
                      foreground=[('disabled', c['dim'])], selectbackground=[('readonly', c['field'])],
                      selectforeground=[('readonly', c['text'])])
        for name in ('TCheckbutton', 'TRadiobutton'):
            style.configure(name, indicatorbackground=c['field'], indicatorforeground=c['accent'])
            style.map(name, background=[('active', c['bg'])], indicatorbackground=[('selected', c['field'])])
        style.configure('Treeview', background=c['field'], fieldbackground=c['field'], foreground=c['text'])
        style.map('Treeview', background=[('selected', c['accent'])], foreground=[('selected', '#000000')])
        style.configure('Treeview.Heading', background=c['panel'], foreground=c['text'])
        style.map('Treeview.Heading', background=[('active', c['hover'])])
        style.configure('TScrollbar', background=c['panel'], troughcolor=c['bg'], bordercolor=c['bg'], arrowcolor=c['dim'])
        style.map('TScrollbar', background=[('disabled', c['bg']), ('active', c['hover'])])
        style.configure('TProgressbar', background=c['accent'], troughcolor=c['field'])
        style.configure('TScale', background=c['bg'], troughcolor=c['field'])
        for pattern, value in (('*Toplevel.background', c['bg']), ('*Canvas.background', c['bg']),
                               ('*Text.background', c['field']), ('*Text.foreground', c['text']),
                               ('*Text.insertBackground', c['text']), ('*TCombobox*Listbox.background', c['field']),
                               ('*Listbox.background', c['field']), ('*Listbox.foreground', c['text']),
                               ('*Listbox.selectBackground', c['accent']), ('*Listbox.selectForeground', '#000000'),
                               ('*TCombobox*Listbox.foreground', c['text'])):
            root.option_add(pattern, value)
    for widget in _all(root):
        _dress(widget)


def window(win):
    """Give a newly made window the current look (its title bar too)."""
    for widget in [win] + _all(win):
        _dress(widget)


def show_share(bar, share):
    """A progress bar at `share` (0..1) done, or sweeping back and forth when that is not known (None)."""
    sweeping = str(bar.cget('mode')) == 'indeterminate'
    if share is None:
        if not sweeping:
            bar.configure(mode='indeterminate')
            bar.start(15)
        return
    if sweeping:
        bar.stop()
        bar.configure(mode='determinate')
    bar['value'] = share * float(bar.cget('maximum'))


def _all(widget):
    found = []
    for child in widget.winfo_children():
        found += [child] + _all(child)
    return found


def _dress(widget):
    kind = widget.winfo_class()
    if kind == 'Toplevel':
        widget.configure(background=DARK['bg'] if dark else 'SystemButtonFace')
        try:        # dark title bar on Windows 10 2004+ / 11; older systems just keep the light one
            handle = ctypes.windll.user32.GetParent(widget.winfo_id())
            ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, 20, ctypes.byref(ctypes.c_int(int(dark))), 4)
        except (AttributeError, OSError, tk.TclError):
            pass
    elif kind == 'Text':
        widget.configure(background=DARK['field'] if dark else 'SystemWindow', foreground=DARK['text'] if dark else 'SystemWindowText',
                         insertbackground=DARK['text'] if dark else 'SystemWindowText')
    elif kind == 'Listbox':
        widget.configure(background=DARK['field'] if dark else 'SystemWindow', foreground=DARK['text'] if dark else 'SystemWindowText')
    elif kind == 'Canvas' and str(widget.cget('background')) not in OWN_CANVAS:
        widget.configure(background=DARK['bg'] if dark else 'SystemButtonFace')
