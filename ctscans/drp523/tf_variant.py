"""Write an alternate transfer function (tf_<name>.txt) for each class volume in a deployed dir.
usage: python tf_variant.py <classvol dir> <name> <alpha> [lo mid hi]   (shell: alpha peaks at mid, 0 at lo/hi)"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
import build_drp523 as b
d, name, alpha = sys.argv[1], sys.argv[2], int(sys.argv[3])
lo, mid, hi = (float(x) for x in sys.argv[4:7]) if len(sys.argv) >= 7 else (0.2, 0.5, 0.8)
for k in range(b.NLABELS):
    c = (170, 190, 230) if k == 0 else b.COLORS[k]
    keys = [(0.0, 0), (lo, 0), (mid, alpha), (hi, 0), (1.0, 0)]
    with open(os.path.join(d, "class%d" % k, "tf_%s.txt" % name), "w") as f:
        f.write("width %d\nlower 0.0\nupper 1.0\n\n" % len(keys))
        for p, a in keys:
            f.write("mappingkey %.3f %d %d %d %d\n" % (p, *c, a))
