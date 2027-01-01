"""Teaser reel: pick finished teasers by number, put them in order, and join them into one video where each
fades out and the next fades in."""
import os
import random
import re
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import media
import theme


def teaser_number(path):
    """The number in "name 12T.mp4", or None for other files (such as "name fullT.mp4")."""
    found = re.search(r' (\d+)T$', Path(path).stem)
    return int(found.group(1)) if found else None


def teasers_in(folder, stem=''):
    """Numbered teasers in a folder, by number; with `stem`, only that file name's."""
    files = [p for p in Path(folder).glob('*T.mp4') if teaser_number(p) is not None
             and (not stem or p.stem.lower().startswith(stem.lower() + ' '))] if Path(folder).is_dir() else []
    return sorted(files, key=lambda p: (p.stem[:p.stem.rfind(' ')].lower(), teaser_number(p)))


def numbers(text):
    """"3, 7, 12-15" as [3, 7, 12, 13, 14, 15], in the order typed (a reversed range counts down)."""
    picked = []
    for part in re.split(r'[,\s]+', text.strip()):
        span = re.fullmatch(r'(\d+)\s*-\s*(\d+)', part)
        if span:
            first, last = int(span.group(1)), int(span.group(2))
            picked += list(range(first, last + 1)) if first <= last else list(range(first, last - 1, -1))
        elif part.isdigit():
            picked.append(int(part))
    return picked


class ReelWindow:
    def __init__(self, master, folder, stem, gpu=False, to_resolve=None, sources=()):
        """`to_resolve(files, name)` asks the waiting Resolve script to put the reel's clips on a new timeline.
        `sources` are the project's timelines to pick teasers from: (label, folder, file name) each."""
        self.folder, self.stem, self.gpu, self.to_resolve = Path(folder), stem, gpu, to_resolve
        self.sources = list(sources) or [('This timeline', str(folder), stem)]
        self.found = teasers_in(folder, stem) or teasers_in(folder)
        self.order, self.cancel, self.result = [], threading.Event(), None
        self.win = tk.Toplevel(master)
        self.win.withdraw()
        self.win.title('Teaser reel')
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        body = ttk.Frame(self.win, padding=14)
        body.pack(fill='both', expand=True)
        top = ttk.Frame(body)
        top.grid(row=0, column=0, columnspan=3, sticky='ew', pady=(0, 8))
        ttk.Label(top, text='Teasers from').pack(side='left')
        self.source = ttk.Combobox(top, state='readonly', width=44, values=[label for label, _, _ in self.sources])
        self.source.current(0)
        self.source.pack(side='left', padx=6)
        self.source.bind('<<ComboboxSelected>>', lambda e: self.use(*self.sources[self.source.current()][1:]))
        ttk.Button(top, text='Other folder…', command=self.browse).pack(side='left')
        self.where = tk.StringVar()
        ttk.Label(body, textvariable=self.where, wraplength=640, foreground='#7c808a').grid(
            row=6, column=0, columnspan=3, sticky='w', pady=(8, 0))

        ttk.Label(body, text='Teasers').grid(row=1, column=0, sticky='w')
        ttk.Label(body, text='Reel, in this order').grid(row=1, column=2, sticky='w')
        self.all = tk.Listbox(body, selectmode='extended', width=38, height=16, exportselection=False)
        self.all.grid(row=2, column=0, sticky='nsew')
        self.reel = tk.Listbox(body, selectmode='extended', width=38, height=16, exportselection=False)
        self.reel.grid(row=2, column=2, sticky='nsew')
        self.all.bind('<Double-Button-1>', lambda e: self.add())
        self.reel.bind('<Double-Button-1>', lambda e: self.play(self.reel))
        middle = ttk.Frame(body)
        middle.grid(row=2, column=1, padx=10)
        for text, command in (('Add →', self.add), ('← Remove', self.remove), ('Move up', lambda: self.move(-1)),
                              ('Move down', lambda: self.move(1)), ('Shuffle', self.shuffle), ('Play teaser', self.play)):
            ttk.Button(middle, text=text, width=12, command=command).pack(pady=3)

        by_number = ttk.Frame(body)
        by_number.grid(row=3, column=0, columnspan=3, sticky='ew', pady=(10, 0))
        ttk.Label(by_number, text='Add by number (like 3, 7, 12-15)').pack(side='left')
        self.typed = tk.StringVar()
        entry = ttk.Entry(by_number, textvariable=self.typed, width=28)
        entry.pack(side='left', padx=6)
        entry.bind('<Return>', lambda e: self.add_numbers())
        ttk.Button(by_number, text='Add', command=self.add_numbers).pack(side='left')

        options = ttk.Frame(body)
        options.grid(row=4, column=0, columnspan=3, sticky='ew', pady=(10, 0))
        ttk.Label(options, text='Fade between clips (s)').pack(side='left')
        self.fade = tk.DoubleVar(value=0.5)
        ttk.Spinbox(options, textvariable=self.fade, from_=0, to=5, increment=0.25, width=6).pack(side='left', padx=6)
        ttk.Label(options, text='File name').pack(side='left', padx=(16, 0))
        self.name = tk.StringVar(value=f'{stem or "Teaser"} reel')
        self.use(folder, stem)
        ttk.Entry(options, textvariable=self.name, width=26).pack(side='left', padx=6)

        bottom = ttk.Frame(body)
        bottom.grid(row=5, column=0, columnspan=3, sticky='ew', pady=(12, 0))
        self.status = tk.StringVar(value='Double-click a teaser to add it; double-click one in the reel to play it.')
        ttk.Label(bottom, textvariable=self.status, wraplength=420).pack(side='left')
        self.loading = ttk.Progressbar(body, maximum=100)
        self.share = None           # of the parts made for a Resolve timeline; a reel is one long job
        self.make_button = ttk.Button(bottom, text='Make reel', command=self.make)
        self.make_button.pack(side='right')
        self.timeline_button = ttk.Button(bottom, text='Open as timeline in Resolve', command=lambda: self.make(timeline=True))
        if to_resolve:
            self.timeline_button.pack(side='right', padx=(0, 8))
        ttk.Button(bottom, text='Close', command=self.close).pack(side='right', padx=(0, 8))
        theme.window(self.win)
        self.win.update_idletasks()
        self.win.deiconify()
        self.win.lift()
        self.poll()

    # ---------- choosing and ordering ----------
    def use(self, folder, stem):
        """List another timeline's (or folder's) teasers. The reel keeps what is already in it, so a reel can mix
        timelines; it is saved in the folder shown here."""
        named = self.name.get() == f'{self.stem or "Teaser"} reel'
        self.folder, self.stem = Path(folder), stem
        self.found = teasers_in(folder, stem) or teasers_in(folder)
        self.all.delete(0, 'end')
        for path in self.found:
            self.all.insert('end', path.stem)
        if named:
            self.name.set(f'{stem or "Teaser"} reel')
        self.where.set(f'{len(self.found)} teasers in {self.folder}. The reel is saved there.')

    def browse(self):
        folder = filedialog.askdirectory(parent=self.win, initialdir=str(self.folder), title='Folder with teasers')
        if folder:
            self.source.set(folder)
            self.use(folder, '')

    def show(self, select=()):
        self.reel.delete(0, 'end')
        for n, path in enumerate(self.order, 1):
            self.reel.insert('end', f'{n}.  {path.stem}')
        for i in select:
            self.reel.selection_set(i)
        length = sum(media.duration(path) or 0 for path in self.order)
        self.status.set(f'{len(self.order)} teasers in the reel, about {int(length // 60)}:{int(length % 60):02d}.'
                        if self.order else 'The reel is empty.')

    def add(self):
        self.order += [self.found[i] for i in self.all.curselection() if self.found[i] not in self.order]
        self.show()

    def add_numbers(self):
        wanted, missing = numbers(self.typed.get()), []
        for number in wanted:
            match = next((p for p in self.found if teaser_number(p) == number), None)
            if match is None:
                missing.append(str(number))
            elif match not in self.order:
                self.order.append(match)
        self.show()
        self.typed.set('')
        if missing:
            self.status.set(f"No teaser numbered {', '.join(missing)} in this folder.")

    def remove(self):
        chosen = set(self.reel.curselection())
        self.order = [path for i, path in enumerate(self.order) if i not in chosen]
        self.show()

    def move(self, step):
        chosen = list(self.reel.curselection())
        if not chosen or (step < 0 and chosen[0] == 0) or (step > 0 and chosen[-1] == len(self.order) - 1):
            return
        for i in (chosen if step < 0 else reversed(chosen)):
            self.order[i], self.order[i + step] = self.order[i + step], self.order[i]
        self.show([i + step for i in chosen])

    def shuffle(self):
        random.shuffle(self.order)
        self.show()

    def play(self, box=None):
        """Open the selected teaser in the computer's media player to check it."""
        for source, paths in ((self.reel, self.order), (self.all, self.found)):
            if source.curselection() and box in (None, source):
                return os.startfile(paths[source.curselection()[0]])
        self.status.set('Select a teaser first.')

    # ---------- making ----------
    def make(self, timeline=False):
        """Make the reel as one video, or (timeline) as a timeline in Resolve to review first: each teaser is saved
        again with its fades in it, since Resolve's scripting cannot add fades, and those are placed back to back."""
        name = self.name.get().strip()
        if len(self.order) < 2:
            return messagebox.showerror('Teaser reel', 'Add at least two teasers to the reel.', parent=self.win)
        if not name or any(ch in name for ch in '\\/:*?"<>|'):
            return messagebox.showerror('Teaser reel', 'Enter a file name without \\ / : * ? " < > |', parent=self.win)
        target = self.folder / (name + '.mp4')
        if target.exists() and not timeline:
            return messagebox.showerror('Teaser reel', f'{target.name} already exists in that folder.', parent=self.win)
        try:
            fade = max(0.0, float(self.fade.get()))
        except (tk.TclError, ValueError):
            fade = 0.5
        self.make_button.state(['disabled'])
        self.timeline_button.state(['disabled'])
        self.share = 0.0 if timeline else None
        theme.show_share(self.loading, self.share)
        self.loading.grid(row=6, column=0, columnspan=3, sticky='ew', pady=(8, 0))
        self.status.set(f'Preparing {len(self.order)} teasers for the Resolve timeline…' if timeline else
                        f'Making {target.name} from {len(self.order)} teasers…')
        clips = list(self.order)

        def work():
            try:
                if timeline:
                    parts = self.folder / f"{name} timeline parts {time.strftime('%H%M%S')}"
                    parts.mkdir(parents=True, exist_ok=True)
                    files = [parts / f'{n:02d} {clip.stem}.mp4' for n, clip in enumerate(clips, 1)]
                    for n, (clip, part) in enumerate(zip(clips, files)):
                        media.make_reel([clip], part, fade, cancel=self.cancel, gpu=self.gpu, lead_in=n > 0)
                        self.share = (n + 1) / len(clips)
                    self.result = ('timeline', (files, name))
                    return
                media.make_reel(clips, target, fade, cancel=self.cancel, gpu=self.gpu)
                self.result = ('done', target)
            except media.Cancelled:
                self.result = ('stopped', target)
            except Exception as error:
                self.result = ('failed', str(error))
        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        if not self.win.winfo_exists():
            return
        if self.loading.winfo_ismapped():
            theme.show_share(self.loading, self.share)
        if self.result:
            self.loading.grid_remove()
            kind, value = self.result
            self.result = None
            self.make_button.state(['!disabled'])
            self.timeline_button.state(['!disabled'])
            if kind == 'timeline':
                self.status.set('Asking Resolve to build the timeline…')
                self.to_resolve(*value)
            elif kind == 'done':
                self.status.set(f'Saved {value.name}.')
                if messagebox.askyesno('Teaser reel', f'{value.name} is ready.\n\nPlay it now?', parent=self.win):
                    os.startfile(value)
            elif kind == 'failed':
                self.status.set('Could not make the reel.')
                messagebox.showerror('Teaser reel', value, parent=self.win)
        self.win.after(200, self.poll)

    def close(self):
        self.cancel.set()
        self.win.destroy()
