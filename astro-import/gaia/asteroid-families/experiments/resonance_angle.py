"""Resonant-angle test for the 7:2 Jupiter mean-motion resonance (n_a/n_J = 7/2, order 5).
phi = 2 lam_J - 7 lam + a*varpi + b*varpi_J + c*Omega + d*Omega_J with a+b+c+d = 5, c+d even, all >= 0 (d'Alembert).
Per object and angle: largest empty arc of phi mod 2pi over the run; a large empty arc means libration.
usage: resonance_angle.py <objects.csv> <out.npz> [years] [procs]"""
import csv, itertools, multiprocessing as mp, sys, time
import numpy as np
import os; sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import proper_elements as pe
import os
P, Q = int(os.environ.get("RES_P", 7)), int(os.environ.get("RES_Q", 2))  # n_a/n_J = P/Q
COMBOS = [q for q in itertools.product(range(Q + P - Q + 1), repeat=4) if sum(q) == P - Q and (q[2] + q[3]) % 2 == 0]

def kep(r, v, mu):
    h = np.cross(r, v); hn = np.linalg.norm(h, axis=1); rn = np.linalg.norm(r, axis=1)
    ev = np.cross(v, h) / mu - r / rn[:, None]; e = np.linalg.norm(ev, axis=1)
    Om = np.arctan2(h[:, 0], -h[:, 1])
    nvec = np.c_[np.cos(Om), np.sin(Om), np.zeros(len(r))]
    cw = np.einsum("ij,ij->i", nvec, ev) / e
    sw = np.einsum("ij,ij->i", np.cross(nvec, ev), h) / (e * hn)
    w = np.arctan2(sw, cw); vp = Om + w
    cf = np.einsum("ij,ij->i", ev, r) / (e * rn)
    sf = np.einsum("ij,ij->i", np.cross(ev, r), h) / (e * rn * hn)
    f = np.arctan2(sf, cf)
    E = 2 * np.arctan2(np.sqrt(1 - e) * np.sin(f / 2), np.sqrt(1 + e) * np.cos(f / 2))
    M = E - e * np.sin(E)
    return vp, Om, vp + M

def run(job):
    import rebound
    planets, elems, years, step = job
    sim = rebound.Simulation(); sim.units = ("AU", "yr", "Msun")
    for p in planets: sim.add(**p)
    sim.N_active = len(planets); sim.testparticle_type = 0; sun = sim.particles[0]
    for e, a, i, om, w, ma in elems:
        sim.add(a=a, e=e, inc=np.radians(i), Omega=np.radians(om), omega=np.radians(w), M=np.radians(ma), primary=sun)
    sim.move_to_com(); sim.integrator = "whfast"; sim.dt = 0.05
    mu = sim.G * planets[0]["m"]; N = sim.N; n = N - len(planets)
    ns = int(years / step); xyz = np.zeros((N, 3)); vel = np.zeros((N, 3))
    ang = np.zeros((ns, n, 4)); lam = np.zeros((ns, n)); lamJ = np.zeros(ns); vpJ = np.zeros(ns); OmJ = np.zeros(ns); a_s = np.zeros((ns, n))
    t = 0.0
    for k in range(ns):
        t += step; sim.integrate(t, exact_finish_time=0)
        sim.serialize_particle_data(xyz=xyz, vxvyvz=vel)
        r = xyz - xyz[0]; v = vel - vel[0]
        vpj, omj, lj = kep(r[1:2], v[1:2], mu)
        vp, Om, la = kep(r[len(planets):], v[len(planets):], mu)
        ang[k, :, 0], ang[k, :, 1], ang[k, :, 2] = vp, Om, 0; lam[k] = la
        lamJ[k], vpJ[k], OmJ[k] = lj[0], vpj[0], omj[0]
        rn = np.linalg.norm(r[len(planets):], axis=1); a_s[k] = 1 / (2 / rn - (v[len(planets):] ** 2).sum(1) / mu)
    return ang[:, :, :2], lam, lamJ, vpJ, OmJ, a_s

def max_gap(x, nb=36):
    h = np.histogram(np.mod(x, 2 * np.pi), bins=nb, range=(0, 2 * np.pi))[0] > 0
    if h.all(): return 0.0
    hh = np.r_[h, h]; best = cur = 0
    for b in hh:
        cur = 0 if b else cur + 1; best = max(best, min(cur, nb))
    return best * 2 * np.pi / nb

if __name__ == "__main__":
    inp, outp = sys.argv[1], sys.argv[2]; years = float(sys.argv[3]) if len(sys.argv) > 3 else 1e6; procs = int(sys.argv[4]) if len(sys.argv) > 4 else 20
    step = 50.0
    objs = list(csv.DictReader(open(inp))); planets = pe.planets_at(objs[0]["epoch"])
    el = [tuple(float(o[k]) for k in ("e", "a", "i", "om", "w", "ma")) for o in objs]
    chunks = [el[i::procs] for i in range(procs) if el[i::procs]]
    t0 = time.time()
    with mp.Pool(len(chunks)) as pool: res = pool.map(run, [(planets, c, years, step) for c in chunks])
    print("integrated", len(objs), "in", round(time.time() - t0), "s")
    n = len(objs); ns = res[0][1].shape[0]
    VP = np.zeros((ns, n)); OM = np.zeros((ns, n)); LA = np.zeros((ns, n)); AS = np.zeros((ns, n))
    for ci, r in enumerate(res):
        VP[:, ci::procs] = r[0][:, :, 0]; OM[:, ci::procs] = r[0][:, :, 1]; LA[:, ci::procs] = r[1]; AS[:, ci::procs] = r[5]
    lamJ, vpJ, OmJ = res[0][2], res[0][3], res[0][4]
    gaps = np.zeros((n, len(COMBOS)))
    for ci, (a, b, c, d) in enumerate(COMBOS):
        phi = Q * lamJ[:, None] - P * LA + a * VP + b * vpJ[:, None] + c * OM + d * OmJ[:, None]
        W = 400  # 20 kyr windows: fraction of windows with an empty arc >= 2.5 rad (libration)
        for j in range(n):
            gaps[j, ci] = np.mean([max_gap(phi[k:k + W, j], 18) >= 2.5 for k in range(0, ns - W + 1, W)])
    np.savez_compressed(outp, gaps=gaps, combos=np.array(COMBOS), a_mean=AS.mean(0), a_std=AS.std(0), a_min=AS.min(0), a_max=AS.max(0),
                        number=[int(o["number"]) for o in objs], family=[o["family"] for o in objs], a_p=[float(o["a_p_pub"]) for o in objs])
    print("saved", outp, "combos", COMBOS)
