"""Background remover worker: BiRefNet matting on the GPU (DirectML), CPU if that fails. Runs as its own process
so a driver crash can't take the organizer down. Reads one JSON job on stdin: {"model", "files": [[image, png]...]};
writes one JSON line per event on stdout."""
import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)


def say(**event):
    print(json.dumps(event), flush=True)


def session(model, gpu=True):
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.enable_mem_pattern = False  # DirectML needs both of these
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.log_severity_level = 3
    providers = ['CPUExecutionProvider']
    if gpu and 'DmlExecutionProvider' in ort.get_available_providers():
        # The fastest GPU, not adapter 0: on a laptop that's often the integrated one.
        providers.insert(0, ('DmlExecutionProvider', {'performance_preference': 'high_performance', 'device_filter': 'gpu'}))
    return ort.InferenceSession(str(model), options, providers=providers)


def box(a, r):
    """Mean over a (2r+1) square, edges averaged over what's inside the image."""
    if r < 1:
        return a
    out = a
    for axis in (0, 1):
        n = out.shape[axis]
        c = np.cumsum(out, axis=axis, dtype=np.float32)
        c = np.concatenate([np.zeros_like(np.take(c, [0], axis)), c], axis)
        hi = np.minimum(np.arange(n) + r + 1, n)
        lo = np.maximum(np.arange(n) - r, 0)
        shape = [-1 if i == axis else 1 for i in range(out.ndim)]
        out = (np.take(c, hi, axis) - np.take(c, lo, axis)) / (hi - lo).reshape(shape)
    return out


def shrink(a, k):
    """Mean over k x k blocks."""
    h, w = a.shape[:2]
    a = np.pad(a, ((0, -h % k), (0, -w % k), (0, 0)), mode='edge')
    return a.reshape(a.shape[0] // k, k, a.shape[1] // k, k, -1).mean((1, 3))


def grow(a, size):
    return np.dstack([np.asarray(Image.fromarray(a[..., c]).resize(size, Image.BILINEAR)) for c in range(a.shape[2])])


def foreground(image, alpha, r):
    """Edge pixels hold a mix of subject and background; estimate the subject's own colour so cutouts carry no
    halo of the old background (blur fusion, Forte & Pitie 2021). The blurs are smooth at the scale of r, so
    they're computed on a copy shrunk until r is about 4 pixels: same result, a fraction of the time."""
    k = max(1, r // 4)
    r = max(1, round(r / k))
    a = alpha[..., None]
    size = (image.shape[1], image.shape[0])
    blurred = box(shrink(a, k), r)
    f = grow(box(shrink(image * a, k), r) / (blurred + 1e-5), size)
    b = grow(box(shrink(image * (1 - a), k), r) / (1 - blurred + 1e-5), size)
    return np.clip(f + a * (image - a * f - (1 - a) * b), 0, 1)


def matte(run, image, size):
    """Alpha (float 0..1, image-sized) for a PIL RGB image."""
    small = np.asarray(image.resize((size, size), Image.BILINEAR), np.float32) / 255
    tensor = ((small - MEAN) / STD).transpose(2, 0, 1)[None]
    logits = run(tensor)[0, 0]
    alpha = 1 / (1 + np.exp(-logits.astype(np.float32)))
    alpha = Image.fromarray(alpha).resize(image.size, Image.BILINEAR)
    return np.clip(np.asarray(alpha, np.float32), 0, 1)


def cut(run, source, target, size):
    image = ImageOps.exif_transpose(Image.open(source)).convert('RGB')
    alpha = matte(run, image, size)
    rgb = np.asarray(image, np.float32) / 255
    radius = max(image.size) // 12
    rgb = foreground(foreground(rgb, alpha, radius), alpha, max(radius // 15, 2))
    rgba = np.dstack([rgb, alpha[..., None]])
    Image.fromarray((rgba * 255 + 0.5).astype(np.uint8), 'RGBA').save(target, compress_level=4)


IMAGES = {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}


def main():
    if len(sys.argv) > 2:  # by hand: bgremove.py model.onnx folder-or-image...
        files = [f for p in map(Path, sys.argv[2:]) for f in (sorted(p.iterdir()) if p.is_dir() else [p])
                 if f.suffix.lower() in IMAGES]
        job = {'model': sys.argv[1], 'files': [[str(f), str(f.parent / 'No background' / (f.stem + '.png'))] for f in files]}
    else:
        job = json.loads(sys.stdin.readline())
    size = int(job.get('size') or 1024)
    try:
        current = session(job['model'])
    except Exception:
        current = session(job['model'], gpu=False)
    state = {'session': current, 'cpu': None, 'redone': False}
    on_gpu = lambda s: s.get_providers()[0] != 'CPUExecutionProvider'

    def cpu():
        state['cpu'] = state['cpu'] or session(job['model'], gpu=False)
        return state['cpu']

    def run(tensor):
        s = state['session']
        name = s.get_inputs()[0].name
        try:
            out = s.run(None, {name: tensor})[-1]
        except Exception:
            if not on_gpu(s):
                raise
            state['session'] = s = cpu()  # GPU out of memory or driver trouble: the rest runs on the processor
            say(event='ready', gpu=False)
            return s.run(None, {name: tensor})[-1]
        # Some GPUs return blank or broken output for some images in half precision. A real result always
        # varies across the picture, so a flat or non-finite one is redone on the processor.
        if on_gpu(s) and not (np.isfinite(out).all() and out.std() > 1e-3):
            state['redone'] = True
            out = cpu().run(None, {name: tensor})[-1]
        return out

    say(event='ready', gpu=on_gpu(current))
    for source, target in job['files']:
        started = time.time()
        state['redone'] = False
        try:
            Path(target).parent.mkdir(parents=True, exist_ok=True)
            cut(run, source, target, size)
            say(event='done', file=source, out=target, seconds=round(time.time() - started, 2), redone=state['redone'])
        except Exception as error:
            say(event='error', file=source, error=str(error) or type(error).__name__)
    say(event='finished')


if __name__ == '__main__':
    main()
