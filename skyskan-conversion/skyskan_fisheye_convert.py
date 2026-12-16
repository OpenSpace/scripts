"""
skyskan_fisheye_convert.py

Convert SkySkan / Digital Sky "Display Target Table" files where each projector is made
of several cube-face targets (e.g. one top + four side faces, each FOV=90) into an SGCT
configuration that renders ONE fisheye per projector and warps it with a mesh.

Why: the regular skyskan_convert.py assumes one planar target per projector. In these
older setups each projector file holds 5 targets that together cover what that projector
sees, so splitting them into 5 overlapping windows does not work. However, every mesh
vertex carries the dome direction (azimuth / elevation) it lands on, so we can compute a
fisheye texture coordinate for each projector vertex and merge all targets of a projector
into a single OBJ. In fisheye space the cube-face seams are continuous, so the merged mesh
is seamless.

Display Target Table mesh columns (one vertex per line):
    proj_x  proj_y  azimuth  elevation  target_u  target_v
  proj_x/proj_y : position in the projector image, 0..1, y pointing down
                  (values outside 0..1 are off-screen; x=-1 & el=-90 marks an unused point)
  azimuth/elev. : dome direction in degrees

Fisheye convention (matches SGCT FisheyeProjection with tilt 0 = standard domemaster):
  zenith in the center, front (heading 0) at the bottom, heading 90 (right) on the right,
  equidistant: radius 0.5 == fov/2 from the zenith.

Usage:
  python skyskan_fisheye_convert.py <folder or files> [options]
  python skyskan_fisheye_convert.py osu3/raw --out osu3/osu_fisheye
"""

import argparse
import glob
import json
import math
import os
import sys


def parse_targets(path):
    """Returns a list of targets: dict(header=..., w=..., h=..., verts=[(x,y,az,el,u,v)])"""
    with open(path, 'r') as f:
        lines = f.read().splitlines()

    targets = []
    i = 0
    while i < len(lines):
        if lines[i].strip() != '[TARGET]':
            i += 1
            continue
        header = {}
        i += 1
        while i < len(lines) and not lines[i].startswith('Mesh='):
            if '=' in lines[i]:
                k, v = lines[i].split('=', 1)
                header[k.strip()] = v.strip()
            i += 1
        if i >= len(lines):
            break
        mesh = lines[i][len('Mesh='):].split()
        w, h = int(mesh[1]), int(mesh[2])
        i += 1
        verts = []
        while len(verts) < w * h and i < len(lines):
            parts = lines[i].split()
            i += 1
            if len(parts) >= 6:
                verts.append(tuple(float(p) for p in parts[:6]))
        if len(verts) != w * h:
            sys.exit(f'{path}: expected {w}x{h} vertices, found {len(verts)}')
        targets.append({'header': header, 'w': w, 'h': h, 'verts': verts})
    return targets


def is_valid(v):
    x, y, az, el, _, _ = v
    # Unused grid points are written as x=-1 (and y=-1 / el=-90)
    return not (x == -1.0 or y == -1.0 or el <= -89.999)


def fisheye_uv(az, el, fov, front_az, flip_x):
    a = math.radians(az - front_az)
    if flip_x:
        a = -a
    r = (90.0 - el) / (fov / 2.0) * 0.5
    s = 0.5 + r * math.sin(a)
    t = 0.5 - r * math.cos(a)
    return s, t


def build_projector_obj(targets, fov, front_az, flip_x, keep_offscreen):
    out_v = []
    out_vt = []
    faces = []
    stats = {'targets_used': 0, 'min_el_onscreen': 90.0}

    for tgt in targets:
        w, h, verts = tgt['w'], tgt['h'], tgt['verts']
        base = len(out_v)
        for (x, y, az, el, _, _) in verts:
            out_v.append((2.0 * x - 1.0, 1.0 - 2.0 * y))
            out_vt.append(fisheye_uv(az, el, fov, front_az, flip_x))

        def onscreen(v):
            return 0.0 <= v[0] <= 1.0 and 0.0 <= v[1] <= 1.0

        used = False
        for row in range(h - 1):
            for col in range(w - 1):
                i0 = row * w + col
                i1 = i0 + 1
                i3 = (row + 1) * w + col
                i2 = i3 + 1
                quad = [verts[k] for k in (i0, i1, i2, i3)]
                if not all(is_valid(v) for v in quad):
                    continue
                # skip quads that lie completely outside the projector image
                if not keep_offscreen:
                    xs = [v[0] for v in quad]
                    ys = [v[1] for v in quad]
                    if max(xs) < 0 or min(xs) > 1 or max(ys) < 0 or min(ys) > 1:
                        continue
                used = True
                for v in quad:
                    if onscreen(v):
                        stats['min_el_onscreen'] = min(stats['min_el_onscreen'], v[3])
                faces.append((base + i3, base + i1, base + i0))
                faces.append((base + i2, base + i1, base + i3))
        if used:
            stats['targets_used'] += 1

    # Compact: only write vertices that are referenced
    used_idx = sorted({i for f in faces for i in f})
    remap = {old: new + 1 for new, old in enumerate(used_idx)}
    lines = []
    for i in used_idx:
        lines.append('v {:.6f} {:.6f} 0.0'.format(*out_v[i]))
    for i in used_idx:
        lines.append('vt {:.6f} {:.6f}'.format(*out_vt[i]))
    for f in faces:
        a, b, c = (remap[i] for i in f)
        lines.append(f'f {a}/{a} {b}/{b} {c}/{c}')
    stats['vertices'] = len(used_idx)
    stats['triangles'] = len(faces)
    return '\n'.join(lines) + '\n', stats


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('inputs', nargs='+',
                   help='folder with DMDT-*.txt files, or the txt files themselves '
                        '(one file = one projector)')
    p.add_argument('--out', help='output folder (default: <first input>_fisheye)')
    p.add_argument('--name', default='skyskan_fisheye', help='config file base name')
    p.add_argument('--fov', type=float, default=180.0,
                   help='fisheye FOV in degrees (default 180). Projector corners that '
                        'map below the springline show the background; raise this '
                        '(e.g. 250) to fill them.')
    p.add_argument('--front-azimuth', type=float, default=0.0,
                   help='SkySkan azimuth that should be the SGCT/OpenSpace front '
                        '(default 0, same convention as skyskan_convert.py heading=azimuth)')
    p.add_argument('--flip-x', action='store_true',
                   help='mirror left/right (use if the image comes out mirrored)')
    p.add_argument('--resolution', nargs=2, type=int, default=[2560, 1600],
                   metavar=('W', 'H'), help='projector resolution (default 2560 1600)')
    p.add_argument('--quality', default='2k',
                   help='SGCT fisheye cubemap quality (low/medium/high/1k/2k/4k...)')
    p.add_argument('--master-ip', default='192.168.1.100')
    p.add_argument('--node-ips', nargs='*',
                   help='IP per projector node (default: master ip +1, +2, ...)')
    p.add_argument('--no-gui-node', action='store_true',
                   help='do not add a separate master/GUI node; the first projector '
                        'node becomes the master')
    p.add_argument('--sgct-version', type=int, choices=[1, 2], default=1,
                   help='config format: 1 = OpenSpace 0.20-0.22 (tilt), '
                        '2 = newer nightlies (orientation). SGCT upgrades 1 -> 2 '
                        'automatically, so 1 works everywhere.')
    p.add_argument('--local-test', action='store_true',
                   help='single localhost node, projectors as side-by-side windowed '
                        'previews (for checking on a desktop)')
    p.add_argument('--keep-offscreen', action='store_true',
                   help='keep mesh quads that are completely outside the projector image')
    args = p.parse_args()

    files = []
    for inp in args.inputs:
        if os.path.isdir(inp):
            files += sorted(glob.glob(os.path.join(inp, '*.txt')))
        else:
            files.append(inp)
    files = [f for f in files if open(f).readline().strip() == '[TARGET]']
    if not files:
        sys.exit('No Display Target Table files found')

    out_dir = args.out or (os.path.normpath(args.inputs[0]) + '_fisheye')
    os.makedirs(out_dir, exist_ok=True)

    if args.local_test:
        args.master_ip = 'localhost'
        args.no_gui_node = True
    ips = args.node_ips
    if args.local_test:
        ips = ['localhost'] * len(files)
    elif not ips:
        m = args.master_ip.split('.')
        first = 0 if args.no_gui_node else 1
        ips = ['.'.join(m[:3] + [str(int(m[3]) + first + k)]) for k in range(len(files))]
    if len(ips) != len(files):
        sys.exit(f'{len(files)} projectors but {len(ips)} node IPs given')

    res_x, res_y = args.resolution
    nodes = []
    port = 20400

    if not args.no_gui_node:
        nodes.append({
            'address': args.master_ip,
            'port': port,
            'windows': [{
                'name': 'GUI',
                'tags': ['GUI'],
                'fullscreen': False,
                'border': True,
                'stereo': 'none',
                'pos': {'x': 50, 'y': 50},
                'size': {'x': 1280, 'y': 720},
                'viewports': [{
                    'pos': {'x': 0.0, 'y': 0.0},
                    'size': {'x': 1.0, 'y': 1.0},
                    'projection': {
                        'type': 'PlanarProjection',
                        'fov': {'hfov': 80.0, 'vfov': 50.534},
                        'orientation': {'yaw': 0.0, 'pitch': 0.0, 'roll': 0.0}
                    }
                }]
            }]
        })
        port += 1

    for idx, (f, ip) in enumerate(zip(files, ips)):
        targets = parse_targets(f)
        obj_text, st = build_projector_obj(targets, args.fov, args.front_azimuth,
                                           args.flip_x, args.keep_offscreen)
        stem = os.path.splitext(os.path.basename(f))[0]
        obj_name = f'{stem}_fisheye.obj'
        with open(os.path.join(out_dir, obj_name), 'w') as o:
            o.write(obj_text)

        print(f'{f}: {len(targets)} targets ({st["targets_used"]} visible), '
              f'{st["vertices"]} verts, {st["triangles"]} tris, '
              f'lowest on-screen elevation {st["min_el_onscreen"]:.1f} deg')
        if 90.0 - st['min_el_onscreen'] > args.fov / 2.0 + 1e-6:
            print(f'   note: parts of this projector are beyond fov/2 '
                  f'(need fov {2 * (90 - st["min_el_onscreen"]):.0f} to fill them); '
                  f'they will show the background color')

        if args.local_test:
            scale = 900.0 / res_x
            win_pos = {'x': 20 + idx * 920, 'y': 50}
            win_size = {'x': round(res_x * scale), 'y': round(res_y * scale)}
        else:
            win_pos = {'x': 0, 'y': 0}
            win_size = {'x': res_x, 'y': res_y}
        projection = {
            'type': 'FisheyeProjection',
            'fov': args.fov,
            'quality': args.quality,
            # the mesh UVs assume the fisheye fills the whole viewport
            'keepaspectratio': False,
            'background': {'r': 0.0, 'g': 0.0, 'b': 0.0, 'a': 1.0}
        }
        # dome orientation is baked into the mesh UVs, so the fisheye stays untilted
        if args.sgct_version == 1:
            projection['tilt'] = 0.0
        else:
            projection['orientation'] = {'pitch': 0.0, 'yaw': 0.0, 'roll': 0.0}
        window = {
            'name': f'Projector {idx + 1}',
            'fullscreen': not args.local_test,
            'border': args.local_test,
            'stereo': 'none',
            'pos': win_pos,
            'size': win_size,
            'viewports': [{
                # mesh path is relative to the config file
                'mesh': obj_name,
                'pos': {'x': 0.0, 'y': 0.0},
                'size': {'x': 1.0, 'y': 1.0},
                'projection': projection
            }]
        }
        if args.local_test and nodes:
            nodes[0]['windows'].append(window)
        else:
            nodes.append({'address': ip, 'port': port, 'windows': [window]})
            port += 1

    config = {'version': args.sgct_version}
    if args.sgct_version == 1:
        config['masteraddress'] = args.master_ip
        config['settings'] = {'display': {'swapinterval': 0}}
    else:
        config['serveraddress'] = args.master_ip
        for n in nodes:
            n['vsync'] = False
    config.update({
        'nodes': nodes,
        'users': [{'eyeseparation': 0.065, 'pos': {'x': 0.0, 'y': 0.0, 'z': 0.0}}],
        'meta': {
            'name': args.name,
            'description': 'Generated by skyskan_fisheye_convert.py: one fisheye per '
                           'projector warped by a merged SkySkan mesh',
        }
    })
    cfg_path = os.path.join(out_dir, args.name + '.json')
    with open(cfg_path, 'w') as o:
        json.dump(config, o, indent=2)
    print(f'Wrote {cfg_path}')


if __name__ == '__main__':
    main()
