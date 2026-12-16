"""
skyskan_fisheye_preview.py

Offline check of the meshes made by skyskan_fisheye_convert.py: renders what each
projector would show when fed a test domemaster (az/el grid, colored quadrants), and the
domemaster itself with each projector's coverage outlined.

Needs numpy + matplotlib (e.g. the Anaconda python).
  python skyskan_fisheye_preview.py osu3/osu_fisheye [--fov 180] [--res 1280 800]
"""
import argparse
import glob
import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.tri as mtri
import numpy as np


def load_obj(path):
    v, vt, f = [], [], []
    for line in open(path):
        p = line.split()
        if not p:
            continue
        if p[0] == 'v':
            v.append((float(p[1]), float(p[2])))
        elif p[0] == 'vt':
            vt.append((float(p[1]), float(p[2])))
        elif p[0] == 'f':
            f.append([int(x.split('/')[0]) - 1 for x in p[1:4]])
    return np.array(v), np.array(vt), np.array(f)


def rasterize(v, vt, f, W, H):
    """Interpolate the fisheye UVs over the projector pixels (overlapping
    triangles along target seams are fine; the last one wins)."""
    fs = np.full((H, W), 0.5)
    ft = np.full((H, W), 0.5)
    mask = np.ones((H, W), bool)
    px = (v[:, 0] + 1) / 2 * W - 0.5
    py = (1 - v[:, 1]) / 2 * H - 0.5
    for a, b, c in f:
        x0, x1, x2 = px[a], px[b], px[c]
        y0, y1, y2 = py[a], py[b], py[c]
        xmin = max(int(np.floor(min(x0, x1, x2))), 0)
        xmax = min(int(np.ceil(max(x0, x1, x2))), W - 1)
        ymin = max(int(np.floor(min(y0, y1, y2))), 0)
        ymax = min(int(np.ceil(max(y0, y1, y2))), H - 1)
        if xmin > xmax or ymin > ymax:
            continue
        den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(den) < 1e-12:
            continue
        gx, gy = np.meshgrid(np.arange(xmin, xmax + 1), np.arange(ymin, ymax + 1))
        l0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / den
        l1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / den
        l2 = 1 - l0 - l1
        inside = (l0 >= -1e-6) & (l1 >= -1e-6) & (l2 >= -1e-6)
        if not inside.any():
            continue
        sub = (slice(ymin, ymax + 1), slice(xmin, xmax + 1))
        s_ = l0 * vt[a, 0] + l1 * vt[b, 0] + l2 * vt[c, 0]
        t_ = l0 * vt[a, 1] + l1 * vt[b, 1] + l2 * vt[c, 1]
        fs[sub][inside] = s_[inside]
        ft[sub][inside] = t_[inside]
        mask[sub][inside] = False
    return fs, ft, mask


def domemaster_pattern(s, t, fov):
    """Color for fisheye texture coords (s,t) in GL convention (t up)."""
    x = 2 * (s - 0.5)
    y = 2 * (t - 0.5)
    r = np.hypot(x, y)
    el = 90 - r * fov / 2
    az = np.degrees(np.arctan2(x, -y)) % 360   # 0 = front (bottom), 90 = right
    img = np.zeros(s.shape + (3,))
    # quadrant colors: front red, right green, back blue, left yellow
    cols = np.array([[0.8, 0.2, 0.2], [0.2, 0.7, 0.2], [0.2, 0.3, 0.9], [0.85, 0.8, 0.2]])
    q = (((az + 45) % 360) // 90).astype(int)
    img[:] = cols[np.clip(q, 0, 3)]
    # checker shading every 15 deg az / 10 deg el
    chk = ((np.floor(az / 15) + np.floor(el / 10)) % 2) == 0
    img[chk] *= 0.6
    # grid lines
    line = (np.abs(((az + 1.5) % 30) - 1.5) < 0.6) | (np.abs(((el + 1) % 15) - 1) < 0.4)
    img[line] = 1.0
    horizon = np.abs(el) < 0.5
    img[horizon] = [1, 0, 1]
    img[r > 1] = 0.05
    return img


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('folder')
    ap.add_argument('--fov', type=float, default=180.0)
    ap.add_argument('--res', nargs=2, type=int, default=[1280, 800])
    a = ap.parse_args()

    objs = sorted(glob.glob(os.path.join(a.folder, '*_fisheye.obj')))
    W, H = a.res
    xs = (np.arange(W) + 0.5) / W * 2 - 1
    ys = 1 - (np.arange(H) + 0.5) / H * 2
    X, Y = np.meshgrid(xs, ys)

    # domemaster with coverage outlines
    n = 1024
    g = (np.arange(n) + 0.5) / n
    S, T = np.meshgrid(g, g[::-1])
    dm = domemaster_pattern(S, T, a.fov)
    fig, axes = plt.subplots(1, len(objs) + 1, figsize=(6 * (len(objs) + 1), 6))
    axes[0].imshow(dm, extent=[0, 1, 0, 1])
    axes[0].set_title('domemaster (front=red at bottom)')

    for k, path in enumerate(objs):
        v, vt, f = load_obj(path)
        fs, ft, mask = rasterize(v, vt, f, W, H)
        img = domemaster_pattern(fs, ft, a.fov)
        img[mask] = 0
        out = path[:-4] + '_preview.png'
        plt.imsave(out, img)
        print('wrote', out, f'covered {100 * (1 - mask.mean()):.1f}% of the projector')
        # coverage outline on the domemaster: projector frame edge in fisheye space
        edge = np.zeros_like(mask)
        edge[0, :] = edge[-1, :] = True
        edge[:, 0] = edge[:, -1] = True
        sel = edge & ~mask
        axes[0].plot(np.asarray(fs)[sel], np.asarray(ft)[sel], '.', ms=1,
                     color=['w', 'k', 'c', 'm'][k % 4])
        axes[k + 1].imshow(img)
        axes[k + 1].set_title(os.path.basename(out))
    for ax in axes:
        ax.set_xticks([]); ax.set_yticks([])
    sheet = os.path.join(a.folder, 'preview_sheet.png')
    fig.tight_layout()
    fig.savefig(sheet, dpi=100)
    print('wrote', sheet)


if __name__ == '__main__':
    main()
