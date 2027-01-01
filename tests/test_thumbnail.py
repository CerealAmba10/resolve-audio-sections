"""Thumbnail frames: layout, title dealing, and videos opening on them (real FFmpeg)."""
import random
import shutil
import subprocess
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from PIL import Image

import media
import thumbnail


class ThumbnailTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp())
        cls.background = cls.folder / 'background.png'
        Image.new('RGB', (800, 600), (20, 30, 90)).save(cls.background)

    def test_titles_are_used_up_before_repeating(self):
        dealt = thumbnail.deal_titles(['a', 'b', 'c'], 7, random.Random(3))
        self.assertEqual(sorted(dealt[:3]), ['a', 'b', 'c'])
        self.assertEqual(sorted(dealt[3:6]), ['a', 'b', 'c'])
        self.assertEqual(thumbnail.deal_titles([], 2), [])

    def test_title_top_left_label_top_right(self):
        frame = thumbnail.render(self.background, 'Drain yourself for mommy', 'TEASER: 29', 640, 360)
        self.assertEqual(frame.size, (640, 360))
        pink = [(x, y) for y in range(0, 360, 3) for x in range(0, 640, 3)
                if (lambda p: p[0] > 230 and 50 < p[1] < 110 and p[2] > 170)(frame.getpixel((x, y)))]
        cyan = [(x, y) for y in range(0, 360, 3) for x in range(0, 640, 3)
                if (lambda p: p[0] < 80 and p[1] > 150 and p[2] > 230)(frame.getpixel((x, y)))]
        self.assertTrue(pink and max(x for x, _ in pink) < 640 * 0.55 and max(y for _, y in pink) < 360 * 0.55)
        self.assertTrue(cyan and min(x for x, _ in cyan) > 640 * 0.6 and max(y for _, y in cyan) < 360 * 0.25)

    def test_mirrored_layout_puts_title_right_and_label_left(self):
        frame = thumbnail.render(self.background, 'Good girl', 'TEASER: 3', 640, 360, layout=thumbnail.mirrored(None))
        pink = [x for y in range(0, 180, 3) for x in range(0, 640, 3)
                if (lambda p: p[0] > 230 and 50 < p[1] < 110 and p[2] > 170)(frame.getpixel((x, y)))]
        cyan = [x for y in range(0, 90, 3) for x in range(0, 640, 3)
                if (lambda p: p[0] < 80 and p[1] > 150 and p[2] > 230)(frame.getpixel((x, y)))]
        self.assertTrue(pink and max(pink) > 640 * 0.85 and sum(pink) / len(pink) > 640 * 0.5)
        self.assertTrue(cyan and max(cyan) < 640 * 0.4)

    def test_random_colours_are_bright_and_saturated(self):
        rng = random.Random(7)
        for _ in range(200):
            red, green, blue = thumbnail.rgb(thumbnail.vivid_color(rng))
            self.assertEqual(max(red, green, blue), 255)            # full brightness: no browns or dark tones
            self.assertLessEqual(min(red, green, blue), 64)         # saturated: no greys or pastels

    @unittest.skipUnless(shutil.which('ffmpeg'), 'needs ffmpeg on PATH')
    def test_reel_joins_teasers_with_fades_between_them(self):
        import reel
        clips = []
        for n, colour in ((3, 'red'), (12, 'blue')):
            clips.append(self.folder / f'show {n}T.mp4')
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'color={colour}:s=320x180:r=24:d=2', '-f', 'lavfi',
                            '-i', 'sine=frequency=440:duration=2', '-c:v', 'libx264', '-c:a', 'aac', str(clips[-1])], check=True)
        (self.folder / 'show fullT.mp4').write_bytes(b'')
        self.assertEqual([p.name for p in reel.teasers_in(self.folder, 'show')], ['show 3T.mp4', 'show 12T.mp4'])
        self.assertEqual(reel.numbers('12, 3 5-7 9-8'), [12, 3, 5, 6, 7, 9, 8])
        target = self.folder / 'show reel.mp4'
        media.make_reel([clips[1], clips[0]], target, 0.5)                  # blue first, then red
        self.assertAlmostEqual(media.duration(target), 4.0, delta=0.2)
        frames = {}
        for t in (1.0, 2.0, 3.0):
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', str(t), '-i', str(target), '-frames:v', '1',
                            str(self.folder / 'f.png')], check=True)
            frames[t] = Image.open(self.folder / 'f.png').convert('RGB').getpixel((160, 90))
        self.assertGreater(frames[1.0][2], 150)                             # blue clip
        self.assertLess(max(frames[2.0]), 60)                               # black where one fades out and the next in
        self.assertGreater(frames[3.0][0], 150)                             # red clip

    @unittest.skipUnless(shutil.which('ffmpeg'), 'needs ffmpeg on PATH')
    def test_visualizer_strip_follows_the_sound_along_the_bottom(self):
        import visualizer
        self.assertEqual(visualizer.colour(0.0), visualizer.PALETTE[0])
        self.assertEqual(visualizer.colour(1 / 3), visualizer.PALETTE[1])
        self.assertEqual(visualizer.colour(2 / 3), visualizer.PALETTE[2])
        self.assertEqual(visualizer.colour(1.0), visualizer.PALETTE[0])             # the cycle closes
        clip = self.folder / 'tone.mp4'       # one second of silence, then a loud tone
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=gray:s=320x180:r=24:d=3', '-f', 'lavfi', '-i',
                        "aevalsrc='if(gt(t,1),0.6*sin(2*PI*440*t),0)':d=3", '-c:v', 'libx264', '-c:a', 'aac', str(clip)], check=True)
        strip = visualizer.render_strip(clip, self.folder / 'strip.mkv', 320, 180, Fraction(24), look=dict(size=16.7, style='bars'))
        self.assertEqual(strip[1:], (0, 150))
        self.assertAlmostEqual(media.duration(strip[0]), 3.0, delta=0.3)
        out = self.folder / 'lined.mp4'
        media.encode(clip, out, Fraction(24), None, 0.0, None, 0.0, total=72, strip=strip)

        def lit(seconds):
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', str(seconds), '-i', str(out), '-frames:v', '1',
                            str(self.folder / 'f.png')], check=True)
            frame = Image.open(self.folder / 'f.png').convert('RGB')
            upper = [frame.getpixel((x, y)) for y in range(153, 162) for x in range(320)]       # above the resting dots
            return frame.getpixel((160, 60)), sum(1 for p in upper if max(p) > 120), max(max(p) for p in upper)
        quiet, loud = lit(0.5), lit(2.5)
        self.assertTrue(all(abs(c - 128) < 30 for c in quiet[0]))                    # the clip's own picture above
        self.assertEqual(quiet[1], 0)                                               # silence: only dots at the bottom
        self.assertGreater(loud[1], 10)                                             # a bar rises with the tone
        self.assertGreater(loud[2], 150)                                            # bright cores

    def test_subtitle_words_groups_and_download_check(self):
        import io, hashlib, subtitles
        heard = dict(transcription=[dict(tokens=[
            dict(text='[_BEG_]', t_dtw=-1), dict(text=' Um', t_dtw=592), dict(text=',', t_dtw=648),
            dict(text=' Res', t_dtw=698), dict(text='ident', t_dtw=705), dict(text=' Evil', t_dtw=716), dict(text=' 2', t_dtw=742),
            dict(text='.', t_dtw=750), dict(text=' Dude', t_dtw=900)])])
        words = subtitles.words_from(heard)
        self.assertEqual([w['text'] for w in words], ['Um,', 'Resident', 'Evil', '2.', 'Dude'])
        self.assertEqual((words[0]['start'], words[0]['end']), (5.82, 6.88))          # lit from where it begins to the next word
        self.assertEqual([[w['text'] for w in g] for g in subtitles.groups_of(words)], [['Um,', 'Resident', 'Evil'], ['2.'], ['Dude']])
        self.assertEqual(subtitles.sound_of({'Laughter': 0.2, 'Giggle': 0.2, 'Speech': 0.9}), 'laughs')     # classes add up
        self.assertEqual(subtitles.sound_of({'Wail, moan': 0.32, 'Breathing': 0.4}), 'moans')
        self.assertIsNone(subtitles.sound_of({'Breathing': 0.3, 'Music': 0.8}))
        fonts = subtitles.write(words, self.folder / 'subs' / 'subs.ass', 1280, 720, lift=120, highlight='#fe4ec8',
                                sounds=[(12.0, 14.0, 'laughs')])
        text = (self.folder / 'subs' / 'subs.ass').read_text(encoding='utf-8')
        self.assertIn('{\\c&HC84EFE&}UM, {\\c&HFFFFFF&}RESIDENT', text)                # the spoken word in the title's pink
        self.assertIn(',145,1', text)                                                 # lifted above the visualizer strip
        self.assertIn('0:00:12.00,0:00:14.00,Front,,0,0,0,,{\\c&HFFD87F&}[LAUGHS]', text)
        self.assertTrue(any(fonts.iterdir()))
        # a sound is written once however often it is heard, and never shares the screen with words
        said = lambda *items: [dict(text=t, start=s, end=e) for t, s, e in items]
        spoken, sounds = subtitles.sounds_in(said(('Oh', 0, 1), ('*moans', 1, 2), ('moans*', 2, 3), ('no', 3, 4), ('no', 4, 5),
                                                  ('Moans,', 5, 6), ('moans.', 6, 7), ('[Door', 7, 8), ('slams]', 8, 9), ('***', 9, 10), ('she', 10, 11), ('moans', 11, 12)))
        self.assertEqual([w['text'] for w in spoken], ['Oh', 'no', 'no', '***', 'she', 'moans'])
        self.assertEqual(sounds, [(1, 3, 'moans'), (5, 7, 'moans'), (7, 9, 'door slams')])
        self.assertEqual(subtitles.once([(1, 2, 'moans'), (3, 4, 'moans'), (4, 5, 'sighs'), (5, 6, 'moans'), (12, 13, 'moans')], []),
                         [(1, 4, 'moans'), (4, 5, 'sighs'), (12, 13, 'moans')])
        subtitles.write(said(('oh', 0.2, 0.6), ('my', 0.6, 1.8), ('god', 3.5, 4.7)), self.folder / 'subs' / 'both.ass', 1280, 720,
                        sounds=[(1.0, 2.0, 'gasps'), (2.0, 3.0, 'gasps'), (4.0, 5.0, 'laughs')])
        rows = [line.split(',', 9) for line in (self.folder / 'subs' / 'both.ass').read_text(encoding='utf-8').splitlines() if line.startswith('Dialogue: 0')]
        self.assertEqual([(r[1][-5:], r[2][-5:], r[9]) for r in rows if '[' in r[9]], [('01.00', '03.00', '[GASPS]'), ('04.00', '05.00', '[LAUGHS]')])
        times = sorted((r[1], r[2]) for r in rows)
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(times, times[1:])), times)
        # placed by the client: a line at most 40% of the frame wide, centred 30% across, its bottom halfway down
        subtitles.write(words, self.folder / 'subs' / 'placed.ass', 1280, 720, lift=120, place=dict(x=0.3, y=0.5, width=0.4))
        self.assertIn(',2,128,640,360,1', (self.folder / 'subs' / 'placed.ass').read_text(encoding='utf-8'))
        self.assertEqual(subtitles.box(dict(x=0.0, y=2.0, width=0.1), 1280, 720)[:3], (0, 896, 0))      # kept on the frame
        self.assertEqual(subtitles.sample(720).height, 52 + 2 * 10)
        subtitles.write(words, self.folder / 'subs' / 'tinted.ass', 1280, 720, sounds=[(12.0, 14.0, 'laughs')],
                        colours=dict(text='#ffff00', spoken='#00ff00', outline='#0000ff', shadow='#ff0000', sounds='#ff00ff'))
        tinted = (self.folder / 'subs' / 'tinted.ass').read_text(encoding='utf-8')
        self.assertIn('Style: Back,', tinted)
        self.assertIn(',&H00FF0000,&H500000FF,', tinted)                              # blue outline, red shadow
        self.assertIn('{\\c&H00FF00&}UM, {\\c&H00FFFF&}RESIDENT', tinted)               # spoken green, the rest yellow
        self.assertIn('{\\c&HFF00FF&}[LAUGHS]', tinted)
        # a Text+ file gives the look: only what differs from Text+'s defaults is written in it
        import textplus
        saved = self.folder / 'look.setting'
        saved.write_text('{ Tools = ordered() { Text1 = TextPlus { Inputs = { Font = Input { Value = "Impact", }, '
                         'Style = Input { Value = "Regular", }, Red1 = Input { Value = 1, }, Green1 = Input { Value = 0.5, }, '
                         'Blue1 = Input { Value = 0, }, Enabled2 = Input { Value = 1, }, Red2 = Input { Value = 0, }, '
                         'Thickness2 = Input { Value = 0.1, }, }, }, } }', encoding='utf-8')
        look = textplus.read(saved)
        self.assertEqual(look, dict(font='Impact', style='Regular', fill='#ff8000', outline='#000000', thickness=0.1, shadow=None))
        subtitles.write(words, self.folder / 'subs' / 'styled.ass', 1280, 720, look=look)
        styled = (self.folder / 'subs' / 'styled.ass').read_text(encoding='utf-8')
        self.assertIn('Style: Front,Impact,', styled)
        self.assertNotIn('Style: Back', styled)
        self.assertIn('{\\c&H0080FF&}RESIDENT', styled)                               # words not being spoken take the fill
        with self.assertRaises(ValueError):
            (self.folder / 'none.setting').write_text('{ Tools = {} }')
            textplus.read(self.folder / 'none.setting')
        # a download is resumed from its partial file and kept only when the whole file matches the pinned hash
        payload = b'speech' * 1000
        part = dict(name='x.bin', size=len(payload), url='https://example.invalid/x.bin', sha256=hashlib.sha256(payload).hexdigest())
        target = self.folder / 'speech' / 'x.bin'
        target.parent.mkdir(exist_ok=True)
        (target.parent / 'x.bin.part').write_bytes(payload[:2500])
        asked = []

        def opener(request):
            asked.append(request.headers.get('Range'))
            reply = io.BytesIO(payload[2500:])
            reply.status = 206
            reply.__enter__, reply.__exit__ = lambda: reply, lambda *a: None
            return reply
        subtitles.fetch(part, target, opener=opener)
        self.assertEqual((asked, target.read_bytes()), (['bytes=2500-'], payload))
        (target.parent / 'y.bin.part').write_bytes(b'wrong')
        with self.assertRaises(ValueError):
            subtitles.fetch(dict(part, name='y.bin', size=5), target.parent / 'y.bin', opener=opener)
        self.assertFalse((target.parent / 'y.bin').exists())

    def test_colours_filter_and_character(self):
        person = self.folder / 'person.png'
        cutout = Image.new('RGBA', (200, 400), (0, 0, 0, 0))
        cutout.paste((250, 200, 0, 255), (0, 0, 100, 400))          # left half yellow, right half transparent
        cutout.save(person)
        layout = thumbnail.for_job(thumbnail.layout_with(None, filter=dict(color='#ff0000', strength=0.5)),
                                   dict(title_color='#00ff40'))
        frame, boxes = thumbnail.compose(self.background, 'Good girl', 'TEASER: 3', 640, 360, layout, character=person)
        green = [x for y in range(0, 180, 3) for x in range(0, 640, 3)
                 if (lambda p: p[1] > 200 and p[0] < 90 and p[2] < 120)(frame.getpixel((x, y)))]
        self.assertTrue(green and max(green) < 640 * 0.55)
        self.assertTrue(all(abs(a - b) <= 2 for a, b in zip(frame.getpixel((5, 355)), (138, 15, 45))))   # halfway to red
        left, top, right, bottom = boxes['character']
        self.assertGreater(bottom, 360)                                           # bleeds off the bottom edge
        self.assertEqual(frame.getpixel((left + 5, 300))[:2], (250, 200))
        flipped, boxes = thumbnail.compose(self.background, '', '', 640, 360, thumbnail.mirrored(None), character=person)
        left, top, right, bottom = boxes['character']
        self.assertLess(right, 640 * 0.5)
        self.assertEqual(flipped.getpixel((right - 5, 300)), (250, 200, 0))       # the picture is mirrored too

    def test_logo_and_extra_text_are_placed_and_can_be_hidden(self):
        logo = self.folder / 'logo.png'
        Image.new('RGBA', (200, 100), (255, 200, 0, 255)).save(logo)
        layout = thumbnail.layout_with(text=dict(value='GEMINI', x=0.2, y=0.85), logo=dict(x=0.8, y=0.8, angle=10))
        frame, boxes = thumbnail.compose(self.background, 'Hello', 'TEASER: 1', 640, 360, layout, logo)
        self.assertEqual(set(boxes), {'title', 'label', 'logo', 'text'})
        left, top, right, bottom = boxes['text']
        self.assertAlmostEqual((left + right) / 2 / 640, 0.2, delta=0.01)
        self.assertEqual(frame.getpixel((round(0.8 * 640), round(0.8 * 360))), (255, 200, 0))   # logo centred there
        hidden = thumbnail.layout_with(layout, logo=dict(visible=False))
        self.assertNotIn('logo', thumbnail.compose(self.background, 'Hello', '', 640, 360, hidden, logo)[1])

    def test_text_stays_above_the_visualizer_strip(self):
        layout = thumbnail.layout_with(text=dict(value='PUBLIC', x=0.2, y=0.95))
        free = thumbnail.compose(self.background, 'Title', '', 640, 360, layout)[1]['text']
        lifted = thumbnail.compose(self.background, 'Title', '', 640, 360, layout, clear=(0, 300, 640, 60))[1]['text']
        self.assertGreater(free[3], 300)
        self.assertLessEqual(lifted[3], 300 + (lifted[3] - lifted[1]) * 0.35)          # moved up, clear of the strip
        self.assertEqual(lifted[0], free[0])
        side = thumbnail.layout_with(text=dict(value='PUBLIC', x=0.97, y=0.5))
        pushed = thumbnail.compose(self.background, '', '', 640, 360, side, clear=(560, 0, 80, 360))[1]['text']
        self.assertLessEqual(pushed[2], 560 + (pushed[2] - pushed[0]) * 0.35)        # kept left of a right-edge visualizer

    @unittest.skipUnless(shutil.which('ffmpeg'), 'needs ffmpeg on PATH')
    def test_visualizer_on_a_side_edge_is_see_through_with_base_to_peak_colours(self):
        import visualizer
        look = dict(style='thin', edge='right', size=20, background='clear', mode='base', glow=False,
                    colours=['#ff0000', '#0000ff'])
        self.assertEqual(visualizer.area(320, 180, look), (256, 0, 64, 180))
        frame = visualizer.placed(visualizer.frame_of([1.0] * 12, 0.0, 180, 64, visualizer.look_of(look)), 'right')
        self.assertEqual(frame.size, (64, 180))
        bar = [frame.getpixel((x, 97)) for x in range(64)]          # across one bar
        lit = [p for p in bar if p[3] > 200]
        self.assertGreater(lit[-1][0], lit[-1][2])                                   # red at the base (the right edge)
        self.assertGreater(lit[0][2], lit[0][0])                                     # blue at the peak, towards the middle
        self.assertTrue(any(frame.getpixel((x, y))[3] == 0 for x in range(64) for y in range(180)))   # see-through between
        clip = self.folder / 'tone2.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=gray:s=320x180:r=24:d=2', '-f', 'lavfi', '-i',
                        'sine=frequency=440:duration=2', '-c:v', 'libx264', '-c:a', 'aac', str(clip)], check=True)
        strip = visualizer.render_strip(clip, self.folder / 'side.mkv', 320, 180, Fraction(24), look=look)
        out = self.folder / 'side.mp4'
        media.encode(clip, out, Fraction(24), None, 0.0, None, 0.0, total=48, strip=strip)
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', '1', '-i', str(out), '-frames:v', '1', str(self.folder / 's.png')], check=True)
        shot = Image.open(self.folder / 's.png').convert('RGB')
        self.assertTrue(all(abs(c - 128) < 30 for c in shot.getpixel((100, 90))))     # the clip untouched away from the edge
        edge = [shot.getpixel((x, y)) for x in range(260, 320) for y in range(0, 180, 3)]
        self.assertTrue(any(abs(p[0] - 128) < 20 and abs(p[2] - 128) < 20 for p in edge))   # grey shows through the gaps
        self.assertTrue(any(p[0] > 180 and p[2] < 120 for p in edge))                 # and red bars sit on it

    def test_extra_text_takes_ten_lines_and_stays_in_frame(self):
        def text_box(value, kind='text'):
            layout = thumbnail.layout_with(**{kind: dict(value=value, x=0.2, y=0.95)})
            return thumbnail.compose(self.background, '', '', 640, 360, layout)[1][kind]
        one, three = text_box('GEMINI'), text_box('DOMI\nGEMINI\nANAL')
        ten, eleven = text_box('\n'.join(['WORD'] * 10)), text_box('\n'.join(['WORD'] * 11))
        self.assertGreater(three[3] - three[1], 2.5 * (one[3] - one[1]) * 0.8)    # three stacked lines
        self.assertEqual(ten, eleven)                                             # an eleventh line is ignored
        self.assertLessEqual(three[3], 360 + (three[3] - three[1]) * 0.2)        # nudged up into the frame
        self.assertLess(ten[3] - ten[1], 360 * 1.15)                             # ten lines shrink to fit
        self.assertEqual(text_box('DOMI\nGEMINI\nANAL', 'text2'), three)        # the second text works the same

    @unittest.skipUnless(shutil.which('ffmpeg'), 'needs ffmpeg on PATH')
    def test_teaser_opens_on_thumbnail_then_shows_the_clip(self):
        full = self.folder / 'full.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=24:d=4',
                        '-f', 'lavfi', '-i', 'sine=d=4', '-c:v', 'libx264', '-c:a', 'aac', '-shortest', str(full)], check=True)
        thumb = self.folder / 'thumb.png'
        thumbnail.render(self.background, 'Hello', 'TEASER: 1', 320, 180).save(thumb)
        teaser = self.folder / 'teaser.mp4'
        media.make_teaser(full, teaser, 48, Fraction(24), 0.5, thumb, 1.0)

        def frame(path, n):
            return subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:v:0', '-vf',
                                   f'select=eq(n\\,{n}),scale=16:9,format=gray', '-frames:v', '1', '-f', 'rawvideo', '-'],
                                  capture_output=True).stdout
        picture = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(thumb), '-vf', 'scale=16:9,format=gray', '-f',
                                  'rawvideo', '-'], capture_output=True).stdout
        diff = lambda a, b: sum(abs(x - y) for x, y in zip(a, b)) / len(a)
        self.assertLess(diff(frame(teaser, 0), picture), 8)       # 1 s of thumbnail…
        self.assertLess(diff(frame(teaser, 23), picture), 8)
        self.assertLess(diff(frame(teaser, 26), frame(full, 26)), 8)   # …then the clip itself
        streams = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_name:stream_disposition=attached_pic',
                                  '-of', 'csv=p=0', str(teaser)], capture_output=True, text=True).stdout.split()
        self.assertIn('mjpeg,1', streams)                             # and it is the cover image


    @unittest.skipUnless(shutil.which('ffmpeg'), 'needs ffmpeg on PATH')
    def test_full_clip_with_thumbnail_fades_only_at_its_end(self):
        clip = self.folder / 'no count.mkv'                    # Matroska keeps no frame count in its header
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=white:s=320x180:r=24:d=6',
                        '-c:v', 'libx264', str(clip)], check=True)
        self.assertEqual(media.frame_count(clip), 144)
        thumb = self.folder / 'thumb dark.png'
        Image.new('RGB', (320, 180), (0, 0, 0)).save(thumb)
        media.finish_full(clip, None, Fraction(24), 1.0, thumb, 1.0)

        def luma(at):
            raw = subprocess.run(['ffmpeg', '-v', 'error', '-ss', str(at), '-i', str(clip), '-map', '0:v:0', '-frames:v', '1',
                                  '-vf', 'scale=8:8,format=gray', '-f', 'rawvideo', '-'], capture_output=True).stdout
            return sum(raw) / len(raw)
        self.assertLess(luma(0.5), 30)          # the (black) thumbnail
        self.assertGreater(luma(3.0), 200)      # the clip itself, not faded
        self.assertLess(luma(5.95), 60)         # fading out at the very end

    @unittest.skipUnless(shutil.which('ffmpeg'), 'needs ffmpeg on PATH')
    def test_start_sound_plays_over_the_opening_without_changing_the_length(self):
        make = lambda *args: subprocess.run(['ffmpeg', '-v', 'error', '-y', *map(str, args)], check=True)
        intro, loud, silent = (self.folder / name for name in ('intro.wav', 'loud.mp4', 'silent.mp4'))
        picture = ('-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=24:d=4')
        make('-f', 'lavfi', '-i', 'sine=3000:d=1', intro)
        make(*picture, '-f', 'lavfi', '-i', 'sine=300:d=4', '-c:v', 'libx264', '-c:a', 'aac', loud)
        make(*picture, '-c:v', 'libx264', silent)
        thumb = self.folder / 'thumb start.png'
        Image.new('RGB', (320, 180)).save(thumb)

        def level(path, pitch, at):
            heard = subprocess.run(['ffmpeg', '-v', 'info', '-ss', str(at), '-t', '0.5', '-i', str(path), '-af',
                                    f'bandpass=f={pitch}:w=100,bandpass=f={pitch}:w=100,volumedetect', '-vn', '-f', 'null', '-'],
                                   capture_output=True, text=True).stderr
            return float(heard.split('mean_volume:')[1].split()[0])
        before = media.run([media.tool('ffmpeg'), '-v', 'error', '-i', str(loud), '-map', '0:v:0', '-f', 'md5', '-'], timeout=60).stdout
        own = level(loud, 300, 0.2)
        teaser = self.folder / 'start teaser.mp4'
        media.make_teaser(loud, teaser, 48, Fraction(24), 0.5, thumb, 1.0, intro=intro)
        media.finish_full(loud, 96, Fraction(24), intro=intro)
        media.finish_full(silent, 96, Fraction(24), 0.5, thumb, 1.0, intro=intro)
        for clip, frames in ((teaser, 48), (loud, 96), (silent, 96)):
            self.assertEqual(media.frame_count(clip), frames)
            self.assertLess(abs(media.duration(clip) - frames / 24), 0.1)
            self.assertGreater(level(clip, 3000, 0.2), -35)                     # heard at the start
        self.assertLess(level(loud, 3000, 2.0), level(loud, 3000, 0.2) - 20)    # and over once it has played
        self.assertLess(abs(level(loud, 300, 0.2) - own), 1.5)                  # the clip's own sound is as loud as before
        after = media.run([media.tool('ffmpeg'), '-v', 'error', '-i', str(loud), '-map', '0:v:0', '-f', 'md5', '-'], timeout=60).stdout
        self.assertEqual(before, after)                                         # only the sound was encoded again

if __name__ == '__main__':
    unittest.main()
