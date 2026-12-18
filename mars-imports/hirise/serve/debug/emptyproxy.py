"""Test proxy: forwards /Mars/... tile requests to wms.openspace.amnh.org and answers
404s with an empty LERC tile, the way mod_mrf's EmptyTile directive would."""
import http.server
import socketserver
import urllib.error
import urllib.request

UPSTREAM = "https://wms.openspace.amnh.org"
MIN_LEVEL = 0   # levels below this get the empty tile (0 = off)
import os
EMPTY = open(os.environ.get("EMPTY_TILE", r"C:\os\scripts\mars-imports\hirise\serve\empty_dem_512_f32.lrc"), "rb").read()
INJECT = open(os.environ["INJECT_TILE"], "rb").read() if os.environ.get("INJECT_TILE") else None
INJECT_MAXZ = int(os.environ.get("INJECT_MAXZ", "7"))
print("empty tile", len(EMPTY), "bytes", flush=True)


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        parts = self.path.split("/tile/")
        if len(parts) == 2 and int(parts[1].split("/")[0]) < MIN_LEVEL:
            body = EMPTY
            self.send_response(200)
            self.send_header("Content-Type", "application/octet")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        try:
            with urllib.request.urlopen(UPSTREAM + self.path, timeout=20) as r:
                body, ctype, code = r.read(), r.headers.get("Content-Type", "application/octet"), 200
        except urllib.error.HTTPError as e:
            if e.code != 404:
                print(e.code, self.path, flush=True)
                self.send_error(e.code)
                return
            body, ctype, code = EMPTY, "application/octet", 200
        except Exception as e:
            print("ERR", type(e).__name__, self.path, flush=True)
            self.send_error(502)
            return
        if INJECT and code == 200 and len(body) == 62 and len(parts) == 2:
            z, y, x = (int(v) for v in parts[1].split("/")[:3])
            t = 288.0 / 2 ** z                      # tile size in degrees
            lon0, lat0 = -180 + x * t, 90 - y * t   # upper-left corner
            if z <= INJECT_MAXZ and lon0 < 0 and lon0 + t > -90 and lat0 > 0 and lat0 - t < 90:
                body = INJECT
                print("inject", parts[1], flush=True)
        if code == 200 and body is not EMPTY and len(body) < 200:
            print("small", len(body), self.path, flush=True)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class T(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


T(("127.0.0.1", 8765), H).serve_forever()
