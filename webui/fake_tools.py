"""Stand-ins for the GPU tools, for tests and screenshots without a GPU (server.py --fake-gen / --fake-tools).

  fake_tools.py gen --template <finished run> --out <dir> --seed N   copy a run, blank 0-3 tags (seed decides)
  fake_tools.py text_layers --image x.png --out dir --part a=... --part b=...   cut into vertical strips
  fake_tools.py amodal --target t.png --front f.png --out o.png ...   copy the target, paint covered part magenta
  fake_tools.py inpaint --image l.png --mask m.png --out o.png ...    copy the layer, paint the mask orange/blue
  fake_tools.py face_parts --base b --expr e=dir --out o ...          eyes/mouth of the run, eyes cut at a column

They make files shaped like the real tools' output; the content is NOT a real result.
"""
import argparse
import os
import os.path as osp
import random
import shutil
import sys
import time

import numpy as np
from PIL import Image


def gen(a):
    t = a.template
    psd = [f for f in os.listdir(t) if f.endswith('.psd') and not f.endswith('_depth.psd')][0]
    stem = psd[:-4]
    os.makedirs(a.out, exist_ok=True)
    # same order as the real run: run.log at once, the PSD and summary.txt only at the end
    log = open(osp.join(a.out, 'run.log'), 'w', encoding='utf-8')
    # the stage lines core.run_stages reads (same words as the real log)
    log.write('[fake] Building LayerDiff3D pipeline...\nRunning LayerDiff3D (body + head)...\n'
              '  0%|          | 0/30 [00:00<?, ?it/s]\n')
    log.flush()
    mid = osp.join(a.out, stem)
    os.makedirs(mid, exist_ok=True)
    tags = []
    for f in os.listdir(osp.join(t, stem)):
        p = osp.join(t, stem, f)
        if osp.isfile(p) and f.endswith(('.png', '.json')) and f != 'webui_tags.json':
            shutil.copy(p, osp.join(mid, f))
            if f.endswith('.png') and not f.endswith('_depth.png') and osp.isfile(osp.join(t, stem, f[:-4] + '_depth.png')):
                tags.append(f[:-4])
    rng = random.Random(a.seed)
    nonempty = sorted(x for x in tags if (np.array(Image.open(osp.join(mid, x + '.png')))[..., 3] > 15).any())
    drop = rng.sample(nonempty, min(len(nonempty), rng.randint(0, 3)))
    for x in drop:  # simulate a seed where this part did not come out
        im = np.array(Image.open(osp.join(mid, x + '.png')).convert('RGBA'))
        im[..., 3] = 0
        Image.fromarray(im).save(osp.join(mid, x + '.png'))
    def steps(n, share):
        for k in range(1, n + 1):
            time.sleep(a.sleep * share / n)
            left = int(a.sleep * share * (n - k) / n)
            log.write(f'\r {k * 100 // n}%|          | {k}/{n} [00:00<00:{left:02d}, 0.1s/it]')
            log.flush()
        log.write('\n')
    steps(30, 0.5)  # body
    log.write('  0%|          | 0/30 [00:00<?, ?it/s]\n')
    steps(30, 0.3)  # head
    log.write('  LayerDiff3D done\nRunning Marigold depth...\n')
    steps(4, 0.15)
    log.write('Running PSD assembly...\n')
    time.sleep(a.sleep * 0.05)
    log.write('psd saved to (fake)\n')
    log.close()
    shutil.copy(osp.join(t, psd), osp.join(a.out, psd))
    with open(osp.join(a.out, 'summary.txt'), 'w', encoding='utf-8') as fh:
        fh.write(f'EXIT=0  SECONDS={a.sleep:.0f}  PEAK_GPU_MB=0  FAKE=1  DROPPED={",".join(drop) or "-"}\n')
    print(f'[fake gen] seed {a.seed}: copied {t}, blanked {drop}')


def text_layers(a):
    im = np.array(Image.open(a.image).convert('RGBA'))
    os.makedirs(a.out, exist_ok=True)
    al = im[..., 3] > 15
    ys, xs = np.nonzero(al)
    x0, x1 = xs.min(), xs.max() + 1
    n = len(a.part)
    cuts = np.linspace(x0, x1, n + 1).round().astype(int)
    lab = np.zeros(al.shape, np.uint8)
    for i, p in enumerate(a.part):
        name = p.split('=', 1)[0]
        lay = im.copy()
        m = np.zeros(al.shape, bool)
        m[:, cuts[i]:cuts[i + 1]] = True
        lay[~m] = 0
        lab[m & al] = i + 1
        Image.fromarray(lay).save(osp.join(a.out, f'{i:02d}_{name}.png'))
    pal = np.array([[0, 0, 0], [230, 60, 60], [60, 160, 230], [80, 200, 80], [230, 200, 40], [180, 80, 220]], np.uint8)
    Image.fromarray(pal[lab % len(pal)]).save(osp.join(a.out, 'debug_labels.png'))
    print(f'[fake text_layers] {n} strips -> {a.out}')


def amodal(a):
    tgt = np.array(Image.open(a.target).convert('RGBA'))
    cover = np.zeros(tgt.shape[:2], bool)
    for f in a.front:
        cover |= np.array(Image.open(f).convert('RGBA'))[..., 3] > 15
    out = tgt.copy()
    m = cover & (tgt[..., 3] > 15)
    if a.shape:  # painted range: only there
        m &= np.array(Image.open(a.shape).convert('L')) > 127
    out[m] = (255, 0, 255, 255) if a.seed % 2 == 0 else (0, 200, 255, 255)
    Image.fromarray(out).save(a.out)
    Image.fromarray(out).save(osp.splitext(a.out)[0] + f'_seed{a.seed}_check.png')
    print(f'[fake amodal] seed {a.seed}: painted {int(m.sum())}px -> {a.out}')


def inpaint(a):
    im = np.array(Image.open(a.image).convert('RGBA'))
    m = np.array(Image.open(a.mask).convert('L')) > 127
    im[m] = (255, 160, 0, 255) if a.seed % 2 == 0 else (0, 160, 255, 255)
    Image.fromarray(im).save(a.out)
    Image.fromarray(im).save(osp.splitext(a.out)[0] + '_check.png')
    print(f'[fake inpaint] seed {a.seed}: painted {int(m.sum())}px -> {a.out}')


def face_parts(a):
    os.makedirs(a.out, exist_ok=True)
    for spec in a.expr:
        e, d = spec.split('=', 1)
        if not osp.isdir(d):  # fake gen keeps the template's folder name, not the input picture's
            run = osp.dirname(d)
            d = osp.join(run, [f for f in os.listdir(run) if f.endswith('.psd') and not f.endswith('_depth.psd')][0][:-4])
        od = osp.join(a.out, e)
        os.makedirs(od, exist_ok=True)
        n = 0
        for t in ('eyelash', 'irides', 'eyewhite', 'eyebrow', 'mouth'):
            f = osp.join(d, t + '.png')
            if not osp.isfile(f):
                continue
            im = np.array(Image.open(f).convert('RGBA'))
            if t == 'mouth':
                Image.fromarray(im).save(osp.join(od, 'mouth.png'))
            else:
                x = a.eye_split or im.shape[1] // 2
                l, r = im.copy(), im.copy()
                l[:, x:] = 0
                r[:, :x] = 0
                Image.fromarray(l).save(osp.join(od, f'{t}_l.png'))
                Image.fromarray(r).save(osp.join(od, f'{t}_r.png'))
            n += 1
        if not n:  # a run without face tags (the small test run): the face stands in for the mouth
            shutil.copy(osp.join(d, 'face.png'), osp.join(od, 'mouth.png'))
        print(f'[fake face_parts] {e}: {n} tags -> {od}')


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    g = sub.add_parser('gen')
    g.add_argument('--template', required=True)
    g.add_argument('--out', required=True)
    g.add_argument('--seed', type=int, required=True)
    g.add_argument('--sleep', type=float, default=0)
    t = sub.add_parser('text_layers')
    t.add_argument('--image', required=True)
    t.add_argument('--out', required=True)
    t.add_argument('--part', action='append', required=True)
    for k in ('--box_thr', '--text_thr', '--fill_px', '--grow_px'):
        t.add_argument(k)
    m = sub.add_parser('amodal')
    m.add_argument('--target', required=True)
    m.add_argument('--front', action='append', default=[])
    m.add_argument('--out', required=True)
    m.add_argument('--seed', type=int, default=0)
    for k in ('--mode', '--candidates', '--prompt', '--negative', '--shape'):
        m.add_argument(k)
    i = sub.add_parser('inpaint')
    for k in ('--image', '--mask', '--out'):
        i.add_argument(k, required=True)
    i.add_argument('--seed', type=int, default=0)
    for k in ('--prompt', '--negative'):
        i.add_argument(k)
    f = sub.add_parser('face_parts')
    f.add_argument('--base', required=True)
    f.add_argument('--expr', action='append', default=[])
    f.add_argument('--out', required=True)
    f.add_argument('--eye_split', type=int, default=None)
    for k in ('--char', '--effects'):
        f.add_argument(k)
    a = ap.parse_args()
    {'face_parts': face_parts, 'gen': gen, 'text_layers': text_layers, 'amodal': amodal, 'inpaint': inpaint}[a.cmd](a)


if __name__ == '__main__':
    sys.exit(main())
