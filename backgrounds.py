"""Background removal for the organizer: finds or downloads the worker and its model, and runs one batch at a
time in a separate process (bgremove.py), so the GPU work can never freeze or crash the app."""
import hashlib
import json
import os
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

REPO = 'CerealAmba10/resolve-audio-sections'
TAG = 'organizer-bgremove-v2'  # the release holding the worker and the models; raise it when the worker changes
WORKER = 'BackgroundRemover.exe'
# BiRefNet (MIT) variants, converted to half precision so they fit GPU memory. The first is the default.
MODELS = {'general': 'birefnet-general-fp16.onnx', 'soft': 'birefnet-matting-fp16.onnx', 'people': 'birefnet-portrait-fp16.onnx'}
IMAGES = {'.jpg', '.jpeg', '.png', '.webp'}


def command(tools):
    """How to start the worker: the downloaded exe, or from source the script in its own venv. None if neither."""
    exe = Path(tools) / 'tools' / WORKER
    if exe.is_file():
        return [str(exe)]
    here = Path(__file__).parent
    python = here / '.venv-bg' / 'Scripts' / 'python.exe'
    if not getattr(sys, 'frozen', False) and python.is_file():
        return [str(python), str(here / 'bgremove.py')]
    return None


def model(tools, key):
    if key not in MODELS:
        raise ValueError('Pick a method.')
    return Path(tools) / 'tools' / MODELS[key]


def current(tools):
    """Whether the downloaded worker is the one this version of the app expects."""
    marker = Path(tools) / 'tools' / 'bgremove.tag'
    return not getattr(sys, 'frozen', False) or (marker.is_file() and marker.read_text().strip() == TAG)


def ready(tools, key):
    return bool(command(tools)) and model(tools, key).is_file() and current(tools)


def uninstall(tools, key):
    """Delete one method's model; with the last one gone, the worker goes too. Everything can be downloaded again."""
    model(tools, key).unlink(missing_ok=True)
    if not any(model(tools, k).is_file() for k in MODELS):
        for name in (WORKER, 'bgremove.tag'):
            (Path(tools) / 'tools' / name).unlink(missing_ok=True)


def download(tools, key, progress):
    """Fetch the worker (if missing or out of date) and this model (if missing), each checked against GitHub's SHA-256."""
    target = Path(tools) / 'tools'
    target.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(f'https://api.github.com/repos/{REPO}/releases/tags/{TAG}',
                                     headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'ClipOrganizer'})
    with urllib.request.urlopen(request, timeout=15) as response:
        assets = {a['name']: a for a in json.load(response).get('assets', [])}
    wanted = [WORKER] * (not (target / WORKER).is_file() or not current(tools)) + [MODELS[key]] * (not model(tools, key).is_file())
    if any(n not in assets or not (assets[n].get('digest') or '').startswith('sha256:') for n in wanted):
        raise ValueError('The background remover download is missing or has no checksum.')
    total, done = sum(assets[n]['size'] for n in wanted), 0
    for name in wanted:
        part = target / (name + '.part')
        sha = hashlib.sha256()
        request = urllib.request.Request(assets[name]['browser_download_url'], headers={'User-Agent': 'ClipOrganizer'})
        with urllib.request.urlopen(request, timeout=60) as response, part.open('wb') as out:
            for block in iter(lambda: response.read(1 << 20), b''):
                sha.update(block)
                out.write(block)
                done += len(block)
                progress(done, total)
        if sha.hexdigest() != assets[name]['digest'].split(':', 1)[1]:
            part.unlink()
            raise ValueError('The download did not match its checksum, so it was not installed.')
        os.replace(part, target / name)
    (target / 'bgremove.tag').write_text(TAG)


class Jobs:
    """One batch at a time. `state` is what the dashboard polls."""

    def __init__(self, tools):
        self.tools = tools
        self.process = None
        self.state = dict(status='idle', items=[], gpu=None, message='', progress=0)

    def busy(self):
        return self.state['status'] in ('downloading', 'running')

    def setup(self, key):
        if self.busy() or ready(self.tools, key):
            return
        self.state = dict(status='downloading', items=[], gpu=None, message='', progress=0)

        def run():
            try:
                download(self.tools, key, lambda done, total: self.state.update(progress=done / total))
                self.state.update(status='idle')
            except (OSError, ValueError) as error:
                self.state.update(status='error', message=str(error) if isinstance(error, ValueError)
                                  else "Couldn't download the background remover. Check the internet connection and try again.")
        threading.Thread(target=run, daemon=True).start()

    def start(self, pairs, key):
        """pairs: [(image path, png path)]."""
        if self.busy():
            raise ValueError('A batch is already running.')
        if not ready(self.tools, key):
            raise ValueError('Download the background remover first.')
        if not pairs:
            raise ValueError('Nothing to do: every image here already has its background removed.')
        items = {str(source): dict(file=str(source), out=str(target), status='queued') for source, target in pairs}
        self.state = dict(status='running', items=list(items.values()), gpu=None, message='', progress=0)
        job = json.dumps(dict(model=str(model(self.tools, key)), files=[[str(s), str(t)] for s, t in pairs]))
        # A packaged worker started from the packaged app must unpack its own files, not reuse this app's.
        self.process = subprocess.Popen(command(self.tools), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
                                        env={**os.environ, 'PYINSTALLER_RESET_ENVIRONMENT': '1'},
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        process, state = self.process, self.state

        def run():
            process.stdin.write(job + '\n')
            process.stdin.close()
            for line in process.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event['event'] == 'ready':
                    state['gpu'] = event['gpu']
                elif event['event'] in ('done', 'error'):
                    items[event['file']].update(status=event['event'], error=event.get('error'), seconds=event.get('seconds'),
                                                redone=event.get('redone'))
                    state['progress'] = sum(i['status'] != 'queued' for i in items.values()) / len(items)
            code = process.wait()
            process.stdout.close()
            if state['status'] == 'running':  # not cancelled
                left = sum(i['status'] == 'queued' for i in items.values())
                state.update(status='error' if left else 'done',
                             message=f'The background remover stopped early (code {code}).' if left else '')
        threading.Thread(target=run, daemon=True).start()

    def cancel(self):
        if self.state['status'] == 'running':
            self.state.update(status='cancelled')
            self.process.kill()
