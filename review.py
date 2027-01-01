"""Thumbnail layout editor shown before rendering: drag, size, tilt and colour the title, TEASER label, logo and
extra text in a large preview, tint the picture or swap it for a screencap, for the whole batch or one thumbnail."""
import os
import queue
import random
import threading
import tkinter as tk
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, ttk

from PIL import Image, ImageTk

import theme
from thumbnail import compose, deal_titles, for_job, layout_with, load_titles, mirrored, vivid_color

TILE_W, TILE_H = 224, 126
VIEW_W, VIEW_H = 864, 486
SHOT_W, SHOT_H = 128, 72
NAMES = (('title', 'Title'), ('label', 'TEASER'), ('character', 'Character'), ('logo', 'Logo'), ('text', 'Extra text'), ('text2', 'Extra text 2'))


def clock(seconds):
    seconds = int(seconds)
    return f'{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}'


class ThumbnailReview:
    def __init__(self, master, jobs, thumb, on_render, on_back, finish_label=None, screencaps=None):
        """`jobs` carry name, title and teaser_index; a job's own layout goes in job['layout'], the batch layout in
        thumb['layout'], a job's own background in job['background']. All are changed in place. `screencaps` are
        (timeline seconds, source, source seconds, JPEG path) frames grabbed in the background as alternate pictures."""
        self.jobs, self.thumb, self.on_render, self.on_back = jobs, thumb, on_render, on_back
        thumb['layout'] = layout_with(thumb.get('layout'))
        self.current, self.boxes, self.drag, self.quiet, self.queued = 0, {}, None, False, False
        self.tile_images, self.tiles, self.pending, self.filling = {}, [], [], False
        self.screencaps, self.picture_file, self.closed = screencaps or [], thumb['background'], False
        self.shot_images, self.shot_tiles, self.grabbed = {}, {}, queue.Queue()
        self.grip, self.sample = None, None
        self.caps_counted = len(self.screencaps)
        self.to_draw = self.looked_at = 0          # for the loading bar: thumbnails in this round, screencap spots done

        self.win = tk.Toplevel(master)
        self.win.title('Review thumbnails')
        self.win.geometry(f'{TILE_W + VIEW_W + 330}x{VIEW_H + 395}')
        self.win.protocol('WM_DELETE_WINDOW', self.back)
        self.win.withdraw()       # shown once built and themed, so it never flashes white in dark mode
        ttk.Label(self.win, padding=(14, 10, 14, 4), text=f'{len(jobs)} thumbnails. Pick one on the left; drag things in '
                  'the preview to move them, double-click one to change its text; size, tilt and colours are on the right.').pack(anchor='w')
        body = ttk.Frame(self.win, padding=(14, 4))
        body.pack(fill='both', expand=True)

        strip = ttk.Frame(body)
        strip.pack(side='left', fill='y')
        self.list = tk.Canvas(strip, width=TILE_W + 8, highlightthickness=0)
        bar = ttk.Scrollbar(strip, orient='vertical', command=self.list.yview)
        self.list.configure(yscrollcommand=bar.set)
        bar.pack(side='right', fill='y')
        self.list.pack(side='left', fill='y')
        cells = ttk.Frame(self.list)
        self.list.create_window((0, 0), window=cells, anchor='nw')
        cells.bind('<Configure>', lambda e: self.list.configure(scrollregion=self.list.bbox('all')))
        self.list.bind('<MouseWheel>', lambda e: self.list.yview_scroll(-1 if e.delta > 0 else 1, 'units'))
        # Without a picture a label's size counts characters, which makes it huge and pushes drawn tiles out of view.
        self.blank = ImageTk.PhotoImage(Image.new('RGB', (TILE_W, TILE_H), '#222'))
        for n, job in enumerate(jobs):
            cell = ttk.Frame(cells, padding=3)
            cell.pack()
            picture = tk.Label(cell, image=self.blank, width=TILE_W, height=TILE_H, background='#222', cursor='hand2', bd=2, relief='flat')
            picture.pack()
            caption = ttk.Label(cell)
            caption.pack(anchor='w')
            picture.bind('<Button-1>', lambda e, n=n: self.select(n, e))
            picture.bind('<MouseWheel>', lambda e: self.list.yview_scroll(-1 if e.delta > 0 else 1, 'units'))
            self.tiles.append((picture, caption))
            self.pending.append(n)

        center = ttk.Frame(body)
        center.pack(side='left', padx=12, anchor='n')
        self.view = tk.Canvas(center, width=VIEW_W, height=VIEW_H, background='#111', highlightthickness=0, cursor='fleur')
        self.view.pack()
        guides = []
        looks = thumb.get('visualizer') or {}
        if looks.get('mode') in ('all', 'still') and looks.get('look', {}).get('outline', True):
            guides.append("Red box: the visualizer's space. Drag its inner edge to resize it.")
        if (thumb.get('subtitles') or {}).get('on'):
            guides.append('Yellow box: where subtitles go. Drag it to move it, its sides to set how wide a line may get; '
                          'double-click it to put it back.')
        if guides:
            ttk.Label(center, text='\n'.join(guides), foreground='#7c808a').pack(anchor='w', pady=(4, 0))
        shelf = ttk.Frame(center)
        shelf.pack(fill='x', pady=(8, 0))
        head = ttk.Frame(shelf)
        head.pack(fill='x')
        every = self.screencaps[1][0] - self.screencaps[0][0] if len(self.screencaps) > 1 else 0
        ttk.Label(head, text='Picture: click one (follows "Changes apply to")'
                  + (f". Screencaps every {f'{every / 60:.0f} min' if every >= 60 else f'{every:.0f} s'} of the timeline."
                     if every else '.')).pack(side='left')
        self.own_button = ttk.Button(head, text='Each thumbnail: a screencap from its clip', state='disabled',
                                     command=self.own_screencaps)
        if self.screencaps:
            self.own_button.pack(side='right')
        ttk.Button(head, text='Add picture…', command=self.add_picture).pack(side='right', padx=(0, 6))
        self.shelf = tk.Canvas(shelf, width=VIEW_W, height=SHOT_H + 26, highlightthickness=0)
        bar = ttk.Scrollbar(shelf, orient='horizontal', command=self.shelf.xview)
        self.shelf.configure(xscrollcommand=bar.set)
        self.shelf.pack(fill='x')
        bar.pack(fill='x')
        self.shots = ttk.Frame(self.shelf)
        self.shelf.create_window((0, 0), window=self.shots, anchor='nw')
        self.shots.bind('<Configure>', lambda e: self.shelf.configure(scrollregion=self.shelf.bbox('all')))
        self.view.bind('<ButtonPress-1>', self.press)
        self.view.bind('<B1-Motion>', self.move)
        self.view.bind('<ButtonRelease-1>', self.release)
        self.view.bind('<Motion>', self.hover)
        self.view.bind('<Double-Button-1>', self.edit_text)

        side = ttk.Frame(body, width=300)
        side.pack(side='left', fill='y', anchor='n')
        self.scope = tk.StringVar(value='all')
        scope = ttk.LabelFrame(side, text='Changes apply to', padding=6)
        scope.pack(fill='x')
        ttk.Radiobutton(scope, text='All thumbnails', value='all', variable=self.scope, command=self.show_controls).pack(anchor='w')
        self.picked, self.one_text = {0}, tk.StringVar(value='Selected thumbnail')
        ttk.Radiobutton(scope, textvariable=self.one_text, value='one', variable=self.scope, command=self.show_controls).pack(anchor='w')
        ttk.Label(scope, text='Ctrl-click or Shift-click thumbnails\nto select several.', foreground='#7c808a').pack(anchor='w')
        self.kind = tk.StringVar(value='title')
        element = ttk.LabelFrame(side, text='Element', padding=6)
        element.pack(fill='x', pady=(8, 0))
        for value, text in NAMES:
            ttk.Radiobutton(element, text=text, value=value, variable=self.kind, command=self.show_controls).pack(anchor='w')
        controls = ttk.LabelFrame(side, text='Selected element', padding=6)
        controls.pack(fill='x', pady=(8, 0))
        self.visible = tk.BooleanVar(value=True)
        ttk.Checkbutton(controls, text='Show it', variable=self.visible, command=lambda: self.change(visible=self.visible.get())).pack(anchor='w')
        self.size = tk.DoubleVar(value=1.0)
        self.size_text = tk.StringVar()
        ttk.Label(controls, textvariable=self.size_text).pack(anchor='w', pady=(6, 0))
        ttk.Scale(controls, from_=0.3, to=3.0, variable=self.size, command=lambda v: self.change(size=round(float(v), 2))).pack(fill='x')
        self.angle = tk.DoubleVar(value=0.0)
        self.angle_text = tk.StringVar()
        ttk.Label(controls, textvariable=self.angle_text).pack(anchor='w', pady=(6, 0))
        ttk.Scale(controls, from_=-45, to=45, variable=self.angle, command=lambda v: self.change(angle=round(float(v), 1))).pack(fill='x')
        colors = ttk.Frame(controls)
        colors.pack(fill='x', pady=(6, 0))
        self.swatches = {}
        for key, text in (('fill', 'Fill'), ('outline', 'Outline')):
            ttk.Label(colors, text=text).pack(side='left')
            self.swatches[key] = tk.Button(colors, width=3, relief='solid', bd=1, command=lambda k=key: self.pick_color(k))
            self.swatches[key].pack(side='left', padx=(4, 14))
        self.random_color_button = ttk.Button(colors, text='Random', width=8, command=self.random_color)
        self.random_color_button.pack(side='right')
        self.words_text = tk.StringVar()
        ttk.Label(controls, textvariable=self.words_text).pack(anchor='w', pady=(6, 0))
        self.words = tk.Text(controls, width=28, height=5, font=('Segoe UI', 9), wrap='none')
        self.words.pack(fill='x')
        self.words.bind('<KeyRelease>', lambda e: self.type_text())
        tint = ttk.LabelFrame(side, text='Colour filter on the picture', padding=6)
        tint.pack(fill='x', pady=(8, 0))
        row = ttk.Frame(tint)
        row.pack(fill='x')
        self.tint_swatch = tk.Button(row, width=3, relief='solid', bd=1, command=self.pick_tint)
        self.tint_swatch.pack(side='left')
        self.strength_text = tk.StringVar()
        ttk.Label(row, textvariable=self.strength_text).pack(side='left', padx=(8, 0))
        self.strength = tk.DoubleVar(value=0.0)
        ttk.Scale(tint, from_=0.0, to=0.6, variable=self.strength,
                  command=lambda v: self.change(kind='filter', strength=round(float(v), 2))).pack(fill='x')
        actions = ttk.Frame(side)
        actions.pack(fill='x', pady=(10, 0))
        dice = ttk.Frame(actions)
        dice.pack(fill='x')
        if thumb.get('titles'):
            ttk.Button(dice, text='Random title', command=self.random_title).pack(side='left', fill='x', expand=True, pady=(0, 4))
        if len(thumb.get('characters') or []) > 1:
            ttk.Button(dice, text='Random character', command=self.random_character).pack(side='left', fill='x', expand=True, pady=(0, 4))
        ttk.Button(actions, text='Random background for selected', command=self.random_background).pack(fill='x', pady=(0, 4))
        ttk.Button(actions, text='Mirror selected', command=self.mirror).pack(fill='x')
        self.reset_button = ttk.Button(actions, text='Reset selected to the batch layout', command=self.reset)
        self.reset_button.pack(fill='x', pady=(4, 0))

        bottom = ttk.Frame(self.win, padding=(14, 8))
        bottom.pack(fill='x', side='bottom', before=body)    # always visible, even on a short screen
        ttk.Button(bottom, text='Back', command=self.back).pack(side='left')
        ttk.Button(bottom, text=finish_label or f'Render {len(jobs)} clips', command=self.render).pack(side='right')
        self.loading, self.loading_text = ttk.Progressbar(bottom, maximum=100, length=240), tk.StringVar()
        self.loading_label = ttk.Label(bottom, textvariable=self.loading_text, foreground='#7c808a')
        for path in dict.fromkeys((thumb.get('backgrounds') or [self.picture_file])
                                  + [job['background'] for job in jobs if job.get('background')]):
            self.add_shot(path, Path(path).stem[:16])
        if self.screencaps:
            threading.Thread(target=self.grab_screencaps, daemon=True).start()
            self.win.after(200, self.collect_shots)
        theme.window(self.win)
        self.win.update_idletasks()
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()
        self.select(0)
        self.filling = True
        self.win.after(10, self.draw_tiles)
        self.show_loading()

    def show_loading(self):
        """A bar at the bottom while thumbnails are being drawn or screencaps grabbed."""
        if self.closed or not self.win.winfo_exists():
            return
        self.to_draw = max(self.to_draw, len(self.pending))
        drawn, looked, caps = self.to_draw - len(self.pending), self.looked_at, len(self.screencaps)
        parts = ([f'Drawing thumbnails: {drawn} of {self.to_draw}'] if self.pending else []) + \
            ([f'Getting screencaps: {looked} of {caps}'] if looked < caps else [])
        if parts:
            if not self.loading.winfo_ismapped() and looked == caps:
                self.caps_counted = 0          # a later round only draws thumbnails
            counted = self.caps_counted
            self.loading_text.set('  ·  '.join(parts))
            theme.show_share(self.loading, (drawn + min(looked, counted)) / (self.to_draw + counted))
            if not self.loading.winfo_ismapped():
                self.loading.pack(side='left', padx=(16, 8))
                self.loading_label.pack(side='left')
        else:
            self.to_draw = 0
            self.loading.pack_forget()
            self.loading_label.pack_forget()
        self.win.after(100, self.show_loading)

    # ---------- layouts ----------
    def layout_of(self, n):
        return self.jobs[n].get('layout') or self.thumb['layout']

    def background_of(self, n):
        return self.jobs[n].get('background') or self.thumb['background']

    def picture(self, n, width, height):
        job = self.jobs[n]
        return compose(self.background_of(n), job['title'], self.label_of(n), width, height,
                       for_job(self.layout_of(n), job), self.thumb.get('logo') or None, self.thumb.get('title_font') or None,
                       self.thumb.get('label_font') or None, job.get('character'), self.visualizer_area(n, width, height))

    def visualizer_area(self, n, width, height):
        """Where the audio visualizer will cover this thumbnail (x, y, w, h), or None when it is off for it."""
        wanted = self.thumb.get('visualizer') or {}
        if wanted.get('mode') == 'all' or (wanted.get('mode') == 'still' and self.jobs[n].get('thumb_all')):
            from visualizer import area
            return area(width, height, wanted.get('look'))

    def outlined(self):
        """The red box on the shown thumbnail: where the visualizer will be (x, y, w, h, edge), when it is outlined."""
        wanted = self.thumb.get('visualizer') or {}
        covered = self.visualizer_area(self.current, VIEW_W, VIEW_H)
        if covered and wanted.get('look', {}).get('outline', True):
            from visualizer import look_of
            return (*covered, look_of(wanted.get('look'))['edge'])

    def subtitle_box(self):
        """The yellow box on the shown thumbnail: the space subtitle text may fill (x0, y0, x1, y1), when they are on."""
        wanted = self.thumb.get('subtitles') or {}
        if not wanted.get('on'):
            return None
        import subtitles
        from visualizer import look_of
        covered = self.visualizer_area(self.current, VIEW_W, VIEW_H)
        lift = covered[3] if covered and look_of(self.thumb['visualizer'].get('look'))['edge'] == 'bottom' else 0
        left, right, bottom, size = subtitles.box(wanted['place'], VIEW_W, VIEW_H, lift)
        # ponytail: lines guessed from the width (three words to a line); measure real words if this misleads
        wide = (VIEW_W - left - right) / VIEW_W
        lines = 1 if wide >= 0.6 else 2 if wide >= 0.4 else 3
        return left, VIEW_H - bottom - lines * size, VIEW_W - right, VIEW_H - bottom

    def targets(self):
        """The thumbnails an action applies to: all of them, or the selected ones."""
        return list(range(len(self.jobs))) if self.scope.get() == 'all' else sorted(self.picked)

    def change(self, kind=None, **spec):
        """Change the batch layout, or each selected thumbnail's own layout (made on its first edit)."""
        if self.quiet:
            return
        kind = kind or self.kind.get()
        if self.scope.get() == 'one':
            for n in self.picked:
                job = self.jobs[n]
                job['layout'] = layout_with(job.get('layout') or self.thumb['layout'])
                job['layout'][kind].update(spec)
        else:
            self.thumb['layout'][kind].update(spec)
        self.after_change()

    def after_change(self):
        self.show_controls(sync=False)
        self.draw_view()
        own = self.scope.get() == 'one'
        self.redraw(sorted(self.picked) if own else [n for n, job in enumerate(self.jobs) if not job.get('layout')])

    def label_of(self, n):
        job = self.jobs[n]
        return job.get('label') or ('' if job.get('whole') else f"TEASER: {job['teaser_index']}")

    def type_text(self):
        """The text box edits the selected element: title and TEASER label per thumbnail, extra text by scope."""
        value, kind = self.words.get('1.0', 'end-1c'), self.kind.get()
        if self.quiet or kind in ('logo', 'character'):
            return
        if kind in ('text', 'text2'):
            return self.change(kind=kind, value=value)
        for n in self.picked:
            self.jobs[n]['title' if kind == 'title' else 'label'] = ' '.join(value.split())
        self.draw_view()
        self.redraw(sorted(self.picked))

    def random_title(self):
        """A new random title for every target, each line used before any repeats."""
        targets = self.targets()
        for n, title in zip(targets, deal_titles(load_titles(self.thumb['titles']), len(targets))):
            self.jobs[n]['title'] = title
        self.kind.set('title')
        self.show_controls()
        self.redraw(targets)

    def random_color(self):
        """A random bright colour for the selected text: every target thumbnail gets its own for the title; other
        texts get one each when thumbnails are selected, or one shared colour for the whole batch."""
        kind = self.kind.get()
        if kind == 'title':
            for n in self.targets():
                self.jobs[n]['title_color'] = vivid_color()
            self.redraw(self.targets())
            return self.after_change()
        if self.scope.get() == 'all':
            return self.set_color('fill', vivid_color())
        for n in self.picked:
            job = self.jobs[n]
            job['layout'] = layout_with(job.get('layout') or self.thumb['layout'])
            job['layout'][kind]['fill'] = vivid_color()
        self.after_change()

    def edit_text(self, event):
        if self.grip_at(event) in ('left', 'right', 'move'):
            self.thumb['subtitles']['place'].clear()        # back to bottom centre, above the visualizer
            self.grip = None
            return self.draw_view()
        if self.hit(event) in ('title', 'label', 'text', 'text2'):
            self.words.focus_set()
            self.words.tag_add('sel', '1.0', 'end-1c')
            self.words.mark_set('insert', 'end-1c')

    def random_character(self):
        """Another character picture at random, never the one already shown."""
        for n in self.targets():
            job = self.jobs[n]
            shown = os.path.normcase(os.path.normpath(job.get('character') or ''))
            others = [c for c in self.thumb['characters'] if os.path.normcase(os.path.normpath(c)) != shown]
            job['character'] = random.choice(others or self.thumb['characters'])
        self.kind.set('character')
        self.show_controls()
        self.redraw(self.targets())

    def pick_color(self, key):
        kind = self.kind.get()
        spec = for_job(self.layout_of(self.current), self.jobs[self.current])[kind]
        if not spec.get(key):
            return
        chosen = colorchooser.askcolor(spec[key], parent=self.win, title=f'{key.title()} colour')[1]
        if chosen:
            self.set_color(key, chosen)

    def set_color(self, key, chosen):
        kind = self.kind.get()
        if key not in self.layout_of(self.current)[kind]:
            return
        if kind == 'title' and key == 'fill':
            # Title colours can be dealt per thumbnail; this thumbnail only keeps its own, all thumbnails share one.
            if self.scope.get() == 'one':
                for n in self.picked:
                    self.jobs[n]['title_color'] = chosen
                return self.after_change()
            for job in self.jobs:
                job.pop('title_color', None)
            self.thumb['title_colors'] = [chosen]
            self.redraw(range(len(self.jobs)))
        self.change(**{key: chosen})

    def pick_tint(self):
        chosen = colorchooser.askcolor(self.layout_of(self.current)['filter']['color'], parent=self.win, title='Filter colour')[1]
        if chosen:
            self.change(kind='filter', color=chosen, strength=max(0.15, self.layout_of(self.current)['filter']['strength']))
            self.show_controls()

    # ---------- pictures ----------
    def grab_screencaps(self):
        from media import screencap
        for self.looked_at, (_, source, seconds, target) in enumerate(self.screencaps):
            if self.closed:
                return
            try:
                if not Path(target).is_file():
                    Path(target).parent.mkdir(parents=True, exist_ok=True)
                    screencap(source, seconds, target)
                self.grabbed.put(target)
            except Exception:
                continue          # an unreadable spot is just left out
        self.looked_at = len(self.screencaps)
        self.grabbed.put(None)

    def collect_shots(self):
        if self.closed or not self.win.winfo_exists():
            return
        times = {target: t for t, _, _, target in self.screencaps}
        while not self.grabbed.empty():
            target = self.grabbed.get_nowait()
            if target is None:
                self.own_button.configure(state='normal')
                return
            self.add_shot(target, clock(times[target]))
        self.win.after(200, self.collect_shots)

    def add_shot(self, path, caption):
        try:
            picture = Image.open(path)
            picture.thumbnail((SHOT_W, SHOT_H))
        except OSError:
            return
        self.shot_images[path] = ImageTk.PhotoImage(picture)
        cell = ttk.Frame(self.shots, padding=2)
        cell.pack(side='left')
        tile = tk.Label(cell, image=self.shot_images[path], bd=2, relief='flat', background='#222', cursor='hand2')
        tile.pack()
        ttk.Label(cell, text=caption).pack()
        tile.bind('<Button-1>', lambda e: self.use_background(path))
        tile.bind('<MouseWheel>', lambda e: self.shelf.xview_scroll(-1 if e.delta > 0 else 1, 'units'))
        self.shot_tiles[path] = tile
        self.mark_background()

    def add_picture(self):
        """Any picture file as a background: added to the strip and used right away (follows the scope)."""
        path = filedialog.askopenfilename(parent=self.win, title='Thumbnail picture', filetypes=[
            ('Pictures', '*.png *.jpg *.jpeg *.webp *.bmp'), ('All files', '*.*')])
        if not path:
            return
        if path not in self.shot_tiles:
            self.add_shot(path, Path(path).stem[:16])
        if path in self.shot_tiles:
            self.use_background(path)
            self.shelf.update_idletasks()
            self.shelf.xview_moveto(1.0)

    def mark_background(self):
        chosen = self.background_of(self.current)
        for path, tile in self.shot_tiles.items():
            tile.configure(relief='solid' if path == chosen else 'flat', background='#4fb3ff' if path == chosen else '#222')

    def use_background(self, path):
        if self.scope.get() == 'one':
            for n in self.picked:
                if path == self.thumb['background']:
                    self.jobs[n].pop('background', None)
                else:
                    self.jobs[n]['background'] = path
            self.redraw(sorted(self.picked))
        else:
            self.thumb['background'] = path
            self.redraw([n for n, job in enumerate(self.jobs) if not job.get('background')])
        self.draw_view()
        self.mark_background()

    def random_background(self):
        """Another picture at random for each selected thumbnail, never the one it shows: from your own pictures, or
        from the screencaps too when there is only one of those. Each is used once before any repeats."""
        caps = {target for _, _, _, target in self.screencaps}
        own = [path for path in self.shot_tiles if path not in caps]
        pool = own if len(own) > 1 else list(self.shot_tiles)
        if len(pool) < 2:
            return messagebox.showinfo('Random background', 'There is only one picture to choose from. Click Add picture… '
                                       'to add more.', parent=self.win)
        left = []
        for n in sorted(self.picked):
            shown = self.background_of(n)
            if not set(left) - {shown}:
                left = random.sample(pool, len(pool))
            choice = next(path for path in left if path != shown)
            left.remove(choice)
            self.jobs[n]['background'] = choice
        self.redraw(sorted(self.picked))
        self.draw_view()
        self.mark_background()

    def own_screencaps(self):
        """Give every thumbnail the screencap nearest the middle of its clip."""
        shots = [(t, target) for t, _, _, target in self.screencaps if target in self.shot_tiles]
        if not shots:
            return
        for job in self.jobs:
            middle = (job.get('start', 0) + job.get('end', 0)) / 2
            job['background'] = min(shots, key=lambda shot: abs(shot[0] - middle))[1]
        self.redraw(range(len(self.jobs)))
        self.draw_view()
        self.mark_background()

    def mirror(self):
        for n in self.picked:
            self.jobs[n]['layout'] = mirrored(self.layout_of(n))
        self.scope.set('one')
        self.after_change()

    def reset(self):
        for n in self.picked:
            self.jobs[n].pop('layout', None)
        self.redraw(sorted(self.picked))
        self.scope.set('all')
        self.after_change()

    # ---------- drawing ----------
    def select(self, n, event=None):
        """Click selects one thumbnail; Ctrl-click adds or removes one; Shift-click selects the range from the shown one."""
        shift, ctrl = bool(event and event.state & 0x1), bool(event and event.state & 0x4)
        if shift:
            self.picked = set(range(min(self.current, n), max(self.current, n) + 1)) | (self.picked if ctrl else set())
        elif ctrl:
            self.picked ^= {n}
            self.picked = self.picked or {n}
        else:
            self.picked = {n}
        self.current = n if n in self.picked else min(self.picked)
        for i, (tile, _) in enumerate(self.tiles):
            tile.configure(relief='solid' if i in self.picked else 'flat',
                           background='#4fb3ff' if i == self.current else '#2f6f9f' if i in self.picked else '#222')
        many = len(self.picked) > 1
        self.one_text.set(f'Selected thumbnails ({len(self.picked)})' if many else 'Selected thumbnail')
        if many or self.jobs[self.current].get('layout'):
            self.scope.set('one')
        self.show_controls()
        self.mark_background()

    def show_controls(self, sync=True):
        spec = self.layout_of(self.current)[self.kind.get()]
        if sync:
            self.quiet = True
            self.visible.set(spec['visible'])
            self.size.set(spec['size'])
            self.angle.set(spec['angle'])
            kind, job = self.kind.get(), self.jobs[self.current]
            self.words.configure(state='normal')
            self.words.delete('1.0', 'end')
            self.words.insert('1.0', {'title': job['title'], 'label': self.label_of(self.current), 'logo': '', 'character': '',
                                      'text': self.layout_of(self.current)['text'].get('value', ''),
                                      'text2': self.layout_of(self.current)['text2'].get('value', '')}[kind])
            self.words_text.set({'title': 'Title (this thumbnail)', 'label': 'TEASER label (this thumbnail)',
                                 'logo': 'The logo has no text', 'character': 'Pictures: Character in the main window',
                                 'text': 'Extra text (up to 10 lines)', 'text2': 'Extra text 2 (up to 10 lines)'}[kind])
            if kind in ('logo', 'character'):
                self.words.configure(state='disabled')
            self.strength.set(self.layout_of(self.current)['filter']['strength'])
            self.quiet = False
        shown = for_job(self.layout_of(self.current), self.jobs[self.current])[self.kind.get()]
        self.random_color_button.state(['!disabled'] if shown.get('fill') else ['disabled'])
        for key, swatch in self.swatches.items():
            color = shown.get(key)
            swatch.configure(state='normal' if color else 'disabled', background=color or 'SystemButtonFace',
                             activebackground=color or 'SystemButtonFace')
        tint = self.layout_of(self.current)['filter']
        self.tint_swatch.configure(background=tint['color'], activebackground=tint['color'])
        self.strength_text.set(f"Strength {tint['strength'] * 100:.0f}%" if tint['strength'] else 'Off: pick a colour or drag')
        self.size_text.set(f"Size  ×{spec['size']:.2f}")
        self.angle_text.set(f"Tilt  {spec['angle']:+.1f}°")
        self.reset_button.configure(state='normal' if self.jobs[self.current].get('layout') else 'disabled')
        if sync:
            self.draw_view()

    def draw_view(self):
        """Redraw the preview at most once per idle moment, so dragging stays smooth."""
        if not self.queued:
            self.queued = True
            self.win.after_idle(self._draw_view)

    def _draw_view(self):
        self.queued = False
        if not self.win.winfo_exists():
            return
        frame, self.boxes = self.picture(self.current, VIEW_W, VIEW_H)
        self.view_image = ImageTk.PhotoImage(frame)
        self.view.delete('all')
        self.view.create_image(0, 0, image=self.view_image, anchor='nw')
        box = self.boxes.get(self.kind.get())
        if box:
            self.view.create_rectangle(*box, outline='#4fb3ff', dash=(4, 3), width=2)
        covered = self.outlined()
        if covered:
            x, y, w, h, edge = covered      # the most the visualizer can take up; text is kept out of it
            self.view.create_rectangle(x + 1, y + 1, x + w - 2, y + h - 2, outline='#ff2b2b', dash=(6, 4), width=2)
            # a solid bar on its inner edge: the handle that resizes it
            along = edge in ('bottom', 'top')
            cx, cy = (x + w / 2, y if edge == 'bottom' else y + h) if along else (x if edge == 'right' else x + w, y + h / 2)
            self.view.create_line(cx - 26 * along, cy - 26 * (not along), cx + 26 * along, cy + 26 * (not along),
                                  fill='#ff2b2b', width=6, capstyle='round')
        spot = self.subtitle_box()
        if spot:
            import subtitles
            x0, y0, x1, y1 = spot
            if self.sample is None:
                self.sample = ImageTk.PhotoImage(subtitles.sample(VIEW_H, self.thumb.get('title_font') or None,
                                                                  self.thumb['subtitles'].get('colours')))
            pad = (self.sample.height() - round(VIEW_H * 0.072)) // 2      # the text's outline reaches this far past it
            self.view.create_image((x0 + x1) / 2, y1 + pad, image=self.sample, anchor='s')
            self.view.create_rectangle(x0, y0 - pad, x1, y1 + pad, outline='#ffd84a', dash=(6, 4), width=2)
            self.view.create_text(x0 + 4, y0 - pad - 2, text='Subtitles', anchor='sw', fill='#ffd84a', font=('Segoe UI', 8))

    def draw_tiles(self):
        """Draw one list tile per tick so a long batch fills in without freezing the window."""
        self.filling = bool(self.pending) and self.win.winfo_exists()
        if not self.filling:
            return
        n = self.pending.pop(0)
        self.tile_images[n] = ImageTk.PhotoImage(self.picture(n, TILE_W, TILE_H)[0])
        tile, caption = self.tiles[n]
        tile.configure(image=self.tile_images[n], width=TILE_W, height=TILE_H)
        job = self.jobs[n]
        caption.configure(text='  ·  '.join(filter(None, (job['name'], self.label_of(n), job.get('layout') and 'own layout'))))
        self.win.after(1, self.draw_tiles)

    def redraw(self, numbers):
        self.pending = [n for n in numbers if n not in self.pending] + self.pending
        if self.pending and not self.filling:
            self.filling = True
            self.win.after(150, self.draw_tiles)

    # ---------- dragging ----------
    def hit(self, event):
        return next((kind for kind in ('label', 'title', 'text', 'text2', 'logo', 'character')
                     if kind in self.boxes and self.boxes[kind][0] <= event.x <= self.boxes[kind][2]
                     and self.boxes[kind][1] <= event.y <= self.boxes[kind][3]), None)

    def grip_at(self, event):
        """The part of a guide box under the pointer: 'size' (the visualizer's inner edge), or the subtitle box's
        'left' or 'right' side or 'move'. Inside the subtitle box, a thumbnail element under the pointer comes first."""
        covered = self.outlined()
        if covered:
            x, y, w, h, edge = covered
            inner = dict(bottom=y, top=y + h, left=x + w, right=x)[edge]
            if abs((event.y if edge in ('bottom', 'top') else event.x) - inner) <= 6:
                return 'size'
        spot = self.subtitle_box()
        if spot and spot[1] - 8 <= event.y <= spot[3] + 8:
            x0, y0, x1, y1 = spot
            if abs(event.x - x0) <= 6:
                return 'left'
            if abs(event.x - x1) <= 6:
                return 'right'
            if x0 < event.x < x1 and (min(abs(event.y - y0), abs(event.y - y1)) <= 8 or not self.hit(event)):
                return 'move'

    def hover(self, event):
        grip = self.grip_at(event)
        upright = grip == 'size' and self.outlined()[4] in ('bottom', 'top')
        self.view.configure(cursor='sb_v_double_arrow' if upright else 'sb_h_double_arrow' if grip in ('size', 'left', 'right')
                            else 'fleur')

    def pull(self, event):
        """Drag a guide box: the visualizer's inner edge sets its size, the subtitle box moves or changes width."""
        grip, x0, y0, spot = self.grip
        if grip == 'size':
            look, edge = self.thumb['visualizer']['look'], self.outlined()[4]
            deep = dict(bottom=VIEW_H - event.y, top=event.y, left=event.x, right=VIEW_W - event.x)[edge]
            look['size'] = min(60, max(4, round(deep / (VIEW_H if edge in ('bottom', 'top') else VIEW_W) * 100)))
        else:
            left, _, right, bottom = spot
            dx = event.x - x0
            if grip == 'move':
                left, right, bottom = left + dx, right + dx, bottom + event.y - y0
            elif grip == 'left':
                left = min(left + dx, right - 0.3 * VIEW_W)
            else:
                right = max(right + dx, left + 0.3 * VIEW_W)
            wide = min(VIEW_W, right - left)
            centre = min(VIEW_W - wide / 2, max(wide / 2, (left + right) / 2))
            self.thumb['subtitles']['place'].update(x=round(centre / VIEW_W, 4), y=round(min(1.0, max(0.08, bottom / VIEW_H)), 4),
                                                    width=round(wide / VIEW_W, 4))
        self.draw_view()

    def release(self, event):
        if self.grip and self.grip[0] == 'size':
            self.redraw(range(len(self.jobs)))        # their text moves out of the visualizer's new space
        self.drag = self.grip = None

    def press(self, event):
        grip = self.grip_at(event)
        if grip:
            self.grip = grip, event.x, event.y, self.subtitle_box()
            return
        hit = self.hit(event)
        if hit:
            self.kind.set(hit)
            spec = self.layout_of(self.current)[hit]
            self.drag = (event.x, event.y, spec['x'], spec['y'])
            self.show_controls()

    def move(self, event):
        if self.grip:
            return self.pull(event)
        if not self.drag:
            return
        x0, y0, sx, sy = self.drag
        self.change(x=round(min(1.0, max(0.0, sx + (event.x - x0) / VIEW_W)), 4),
                    y=round(min(1.0, max(0.0, sy + (event.y - y0) / VIEW_H)), 4))

    # ---------- finish ----------
    def render(self):
        self.closed = True
        self.win.destroy()
        self.on_render()

    def back(self):
        self.closed = True
        self.win.destroy()
        self.on_back()
