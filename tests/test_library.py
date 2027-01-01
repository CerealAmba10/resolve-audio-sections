import os
import random
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import library

NOW = datetime(2026, 10, 17, 12, 0)


def clip(n):
    return {'fp': f'fp{n}', 'name': f'SFW {n}.mp4', 'folder': ''}


class PickTests(unittest.TestCase):
    def test_rules(self):
        clips = [clip(n) for n in range(1, 11)]
        used = {'fp1': NOW - timedelta(days=90), 'fp2': NOW - timedelta(days=60), 'fp3': NOW - timedelta(days=30),
                'fp4': NOW - timedelta(days=3), 'fp5': NOW - timedelta(days=120)}
        chosen = library.pick(clips, used, 8, NOW, recent_days=14, window=1)
        names = [c['fp'] for c, _ in chosen]
        self.assertEqual(names[:5], ['fp6', 'fp7', 'fp8', 'fp9', 'fp10'])  # 1. never posted first, oldest first
        self.assertEqual(names[5:], ['fp5', 'fp1', 'fp2'])  # 2. then longest-rested first
        self.assertNotIn('fp4', names)  # 4. nothing used in the last 14 days
        self.assertEqual(chosen[0][1], 'never posted')
        self.assertEqual(chosen[5][1], 'last used 120 days ago')

    def test_variance_stays_near_the_oldest_and_quantity_caps(self):
        clips = [clip(n) for n in range(1, 21)]
        used = {c['fp']: NOW - timedelta(days=200 - i) for i, c in enumerate(clips)}
        firsts = {library.pick(clips, used, 1, NOW, window=5, rng=random.Random(seed))[0][0]['fp'] for seed in range(50)}
        self.assertEqual(firsts, {'fp1', 'fp2', 'fp3', 'fp4', 'fp5'})  # 3. variety, but only among the oldest
        self.assertEqual(len(library.pick(clips, used, 7, NOW)), 7)  # 5. quantity
        self.assertEqual(len(library.pick(clips, {k: NOW for k in used}, 7, NOW)), 0)  # all recent: nothing


class FolderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name, 'clips')
        self.folder.mkdir()
        self.db = library.connect(Path(self.temp.name, 'data'))
        for i, name in enumerate(['b.mp4', 'SFW 2.mp4', 'a.MOV', 'notes.txt']):
            (self.folder / name).write_bytes(name.encode() * 100)
            os.utime(self.folder / name, (1000 + i, 1000 + i))

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def test_rename_keeps_numbers_and_history(self):
        self.assertEqual(library.scan(self.db, self.folder), 3)
        library.record_post(self.db, 'Fansly', name='b.mp4', at='2026-10-01 12:00')
        plan = library.rename_plan(self.folder, 'SFW')
        self.assertEqual(plan, [('b.mp4', 'SFW 3.mp4'), ('a.MOV', 'SFW 4.mov')])  # oldest first, after SFW 2
        library.apply_renames(self.db, self.folder, plan)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ['SFW 2.mp4', 'SFW 3.mp4', 'SFW 4.mov', 'notes.txt'])
        row = self.db.execute("SELECT COUNT(*) n FROM posts p JOIN clips c ON c.fp=p.fp WHERE c.name='SFW 3.mp4'").fetchone()
        self.assertEqual(row['n'], 1)  # history follows the file through the rename
        with self.assertRaises(ValueError):
            library.rename_plan(self.folder, 'bad/name')

    def test_batch_folder_copies_and_reserves(self):
        library.scan(self.db, self.folder)
        clips = [dict(r) for r in self.db.execute('SELECT * FROM clips')]
        chosen = library.pick(clips, library.last_used(self.db), 2, NOW)
        batch, target = library.make_batch(self.db, self.folder, chosen, NOW)
        self.assertEqual(target.name, 'October 2026')  # 6. month + year subfolder
        self.assertEqual(len(list(target.iterdir())), 2)
        self.assertEqual(library.make_batch(self.db, self.folder, chosen[:1], NOW)[1].name, 'October 2026 (2)')
        later = library.pick(clips, library.last_used(self.db), 3, NOW + timedelta(days=1))
        self.assertEqual(len(later), 1)  # batched clips count as recently used
        self.assertTrue(library.record_post(self.db, 'RedGifs', name=chosen[0][0]['name']))
        self.assertFalse(library.record_post(self.db, 'RedGifs', name='unknown.mp4'))

    def test_name_dates(self):
        cases = {'clip 2026-10-05 take 7': datetime(2026, 10, 5), 'IMG_20261005_0012': datetime(2026, 10, 5),
                 'stream 10-05-26 part3': datetime(2026, 10, 5), '25.12.2025 night 4': datetime(2025, 12, 25),
                 'SFW 12': None, 'IRL 1422922786464071841': None}
        for stem, date in cases.items():
            self.assertEqual(library.name_date(stem)[0], date, stem)

    def test_pattern_rename_numbers_alphabetically(self):
        for name in list(self.folder.iterdir()):
            name.unlink()
        names = ['take 7 2026-10-05.mp4', 'IRL 1422922786464071841.mp4', 'clip 10.mp4', 'Clip 2.mp4', 'loose.mp4']
        for i, name in enumerate(names):
            (self.folder / name).write_bytes(name.encode())
            os.utime(self.folder / name, (1000 + i, 1000 + i))
        plan, _ = library.template_plan(self.folder, 'SFW {N:3} {DATE}')
        stamp = lambda i: datetime.fromtimestamp(1000 + i).strftime('%m-%d-%y')  # no date in the name: modified date
        self.assertEqual(dict(plan), {'Clip 2.mp4': f'SFW 001 {stamp(3)}.mp4',  # "clip 2" before "clip 10", case ignored
                                      'clip 10.mp4': f'SFW 002 {stamp(2)}.mp4',
                                      'IRL 1422922786464071841.mp4': f'SFW 003 {stamp(1)}.mp4',
                                      'loose.mp4': f'SFW 004 {stamp(4)}.mp4',
                                      'take 7 2026-10-05.mp4': 'SFW 005 10-05-26.mp4'})
        library.apply_renames(self.db, self.folder, plan)
        self.assertEqual(library.template_plan(self.folder, 'SFW {N:3} {DATE}')[0], [])  # running it again changes nothing
        self.assertEqual(sorted(p.name for p in self.folder.iterdir())[0], 'SFW 001 ' + stamp(3) + '.mp4')
        with self.assertRaises(ValueError):
            library.template_plan(self.folder, 'Only {DATE}')  # every name would clash

    def test_sort_into_year_and_month_folders(self):
        for name in list(self.folder.iterdir()):
            name.unlink()
        old = self.folder / 'loose'
        old.mkdir()
        (old / 'take 2025-03-14.mp4').write_bytes(b'a')
        (self.folder / 'IMG_20261003_7.mp4').write_bytes(b'b')
        undated = self.folder / 'undated.mp4'
        undated.write_bytes(b'c')
        os.utime(undated, (datetime(2024, 12, 31, 12).timestamp(),) * 2)
        library.scan(self.db, self.folder)
        library.record_post(self.db, 'Fansly', name='undated.mp4', at='2026-01-01 12:00')
        batch, target = library.make_batch(self.db, self.folder, [(dict(self.db.execute(
            "SELECT * FROM clips WHERE name='IMG_20261003_7.mp4'").fetchone()), '')], NOW)
        plan = library.sort_plan(self.folder, library.batch_dirs(self.db, self.folder))
        self.assertEqual(sorted(plan), [('IMG_20261003_7.mp4', '2026/10 October/IMG_20261003_7.mp4'),
                                        ('loose/take 2025-03-14.mp4', '2025/03 March/take 2025-03-14.mp4'),
                                        ('undated.mp4', '2024/12 December/undated.mp4')])  # batch copy left alone
        self.assertEqual(library.apply_renames(self.db, self.folder, plan), 3)
        self.assertFalse(old.exists())  # emptied folder tidied away
        self.assertTrue((target / 'IMG_20261003_7.mp4').exists())
        row = self.db.execute("SELECT COUNT(*) n FROM posts p JOIN clips c ON c.fp=p.fp "
                              "WHERE c.name='2024/12 December/undated.mp4'").fetchone()
        self.assertEqual(row['n'], 1)  # history follows the move
        self.assertEqual(library.sort_plan(self.folder, library.batch_dirs(self.db, self.folder)), [])

    def test_autosort_only_when_switched_on(self):
        for name in list(self.folder.iterdir()):
            name.unlink()
        (self.folder / 'new 2026-02-01.mp4').write_bytes(b'x')
        library.sync(self.db, self.folder)
        self.assertTrue((self.folder / 'new 2026-02-01.mp4').exists())  # off by default
        self.db.execute('UPDATE folders SET autosort=1')
        library.sync(self.db, self.folder)
        self.assertTrue((self.folder / '2026' / '02 February' / 'new 2026-02-01.mp4').exists())

    def test_site_post_numbers_add_up_per_clip(self):
        library.link_post(self.db, 'Fansly', '900', 'clipA')  # linked when posted, numbers arrive later
        library.record_site_posts(self.db, 'Fansly', [{'id': '900', 'created': '2026-10-01 12:00',
                                                       'counters': {'likeCount': 5, 'tipAmount': 200, 'note': 'x'}}], NOW)
        library.record_site_posts(self.db, 'Fansly', [{'id': '901', 'counters': {'likeCount': 3}}], NOW)
        library.link_post(self.db, 'Fansly', '901', 'clipA')  # or numbers first, link after
        library.record_site_posts(self.db, 'Fansly', [{'id': '900', 'counters': {'likeCount': 7, 'tipAmount': 200}}],
                                  NOW + timedelta(hours=2))  # same day: the reading is replaced, not added
        totals, posts = library.clip_totals(self.db, 'clipA')
        self.assertEqual(totals, {'likeCount': 10, 'tipAmount': 200})
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[0]['created'], '2026-10-01 12:00')  # kept when a later reading lacks it
        self.assertEqual(posts[0]['url'], 'https://fansly.com/post/900')  # each post's link is kept with its clip
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM site_post_days').fetchone()[0], 2)

    def fill(self, names):
        for name in list(self.folder.iterdir()):
            name.unlink()
        for i, name in enumerate(names):
            (self.folder / name).write_bytes(name.encode())
            os.utime(self.folder / name, (1000 + i, 1000 + i))

    def test_cleanup_downloads_and_teasers(self):
        self.fill(['IRL 1422922786464071841.mp4', 'IRL teaser 1422922786464071842.mp4', 'IRL 1422922786464079999.mp4',
                   'IRL Teaser_1422922786464080000.mp4', 'Beach 12.mp4', 'Beach 12T.mp4', 'IMG_20261005T1200.mp4'])
        plan = library.cleanup_plan(self.folder)
        self.assertEqual(dict(plan), {'IRL 1422922786464071841.mp4': 'IRL.mp4',
                                      'IRL teaser 1422922786464071842.mp4': 'IRL teaser.mp4',  # nearest ID = same post
                                      'IRL 1422922786464079999.mp4': 'IRL (2).mp4',
                                      'IRL Teaser_1422922786464080000.mp4': 'IRL (2) teaser.mp4'})
        library.apply_renames(self.db, self.folder, plan)
        parent = {r['name']: r['parent'] for r in self.db.execute('SELECT name, parent FROM clips')}
        fp = {r['name']: r['fp'] for r in self.db.execute('SELECT name, fp FROM clips')}
        self.assertEqual({n: p for n, p in parent.items() if p}, {'IRL teaser.mp4': fp['IRL.mp4'],
                         'IRL (2) teaser.mp4': fp['IRL (2).mp4'], 'Beach 12T.mp4': fp['Beach 12.mp4']})
        self.assertIsNone(parent['IMG_20261005T1200.mp4'])  # a timestamp's T is not a teaser
        plan, _ = library.template_plan(self.folder, 'SFW {N}')
        self.assertEqual(dict(plan), {'Beach 12.mp4': 'SFW 1.mp4', 'Beach 12T.mp4': 'SFW 1T.mp4',
                                      'IMG_20261005T1200.mp4': 'SFW 2.mp4', 'IRL.mp4': 'SFW 3.mp4',
                                      'IRL teaser.mp4': 'SFW 3T.mp4', 'IRL (2).mp4': 'SFW 4.mp4',
                                      'IRL (2) teaser.mp4': 'SFW 4T.mp4'})  # teasers take their clip's number + T
        library.apply_renames(self.db, self.folder, plan)
        self.assertEqual(self.db.execute("SELECT parent FROM clips WHERE name='SFW 4T.mp4'").fetchone()[0],
                         self.db.execute("SELECT fp FROM clips WHERE name='SFW 4.mp4'").fetchone()[0])

    def test_short_same_name_video_is_the_teaser(self):
        self.fill(['Gym 1422922786464071841.mp4', 'Gym 1422922786464071900.mp4', 'Solo 1422922786464075000.mp4'])
        seconds = {'Gym 1422922786464071841': 95, 'Gym 1422922786464071900': 20, 'Solo 1422922786464075000': 12}
        plan = library.cleanup_plan(self.folder, length=lambda p: seconds[p.stem])
        self.assertEqual(dict(plan), {'Gym 1422922786464071841.mp4': 'Gym.mp4', 'Gym 1422922786464071900.mp4': 'Gym teaser.mp4',
                                      'Solo 1422922786464075000.mp4': 'Solo.mp4'})  # short but alone: a clip
        self.assertEqual(dict(library.cleanup_plan(self.folder))['Gym 1422922786464071900.mp4'], 'Gym (2).mp4')  # no lengths

    def test_t_token_marks_teasers_by_pair_or_length(self):
        self.fill(['Gym.mp4', 'Gym (2).mp4', 'Run.mp4', 'Run teaser.mp4', 'Short.mp4', 'Long teaser.mp4'])
        seconds = {'Gym': 95, 'Gym (2)': 20, 'Run': 80, 'Run teaser': 15, 'Short': 9, 'Long teaser': 120}
        plan, _ = library.template_plan(self.folder, 'SFW {N}{T}', length=lambda p: seconds[p.stem])
        self.assertEqual(dict(plan), {'Gym.mp4': 'SFW 1.mp4', 'Gym (2).mp4': 'SFW 1T.mp4',  # same name, 20s: its teaser
                                      'Long teaser.mp4': 'SFW 2.mp4',  # 2 minutes: never a teaser
                                      'Run.mp4': 'SFW 3.mp4', 'Run teaser.mp4': 'SFW 3T.mp4',
                                      'Short.mp4': 'SFW 4T.mp4'})  # under 50 seconds, on its own
        library.apply_renames(self.db, self.folder, plan)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM clips WHERE parent IS NOT NULL").fetchone()[0], 2)  # 4T has no clip
        self.assertEqual(library.template_plan(self.folder, 'SFW {N} {T}', length=lambda p: 30),
                         library.template_plan(self.folder, 'SFW {N}{T}', length=lambda p: 30))  # the T sticks to the number

    def test_t_token_without_number_adds_one_and_left_out_files_keep_their_names(self):
        self.fill(['Run.mp4', 'Run teaser.mp4', 'Walk.mp4'])
        (self.folder / 'sub').mkdir()
        (self.folder / 'sub' / 'Old.mp4').write_bytes(b'old')
        os.utime(self.folder / 'sub' / 'Old.mp4', (2000, 2000))
        plan, _ = library.template_plan(self.folder, 'VRVod10 {T}', [self.folder / 'sub'])
        self.assertEqual(dict(plan), {'Run.mp4': 'VRVod10 1.mp4', 'Run teaser.mp4': 'VRVod10 1T.mp4', 'Walk.mp4': 'VRVod10 2.mp4'})
        out = library.left_out(self.folder, ['Run.mp4', 'gone.mp4'])
        self.assertEqual(out, {'Run.mp4', 'Run teaser.mp4'})  # its teaser stays with it
        plan, _ = library.template_plan(self.folder, 'VRVod10 {T}', out=out)
        self.assertEqual(dict(plan), {'sub/Old.mp4': 'sub/VRVod10 1.mp4', 'Walk.mp4': 'VRVod10 2.mp4'})
        (self.folder / 'Run.mp4').rename(self.folder / 'Walk 1.mp4')
        plan, _ = library.template_plan(self.folder, 'Walk {N}', [self.folder / 'sub'], out={'Walk 1.mp4', 'Run teaser.mp4'})
        self.assertEqual(plan, [('Walk.mp4', 'Walk 2.mp4')])  # 1 belongs to a file left out
        self.assertEqual(library.rename_plan(self.folder, 'Walk', [self.folder / 'sub'], {'Walk 1.mp4', 'Run teaser.mp4'}), plan)

    def test_t_token_after_a_name_still_reads_as_a_teaser(self):
        self.fill(['Gym.mp4', 'Gym teaser.mp4'])
        plan, _ = library.template_plan(self.folder, 'SFW {DATE} {N} {T}')
        self.assertTrue(dict(plan)['Gym teaser.mp4'].endswith(' 1T.mp4'))
        plan, _ = library.template_plan(self.folder, '{NAME} {T}')
        self.assertEqual(dict(plan), {'Gym teaser.mp4': 'Gym teaser T.mp4'})

    def test_move_into_named_folder_takes_teasers(self):
        self.fill(['a.mp4', 'a teaser.mp4', 'b.mp4', 'c.mp4'])
        library.scan(self.db, self.folder)
        clips = [dict(r) for r in self.db.execute('SELECT * FROM clips WHERE parent IS NULL ORDER BY mtime')]
        used = {clips[0]['fp']: NOW - timedelta(days=1)}
        self.assertEqual([c['name'] for c, _ in library.choose(clips, used, 2, NOW, 'name-desc')], ['c.mp4', 'b.mp4'])
        self.assertEqual([c['name'] for c, _ in library.choose(clips, used, 3, NOW, 'oldest')], ['a.mp4', 'b.mp4', 'c.mp4'])
        self.assertEqual(library.choose(clips, used, 1, NOW, 'oldest')[0][1], 'last used 1 days ago')
        library.make_batch(self.db, self.folder, library.choose(clips, used, 1, NOW, 'name'), NOW, 'oct', move=True)
        self.assertEqual(sorted(p.name for p in (self.folder / 'oct').iterdir()), ['a teaser.mp4', 'a.mp4'])
        self.assertEqual(sorted(r['name'] for r in self.db.execute('SELECT name FROM clips WHERE missing=0')),
                         ['b.mp4', 'c.mp4', 'oct/a teaser.mp4', 'oct/a.mp4'])  # still in the library
        library.make_batch(self.db, self.folder, [(c, '') for c in clips[1:2]], NOW, 'oct', move=True)  # adds to "oct"
        self.assertTrue((self.folder / 'oct' / 'b.mp4').exists())
        self.db.execute('UPDATE folders SET autosort=1')
        library.sync(self.db, self.folder)
        self.assertTrue((self.folder / 'oct' / 'a.mp4').exists())  # sorting leaves the moved folder alone

    def test_monthly_manual_rotation(self):
        for n in range(40):
            (self.folder / f'v{n}.mp4').write_bytes(f'video {n}'.encode())
            (self.folder / f'v{n} teaser.mp4').write_bytes(f'teaser {n}'.encode())
        library.scan(self.db, self.folder)
        folder = str(self.folder.resolve())
        library.record_post(self.db, 'TikTok', name='v0.mp4')  # posted elsewhere: still fresh for Instagram
        pool = library.rotation(self.db, folder, 'Instagram', NOW)
        self.assertEqual(len(pool), 30)
        self.assertEqual({(p['name'][0], p['teaser']) for p in pool},  # only clips with a teaser, each with it
                         {('v', p['name'][:-4] + ' teaser.mp4') for p in pool})
        self.assertEqual(library.rotation(self.db, folder, 'Instagram', NOW), pool)  # same pool all month
        library.mark_uploaded(self.db, [pool[0]['id'], pool[1]['id']], NOW)
        library.mark_uploaded(self.db, [pool[0]['id']], NOW)  # twice: logged once
        posts = self.db.execute("SELECT * FROM posts WHERE platform='Instagram'").fetchall()
        self.assertEqual([(p['fp'], p['at'][:7]) for p in posts], [(pool[0]['fp'], '2026-10'), (pool[1]['fp'], '2026-10')])
        library.unmark_uploaded(self.db, [pool[1]['id']])
        library.refresh_rotation(self.db, folder, 'Instagram', NOW)
        fresh = library.rotation(self.db, folder, 'Instagram', NOW)
        self.assertEqual(fresh[0]['fp'], pool[0]['fp'])  # the uploaded one stays, greyed out
        self.assertEqual((len(fresh), sum(1 for p in fresh if p['uploaded'])), (31, 1))
        self.assertEqual(len({p['fp'] for p in fresh}), 31)
        self.assertNotEqual({p['fp'] for p in library.rotation(self.db, folder, 'Instagram', NOW + timedelta(days=31))},
                            set())  # next month: a new pool
        self.assertEqual(len(library.rotation(self.db, folder, 'TikTok', NOW)), 30)  # each site has its own
        self.db.execute("UPDATE rotation SET fp='gone' WHERE platform='Reddit'")
        library.rotation(self.db, folder, 'Reddit', NOW)
        self.db.execute("UPDATE rotation SET fp='gone' WHERE platform='Reddit'")  # clips no longer in the library
        self.assertEqual(len(library.rotation(self.db, folder, 'Reddit', NOW)), 30)  # a blank pool is picked again
        (self.folder / 'still.png').write_bytes(b'image')
        library.scan(self.db, self.folder)
        library.refresh_rotation(self.db, folder, 'Reddit', NOW, size=100, force=True)  # force takes any file
        self.assertIn('still.png', [p['name'] for p in library.rotation(self.db, folder, 'Reddit', NOW)])
        other = Path(self.temp.name, 'other')
        other.mkdir()
        (other / 'o.mp4').write_bytes(b'other folder')
        (other / 'o teaser.mp4').write_bytes(b'other teaser')
        library.scan(self.db, other)
        self.assertEqual(library.rotation(self.db, str(other.resolve()), 'TikTok', NOW)[0]['fp'],
                         library.rotation(self.db, folder, 'TikTok', NOW)[0]['fp'])  # same pool from any folder
        library.refresh_rotation(self.db, str(other.resolve()), 'TikTok', NOW)  # a new rotation picks from the open one
        self.assertEqual([Path(p['name']).name for p in library.rotation(self.db, folder, 'TikTok', NOW)], ['o.mp4'])

    def test_uploaded_clips_are_never_picked_for_that_site_again(self):
        self.fill([f'v{n}{t}.mp4' for n in range(40) for t in ('', ' teaser')])
        library.scan(self.db, self.folder)
        folder = str(self.folder.resolve())
        october = library.rotation(self.db, folder, 'Instagram', NOW)
        library.mark_uploaded(self.db, [p['id'] for p in october], NOW)
        done = {p['fp'] for p in october}
        (self.folder / october[0]['name']).rename(self.folder / 'renamed after upload.mp4')  # the state follows the file
        (self.folder / october[0]['teaser']).rename(self.folder / 'renamed after upload teaser.mp4')
        library.scan(self.db, self.folder)
        self.assertEqual(library.rotation_stock(self.db, folder, 'Instagram'), (40, 10))
        november = library.rotation(self.db, folder, 'Instagram', NOW + timedelta(days=31))
        self.assertEqual((len(november), {p['fp'] for p in november} & done), (10, set()))  # only what's left, no repeats
        library.mark_uploaded(self.db, [p['id'] for p in november], NOW + timedelta(days=31))
        december = NOW + timedelta(days=62)
        self.assertEqual(library.rotation(self.db, folder, 'Instagram', december), [])  # nothing new: no silent repeats
        library.unmark_uploaded(self.db, [p['id'] for p in november[:3]] + [999999])  # marked by mistake: several at once
        again = library.rotation(self.db, folder, 'Instagram', NOW + timedelta(days=31))
        self.assertEqual(sum(1 for p in again if not p['uploaded']), 3)  # queued again in their own month
        self.assertEqual({p['fp'] for p in library.rotation(self.db, folder, 'Instagram', december)},
                         {p['fp'] for p in november[:3]})  # and, never uploaded after all, pickable in a later one
        library.mark_uploaded(self.db, [p['id'] for p in library.rotation(self.db, folder, 'Instagram', december)], december)
        library.refresh_rotation(self.db, folder, 'Instagram', december)
        self.assertEqual(len(library.rotation(self.db, folder, 'TikTok', december)), 30)  # each site keeps its own record
        library.refresh_rotation(self.db, folder, 'Instagram', december, force=True)  # repeats only when asked for
        self.assertEqual(sum(1 for p in library.rotation(self.db, folder, 'Instagram', december) if not p['uploaded']), 30)

    def test_new_rotation_gives_exactly_the_number_asked_for(self):
        self.fill([f'v{n}{t}.mp4' for n in range(80) for t in ('', 'T')] + ['v_promo NOPE 1.mp4', 'v_promo NOPE 1T.mp4'])
        library.scan(self.db, self.folder)
        folder = str(self.folder.resolve())
        pool = library.rotation(self.db, folder, 'Instagram', NOW, size=20)
        library.mark_uploaded(self.db, [p['id'] for p in pool[:12]], NOW)  # some uploaded mid-month
        library.refresh_rotation(self.db, folder, 'Instagram', NOW, size=50)
        pool = library.rotation(self.db, folder, 'Instagram', NOW)
        queued = [p for p in pool if not p['uploaded']]
        self.assertEqual((len(queued), sorted(p['number'] for p in queued)), (50, list(range(1, 51))))
        self.assertTrue(all(p['number'] is None for p in pool if p['uploaded']))  # uploaded ones give their numbers up
        target = library.rotation_folder(self.db, 'Instagram', NOW)
        self.assertEqual(sorted(p.name for p in target.iterdir() if 'T' not in p.stem),
                         sorted(f'{n}.mp4' for n in range(1, 51)))  # 50 asked for: 50 clips, 1 to 50, each with its teaser
        self.assertEqual(len(list(target.iterdir())), 100)

        library.save_label(self.db, 'nope', 0, exclude=True)  # an exclude label: never picked, not even with force
        self.assertEqual(library.labels(self.db)[0]['exclude'], 1)
        library.save_label(self.db, 'Other', 100)  # exclude labels take no share
        library.refresh_rotation(self.db, folder, 'Instagram', NOW, size=200, force=True)
        self.assertFalse(any('NOPE' in p['name'] for p in library.rotation(self.db, folder, 'Instagram', NOW)))

    def test_labels_take_their_share_of_the_pool(self):
        names = [f'NSFW {n}{t}.mp4' for n in range(30) for t in ('', 'T')]  # 30 clips with teasers
        names += [f'SFW {n}.mp4' for n in range(10)] + ['sfw12.mp4', 'Beach SFW.mov']  # 12 SFW, none with a teaser
        names += [f'Promo {n}{t}.mp4' for n in range(2) for t in ('', ' teaser')]
        self.fill(names)
        library.scan(self.db, self.folder)
        folder = str(self.folder.resolve())
        rules = [dict(name='SFW')]
        self.assertEqual([bool(library.label_of(n, rules)) for n in ('SFW 1.mp4', 'sfw12T.mp4', 'Beach_SFW.mov', 'NSFW 1.mp4', 'sfwork.mp4')],
                         [True, True, True, False, False])  # its own word: never the SFW inside NSFW

        library.save_label(self.db, 'SFW', 20)
        pool = library.rotation(self.db, folder, 'Instagram', NOW, size=20)
        self.assertEqual((len(pool), [p for p in pool if p['label']]), (20, []))  # SFW has no teasers, so none qualify yet
        library.save_label(self.db, 'sfw', 20, solo=True)  # same label, now allowed without a teaser
        self.assertEqual([(r['name'], r['solo']) for r in library.labels(self.db)], [('sfw', 1)])
        library.refresh_rotation(self.db, folder, 'Instagram', NOW, size=20)
        pool = library.rotation(self.db, folder, 'Instagram', NOW)
        sfw = [p for p in pool if p['label']]
        self.assertEqual((len(pool), len(sfw)), (20, 4))  # 20% of 20
        self.assertTrue(all('sfw' in p['name'].lower() and 'nsfw' not in p['name'].lower() and not p['teaser'] for p in sfw))
        self.assertTrue(all(p['teaser'] for p in pool if not p['label']))  # everything else still needs its teaser

        library.save_label(self.db, 'Promo', 50)  # only 2 exist: the shortfall goes to clips with no label
        library.refresh_rotation(self.db, folder, 'Instagram', NOW, size=20)
        pool = library.rotation(self.db, folder, 'Instagram', NOW)
        self.assertEqual((len(pool), sorted(p['label'] or '' for p in pool).count('Promo'), sum(p['label'] == 'sfw' for p in pool)), (20, 2, 4))
        with self.assertRaises(ValueError):
            library.save_label(self.db, 'Other', 31)  # 20 + 50 + 31 is more than the whole pool
        with self.assertRaises(ValueError):
            library.save_label(self.db, '  ', 10)
        library.remove_label(self.db, next(r['id'] for r in library.labels(self.db) if r['name'] == 'sfw'))
        library.refresh_rotation(self.db, folder, 'Instagram', NOW, size=40)
        self.assertEqual(sum('sfw' in p['name'].lower() and 'nsfw' not in p['name'].lower()
                             for p in library.rotation(self.db, folder, 'Instagram', NOW)), 0)  # back to needing a teaser

    def test_rotation_folder_holds_the_months_pool(self):
        self.fill(['Gym.mp4', 'Gym teaser.mp4', 'IRL.mp4', 'IRL teaser.mp4', 'Solo.mp4'])
        (self.folder / 'sub').mkdir()
        (self.folder / 'sub' / 'IRL.mp4').write_bytes(b'other irl')
        (self.folder / 'sub' / 'IRL teaser.mp4').write_bytes(b'other irl teaser')
        library.scan(self.db, self.folder)
        folder = str(self.folder.resolve())
        pool = library.rotation(self.db, folder, 'Instagram', NOW)
        self.assertEqual(sorted(p['name'] for p in pool), ['Gym.mp4', 'IRL.mp4', 'sub/IRL.mp4'])  # Solo has no teaser
        self.assertEqual(sorted(p['number'] for p in pool), [1, 2, 3])  # each entry has its shuffled place
        gym, n = next((p['id'], p['number']) for p in pool if p['name'] == 'Gym.mp4')
        self.assertEqual(library.entry_files(self.db, gym, NOW), [Path(folder, 'Gym.mp4'), Path(folder, 'Gym teaser.mp4')])
        steps = []
        target = library.rotation_folder(self.db, 'Instagram', NOW, progress=lambda done, total: steps.append((done, total)))
        self.assertEqual(steps, [(n, 6) for n in range(7)])  # one step per file copied, ending on 6 of 6
        self.assertEqual(target, self.folder / 'Manual uploads' / 'Instagram October 2026')
        (target / '9.mp4.part').write_bytes(b'cut short')
        library.rotation_folder(self.db, 'Instagram', NOW, progress=lambda done, total: steps.append((done, total)))
        self.assertEqual((steps[-1], (target / '9.mp4.part').exists()), ((0, 0), False))  # nothing left to copy; the leftover is gone
        self.assertEqual({p.name for p in target.iterdir()},  # copies named by number, each teaser beside its clip
                         {'1.mp4', '1T.mp4', '2.mp4', '2T.mp4', '3.mp4', '3T.mp4'})
        self.assertEqual(((target / f'{n}.mp4').read_bytes(), (target / f'{n}T.mp4').read_bytes()), (b'Gym.mp4', b'Gym teaser.mp4'))
        self.assertEqual(library.entry_files(self.db, gym, NOW), [target.resolve() / f'{n}.mp4', target.resolve() / f'{n}T.mp4'])
        self.assertTrue((self.folder / 'Gym.mp4').is_file() and (self.folder / 'Gym teaser.mp4').is_file())  # copied, not moved
        library.mark_uploaded(self.db, [gym], NOW)
        self.db.execute('DELETE FROM rotation WHERE id != ?', (gym,))  # the other two leave the pool...
        self.db.execute("INSERT INTO rotation(folder, platform, month, fp, number) SELECT folder, 'Instagram', '2026-10', fp, ? "
                        "FROM clips WHERE name='Solo.mp4'", (n,))  # ...and another clip takes the uploaded one's number
        library.rotation_folder(self.db, 'Instagram', NOW)
        self.assertEqual({p.name for p in target.iterdir()}, {f'{n}.mp4'})  # uploaded entries leave the folder
        self.assertEqual((target / f'{n}.mp4').read_bytes(), b'Solo.mp4')  # not the clip that had that number before
        library.unmark_uploaded(self.db, [gym])
        (target / 'my notes.txt').write_text('mine')
        self.assertEqual(library.scan(self.db, self.folder), 7)  # the copies aren't new clips
        library.refresh_rotation(self.db, folder, 'Instagram', NOW, size=0)  # pool emptied
        self.assertIsNone(library.rotation_folder(self.db, 'Instagram', NOW))
        library.rotation(self.db, folder, 'Instagram', NOW, size=1)
        self.assertEqual(library.rotation_folder(self.db, 'Instagram', NOW), target)
        library.refresh_rotation(self.db, folder, 'Instagram', NOW, size=0)
        self.db.execute("INSERT INTO rotation(folder, platform, month, fp) VALUES(?, 'Instagram', '2026-10', 'none')", (folder,))
        library.rotation_folder(self.db, 'Instagram', NOW)
        self.assertEqual([p.name for p in target.iterdir()], ['my notes.txt'])  # copies gone, the rest left alone
        self.assertEqual(len(list(self.folder.rglob('*.mp4'))), 7)  # originals untouched

    def test_scan_flags_missing_files(self):
        library.scan(self.db, self.folder)
        (self.folder / 'b.mp4').unlink()
        library.scan(self.db, self.folder)
        self.assertEqual([r['name'] for r in self.db.execute('SELECT name FROM clips WHERE missing=1')], ['b.mp4'])


if __name__ == '__main__':
    unittest.main()
