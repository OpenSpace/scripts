"""Compute proper elements (a_p, e_p, sin i_p) of asteroids by numerical integration.

Method (a simplified version of the usual one): integrate each asteroid as a massless test particle under the Sun and
the four giant planets (the Sun carries the mass of the inner planets) with REBOUND's WHFast. Every `--sample` years
the heliocentric osculating elements are computed, and every `--window` years they are averaged, which removes the
short-period terms (mean elements). Proper a is the mean of the mean a. Proper e and sin i are the amplitude of the
free term of the complex series z = e exp(i varpi) and zeta = sin i exp(i Omega): the strongest frequency that is not
one of the planets' forced secular frequencies (g5, g6 for z; s6 for zeta).

Stages (each can be run on its own; the integration is the slow one and is what runs on a cluster):
  pilot-sample   pick numbered Nesvorny catalog members whose published proper elements we compare with
  integrate      integrate the objects in a CSV in parallel and save the mean-element series (NPZ)
  analyze        proper elements from the series, and a comparison with the published values
Initial conditions: SBDB osculating elements (heliocentric, ecliptic J2000) at one epoch, planets from JPL Horizons at
the same epoch (fetched once and cached in data/proper/planets_<epoch>.json).
"""
import argparse
import csv
import json
import multiprocessing as mp
import pathlib
import re
import sys
import time

import numpy as np

HERE = pathlib.Path(__file__).parent
DATA = HERE / "data" / "proper"
ARCSEC = 1296000.0  # arcseconds per full circle
# masses of Mercury, Venus, Earth+Moon, Mars in solar masses, added to the Sun
INNER_MASS = 1.6601e-7 + 2.4478e-6 + 3.0404e-6 + 3.2272e-7
G5, G6, S6 = 4.257, 28.245, -26.347  # forced secular frequencies, arcsec/yr (Laskar / Nesvorny)


def planets_at(date):
    """Sun and the four giant planets from Horizons at `date` ('YYYY-MM-DD'), cached as JSON."""
    path = DATA / f"planets_{date}.json"
    if path.exists():
        return json.loads(path.read_text())
    import rebound
    sim = rebound.Simulation()
    sim.units = ("AU", "yr", "Msun")
    for name in ("Sun", "Jupiter", "Saturn", "Uranus", "Neptune"):
        sim.add(name, date=f"{date} 00:00")
    out = []
    for k, p in enumerate(sim.particles):
        m = p.m + (INNER_MASS if k == 0 else 0.0)
        out.append(dict(m=m, x=p.x, y=p.y, z=p.z, vx=p.vx, vy=p.vy, vz=p.vz))
    DATA.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out))
    return out


def run_chunk(job):
    """Integrate one chunk of objects; returns window-mean series (nwin x n) of a, z, zeta_a, zeta_b."""
    import rebound
    planets, elems, years, dt, sample, window, with_planets = job
    sim = rebound.Simulation()
    sim.units = ("AU", "yr", "Msun")
    for p in planets:
        sim.add(**p)
    sim.N_active = len(planets)
    sim.testparticle_type = 0
    sun = sim.particles[0]
    for e, a, i, om, w, ma in elems:
        sim.add(a=a, e=e, inc=np.radians(i), Omega=np.radians(om), omega=np.radians(w), M=np.radians(ma), primary=sun)
    sim.move_to_com()
    sim.integrator = "whfast"
    sim.dt = dt
    mu = sim.G * planets[0]["m"]
    n_p, n_tot = len(planets), sim.N
    first = 1 if with_planets else n_p  # index of the first body whose elements are tracked
    n = n_tot - first
    per_window = int(round(window / sample))
    nwin = int(round(years / window))
    A = np.zeros((nwin, n))
    Z = np.zeros((nwin, n), complex)
    ZA = np.zeros((nwin, n), complex)
    ZB = np.zeros((nwin, n), complex)
    xyz = np.zeros((n_tot, 3))
    vel = np.zeros((n_tot, 3))
    t = 0.0
    for wi in range(nwin):
        sa = np.zeros(n); sz = np.zeros(n, complex); sza = np.zeros(n, complex); szb = np.zeros(n, complex)
        for _ in range(per_window):
            t += sample
            sim.integrate(t, exact_finish_time=0)
            sim.serialize_particle_data(xyz=xyz, vxvyvz=vel)
            r = xyz[first:] - xyz[0]
            v = vel[first:] - vel[0]
            rn = np.linalg.norm(r, axis=1)
            h = np.cross(r, v)
            hn = np.linalg.norm(h, axis=1)
            ev = np.cross(v, h) / mu - r / rn[:, None]
            sa += 1.0 / (2.0 / rn - np.einsum("ij,ij->i", v, v) / mu)
            sz += ev[:, 0] + 1j * ev[:, 1]
            za = (-h[:, 1] + 1j * h[:, 0]) / hn  # sin i * exp(i Omega)
            sza += za
            sini = np.abs(za)
            half = np.sin(0.5 * np.arcsin(np.clip(sini, 0, 1)))  # sin(i/2) (prograde orbits)
            szb += half * za / np.where(sini > 0, sini, 1.0)
        A[wi], Z[wi], ZA[wi], ZB[wi] = sa / per_window, sz / per_window, sza / per_window, szb / per_window
    return A, Z, ZA, ZB


NOMINAL_Z = (4.257, 28.245, 3.087, 0.673)      # g5..g8, arcsec/yr
NOMINAL_ZETA = (-26.347, -2.993, -0.692)       # s6..s8


def fft_peak(x, step, near=None):
    """Frequency (arcsec/yr) of the strongest peak of Hann-windowed complex series x, refined parabolically.
    near=(center, width) restricts the search to |f - center| < width."""
    n = len(x)
    pad = 8 * n
    amp = np.abs(np.fft.fft(x * np.hanning(n), pad))
    freq = np.fft.fftfreq(pad, d=step) * ARCSEC
    ok = np.ones(pad, bool) if near is None else np.abs(freq - near[0]) < near[1]
    k = int(np.argmax(np.where(ok, amp, 0)))
    lo, hi = amp[(k - 1) % pad], amp[(k + 1) % pad]
    d = lo - 2 * amp[k] + hi
    return freq[k] + (0.5 * (lo - hi) / d if d != 0 else 0.0) * (freq[1] - freq[0])


def fit_terms(x, step, forced, iters=4):
    """Least-squares fit of x(t) = sum of complex exponentials at the fixed `forced` frequencies plus one free term whose
    frequency is searched. Returns (free amplitude, free frequency, residual rms). Hann-weighted."""
    n = len(x)
    t = np.arange(n) * step
    w = np.hanning(n)
    def basis(freqs):
        return np.exp(2j * np.pi * np.outer(t, np.asarray(freqs) / ARCSEC))
    def solve(freqs):
        phi = basis(freqs)
        c = np.linalg.lstsq(phi * w[:, None], x * w, rcond=None)[0]
        return c, phi
    c, phi = solve(forced)
    f_free = fft_peak(x - phi @ c, step)
    for _ in range(iters):
        c, phi = solve(list(forced) + [f_free])
        f_free = fft_peak(x - phi[:, :-1] @ c[:-1], step)
    c, phi = solve(list(forced) + [f_free])
    res = x - phi @ c
    return abs(c[-1]), f_free, float(np.sqrt(np.mean(np.abs(res) ** 2)))


def forced_frequencies(a):
    """g5..g8 and s6..s8 (arcsec/yr) from this simulation's own planets: integrate the planets alone (cached in
    data/proper/planet_series.npz) and refine each nominal frequency to the local peak of the matching planet's series."""
    path = DATA / "planet_series.npz"
    if not path.exists():
        planets = planets_at(a.epoch)
        A, Z, ZA, ZB = run_chunk((planets, [], 1e6, 0.05, 2.0, 1000.0, True))
        np.savez_compressed(path, window=1000.0, A=A, Z=Z, ZA=ZA, ZB=ZB)
    d = np.load(path)
    step = float(d["window"])
    gz = [fft_peak(d["Z"][:, k], step, near=(NOMINAL_Z[k], 0.6)) for k in range(4)]        # Jupiter..Neptune
    gzeta = [fft_peak(d["ZA"][:, k + 1], step, near=(NOMINAL_ZETA[k], 0.6)) for k in range(3)]  # Saturn..Neptune
    # 1 Myr cannot resolve the weak Uranus and Neptune frequencies (they sit within a few arcsec/yr of g5 and 0), so
    # g7, g8, s7, s8 keep their nominal values; g5, g6 and s6 are the ones that matter
    return gz[:2] + list(NOMINAL_Z[2:]), gzeta[:1] + list(NOMINAL_ZETA[1:])


def proper_from_series(A, Z, ZA, ZB, window, gz, gzeta):
    nwin, n = A.shape
    res = np.zeros((n, 11))
    for j in range(n):
        ep, fz, rz = fit_terms(Z[:, j], window, gz)
        sa, fa, ra = fit_terms(ZA[:, j], window, gzeta)
        sb, fb, rb = fit_terms(ZB[:, j], window, gzeta)
        sinb = 2 * sb * np.sqrt(max(1 - sb * sb, 0))
        near_g = min(abs(fz - f) for f in gz)
        near_s = min(abs(fa - f) for f in gzeta)
        res[j] = (A[:, j].mean(), ep, sa, sinb, fz, fa, A[:, j].std(), near_g, near_s, rz, ra)
    return res
    # columns: a_p, e_p, sin_i_p (A), sin_i_p (B), g, s, std(a), |g - nearest forced g|, |s - nearest forced s|, rms residuals


def read_sync(sync):
    sys.path.insert(0, str(HERE))
    import family_orbits as fo
    rows = {}
    for f in fo.latest_files(sync):
        for line in open(f, encoding="utf-8").read().splitlines()[1:]:
            m = re.match(r'"\s*(\d+)\s', line)
            if m:
                rows.setdefault(int(m.group(1)), line)
    return rows


def cmd_sample(a):
    rows = read_sync(a.sync)
    members = {}
    for path in sorted((HERE / "data" / "nesvorny" / "Membership").glob("*.fam3")):
        for line in path.read_text(errors="replace").splitlines():
            s = line.split()
            if len(s) >= 9 and s[-1].isdigit() and int(s[-1]) in rows:
                members[int(s[-1])] = (float(s[0]), float(s[1]), float(s[2]), path.stem)
    pool = [n for n in members if ",2025-11-21." in rows[n]]
    rng = np.random.default_rng(a.seed)
    pick = sorted(rng.choice(pool, size=min(a.n, len(pool)), replace=False).tolist())
    DATA.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["number", "epoch", "e", "a", "i", "om", "w", "ma", "a_p_pub", "e_p_pub", "sin_ip_pub", "family"])
        for n in pick:
            f = next(csv.reader([rows[n]]))
            w.writerow([n, f[1][:10], *f[2:8], *members[n][:3], members[n][3]])
    print(f"{len(pick)} objects of {len(pool)} candidates -> {a.out}")


def cmd_integrate(a):
    objs = list(csv.DictReader(open(a.input)))
    epoch = objs[0]["epoch"]
    assert all(o["epoch"] == epoch for o in objs), "one epoch per run"
    planets = planets_at(epoch)
    elems = [tuple(float(o[k]) for k in ("e", "a", "i", "om", "w", "ma")) for o in objs]
    k = a.procs
    chunks = [elems[i::k] for i in range(k) if elems[i::k]]
    jobs = [(planets, c, a.years, a.dt, a.sample, a.window, False) for c in chunks]
    t0 = time.time()
    with mp.Pool(len(jobs)) as pool:
        out = pool.map(run_chunk, jobs)
    print(f"integrated {len(objs)} objects, {a.years:g} yr, in {time.time() - t0:.0f} s")
    n = len(objs)
    cols = {}
    for q, name in enumerate(("A", "Z", "ZA", "ZB")):
        full = np.zeros((out[0][q].shape[0], n), dtype=out[0][q].dtype)
        for ci in range(len(chunks)):
            full[:, ci::k] = out[ci][q]
        cols[name] = full
    np.savez_compressed(a.series, window=a.window, **cols)
    print("saved", a.series)


def cmd_analyze(a):
    objs = list(csv.DictReader(open(a.input)))
    d = np.load(a.series)
    gz, gzeta = forced_frequencies(a)
    print("forced frequencies (arcsec/yr): g5..g8 =", np.round(gz, 3), " s6..s8 =", np.round(gzeta, 3))
    res = proper_from_series(d["A"], d["Z"], d["ZA"], d["ZB"], float(d["window"]), gz, gzeta)
    pub = np.array([[float(o["a_p_pub"]), float(o["e_p_pub"]), float(o["sin_ip_pub"])] for o in objs])
    print(f"{len(objs)} objects; difference computed - published (median, 68%, 95% of |diff|):")
    for name, col, p in (("a_p", 0, 0), ("e_p", 1, 1), ("sin i_p (sin i)", 2, 2), ("sin i_p (2 sin(i/2) form)", 3, 2)):
        diff = res[:, col] - pub[:, p]
        ad = np.abs(diff)
        print(f"  {name:28s} median {np.median(diff):+.5f}   68% {np.percentile(ad, 68):.5f}   95% {np.percentile(ad, 95):.5f}")
    clean = (res[:, 7] > 2.0) & (res[:, 8] > 2.0)  # free frequency more than 2 arcsec/yr from every forced one
    print(f"{clean.mean():.0%} of objects have the free frequency well away from the forced ones; for those only:")
    for name, col, p in (("e_p", 1, 1), ("sin i_p (sin i)", 2, 2), ("sin i_p (2 sin(i/2) form)", 3, 2)):
        diff = (res[:, col] - pub[:, p])[clean]
        ad = np.abs(diff)
        print(f"  {name:28s} median {np.median(diff):+.5f}   68% {np.percentile(ad, 68):.5f}   95% {np.percentile(ad, 95):.5f}   "
              f"within 0.005: {np.mean(ad < 0.005):.0%}")
    if a.out:
        with open(a.out, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["number", "a_p", "e_p", "sin_ip_a", "sin_ip_b", "g_arcsec_yr", "s_arcsec_yr", "std_a", "g_gap", "s_gap", "rms_z", "rms_zeta",
                        "a_p_pub", "e_p_pub", "sin_ip_pub", "family"])
            for o, r, p in zip(objs, res, pub):
                w.writerow([o["number"], *r.tolist(), *p.tolist(), o["family"]])
        print("wrote", a.out)


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("pilot-sample")
    s.add_argument("--n", type=int, default=600)
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--sync", default="C:/OpenSpace/OpenSpaceData/sync/http")
    s.add_argument("--out", default=DATA / "pilot_objects.csv")
    s.set_defaults(fn=cmd_sample)
    s = sub.add_parser("integrate")
    s.add_argument("--input", default=DATA / "pilot_objects.csv")
    s.add_argument("--series", default=DATA / "pilot_series.npz")
    s.add_argument("--years", type=float, default=1e6)
    s.add_argument("--dt", type=float, default=0.05, help="WHFast time step, years")
    s.add_argument("--sample", type=float, default=2.0, help="years between element samples")
    s.add_argument("--window", type=float, default=1000.0, help="years averaged into one mean-element point")
    s.add_argument("--procs", type=int, default=20)
    s.set_defaults(fn=cmd_integrate)
    s = sub.add_parser("analyze")
    s.add_argument("--input", default=DATA / "pilot_objects.csv")
    s.add_argument("--series", default=DATA / "pilot_series.npz")
    s.add_argument("--out", default=DATA / "pilot_result.csv")
    s.add_argument("--epoch", default="2025-11-21", help="epoch of the planets used for the forced frequencies")
    s.set_defaults(fn=cmd_analyze)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    mp.freeze_support()
    main()
