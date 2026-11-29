import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import backgrounds
import library
import organizer

FAKE_WORKER = '''
import json, sys
from pathlib import Path
job = json.loads(sys.stdin.readline())
print(json.dumps({"event": "ready", "gpu": True}), flush=True)
for source, target in job["files"]:
    if "broken" in source:
        print(json.dumps({"event": "error", "file": source, "error": "cannot identify image file"}), flush=True)
        continue
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    Path(target).write_bytes(b"png")
    print(json.dumps({"event": "done", "file": source, "out": target, "seconds": 0.1}), flush=True)
print(json.dumps({"event": "finished"}), flush=True)
'''


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.folder = root / 'clips'
        (self.folder / 'sub').mkdir(parents=True)
        for name in ('a.jpg', 'sub/b.PNG', 'broken.webp', 'clip.mp4'):
            (self.folder / name).write_bytes(name.encode())
        self.app = organizer.App(root / 'data')
        self.path = self.app.post('/api/folders', {'path': str(self.folder)}, None)['path']
        worker = root / 'worker.py'
        worker.write_text(FAKE_WORKER)
        (root / 'tools').mkdir()
        (root / 'tools' / backgrounds.MODELS['general']).write_bytes(b'model')
        self.app.cutouts = backgrounds.Jobs(root)
        self.patch = mock.patch.object(backgrounds, 'command', lambda tools: [sys.executable, str(worker)])
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.app.db.close()
        self.temp.cleanup()

    def wait(self):
        for _ in range(100):
            if not self.app.cutouts.busy():
                return
            time.sleep(0.05)
        self.fail('the batch never finished')

    def test_batch_cuts_images_into_a_folder_the_library_ignores(self):
        images = self.app.images(self.path)
        self.assertEqual([i['name'] for i in images], ['a.jpg', 'broken.webp', 'sub/b.PNG'])  # no videos
        self.app.post('/api/backgrounds/start', {'folder': self.path, 'model': 'general'}, None)
        self.wait()
        job = self.app.cutouts.state
        self.assertEqual((job['status'], job['gpu']), ('done', True))
        self.assertEqual(sorted(i['status'] for i in job['items']), ['done', 'done', 'error'])
        out = self.folder / library.CUTOUT_DIR
        self.assertEqual(sorted(p.relative_to(out).as_posix() for p in out.rglob('*.png')), ['a.png', 'sub/b.png'])
        self.assertEqual([i['done'] for i in self.app.images(self.path)], [True, False, True])
        self.assertEqual(library.scan(self.app.db, self.folder), 4)  # cutouts aren't new library files
        with self.assertRaises(ValueError):  # only the broken one is left, and choosing nothing new means nothing to do
            self.app.cutouts.start([], 'general')

    def test_only_the_chosen_images_run(self):
        fp = next(i['fp'] for i in self.app.images(self.path) if i['name'] == 'a.jpg')
        self.app.post('/api/backgrounds/start', {'folder': self.path, 'fps': [fp], 'model': 'general'}, None)
        self.wait()
        self.assertEqual([Path(i['file']).name for i in self.app.cutouts.state['items']], ['a.jpg'])

    def test_each_method_needs_its_own_model(self):
        ready = self.app.get('/api/backgrounds', {'folder': [self.path]})['ready']
        self.assertEqual(ready, {'general': True, 'soft': False, 'people': False})
        for model in ('soft', 'nonsense', None):  # not downloaded, or not a method at all
            with self.assertRaises(ValueError):
                self.app.post('/api/backgrounds/start', {'folder': self.path, 'model': model}, None)

    def test_deleting_a_download_frees_it_and_the_last_takes_the_worker(self):
        tools = Path(self.temp.name) / 'tools'
        for name in (backgrounds.MODELS['soft'], backgrounds.WORKER, 'bgremove.tag'):
            (tools / name).write_bytes(b'12345')
        self.assertEqual(self.app.get('/api/backgrounds', {'folder': [self.path]})['sizes'], {'general': 5, 'soft': 5})
        self.app.post('/api/backgrounds/uninstall', {'model': 'soft'}, None)
        self.assertEqual(sorted(p.name for p in tools.iterdir()), sorted([backgrounds.MODELS['general'], backgrounds.WORKER, 'bgremove.tag']))
        self.app.post('/api/backgrounds/uninstall', {'model': 'general'}, None)
        self.assertEqual(list(tools.iterdir()), [])
        self.assertTrue((self.folder / 'a.jpg').is_file())  # images are never touched


if __name__ == '__main__':
    unittest.main()
