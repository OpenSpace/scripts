"""Minimal Globus Transfer client on the standard library (the GDAL pod image has no SDK).

Auth: a Globus service account (confidential client) of the user's, in the Secret
globus-transfer: GLOBUS_CLIENT_ID, GLOBUS_CLIENT_SECRET. It is its own identity
(<client_id>@clients.auth.globus.org): it owns the pod's GCP endpoint (registered with
`globus gcp create mapped` under its credentials) and has rw permission only on the HiRISE
folders of the share. Nothing in the pod can act as the user.

  g = Globus()
  g.wait_connected(endpoint)                       # a GCP endpoint has come up
  task = g.transfer(src, dst, [(src_path, dst_path, recursive), ...], label)
  g.wait(task)                                     # raises unless SUCCEEDED
  g.ls(endpoint, path) -> {name: size}  (None if the directory does not exist)
  g.rename(endpoint, old, new); g.delete(endpoint, [paths])
"""

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

AUTH = "https://auth.globus.org/v2/oauth2/token"
API = "https://transfer.api.globus.org/v0.10"
SCOPE = "urn:globus:auth:scope:transfer.api.globus.org:all"


class GlobusError(RuntimeError):
    pass


class Globus:
    def __init__(self, client_id: str = None, client_secret: str = None):
        self.client_id = client_id or os.environ["GLOBUS_CLIENT_ID"]
        self.client_secret = client_secret or os.environ["GLOBUS_CLIENT_SECRET"]
        self._token, self._expires = None, 0.0

    # ------------------------------------------------------------ plumbing
    def token(self) -> str:
        if time.time() > self._expires - 600:
            body = urllib.parse.urlencode({"grant_type": "client_credentials", "scope": SCOPE}).encode()
            basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
            req = urllib.request.Request(AUTH, data=body, headers={"Authorization": f"Basic {basic}"})
            with urllib.request.urlopen(req, timeout=60) as r:
                d = json.load(r)
            self._token, self._expires = d["access_token"], time.time() + d.get("expires_in", 3600)
        return self._token

    def call(self, method: str, path: str, body: dict = None, ok404: bool = False, tries: int = 5):
        url = API + path
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(tries):
            req = urllib.request.Request(url, data=data, method=method, headers={
                "Authorization": f"Bearer {self.token()}", "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                text = e.read().decode(errors="replace")
                if ok404 and e.code == 404:
                    return None
                if e.code in (429, 500, 502, 503, 504) and attempt < tries - 1:
                    time.sleep(10 * (attempt + 1))
                    continue
                raise GlobusError(f"{method} {path}: HTTP {e.code} {text[:500]}") from None
            except urllib.error.URLError:
                if attempt == tries - 1:
                    raise
                time.sleep(10 * (attempt + 1))

    # ------------------------------------------------------------ endpoints
    def wait_connected(self, endpoint: str, timeout: int = 900) -> None:
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.call("GET", f"/endpoint/{endpoint}").get("gcp_connected"):
                return
            time.sleep(15)
        raise GlobusError(f"GCP endpoint {endpoint} not connected after {timeout} s")

    def ls(self, endpoint: str, path: str):
        q = urllib.parse.urlencode({"path": path})
        try:
            d = self.call("GET", f"/operation/endpoint/{endpoint}/ls?{q}", ok404=True)
        except GlobusError as e:
            if "ClientError.NotFound" in str(e):
                return None
            raise
        return None if d is None else {x["name"]: x["size"] for x in d["DATA"]}

    def mkdir(self, endpoint: str, path: str) -> None:
        try:
            self.call("POST", f"/operation/endpoint/{endpoint}/mkdir", {"DATA_TYPE": "mkdir", "path": path})
        except GlobusError as e:
            if "Exists" not in str(e):
                raise

    def rename(self, endpoint: str, old: str, new: str) -> None:
        self.call("POST", f"/operation/endpoint/{endpoint}/rename",
                  {"DATA_TYPE": "rename", "old_path": old, "new_path": new})

    # ------------------------------------------------------------ tasks
    def _submission_id(self) -> str:
        return self.call("GET", "/submission_id")["value"]

    def transfer(self, src: str, dst: str, items: list, label: str, sync: str = "checksum") -> str:
        """items: (source_path, destination_path, recursive). Checksums are verified.
        sync: exists | size | mtime | checksum (the REST API takes these as 0-3)."""
        level = {"exists": 0, "size": 1, "mtime": 2, "checksum": 3}[sync]
        body = {"DATA_TYPE": "transfer", "submission_id": self._submission_id(),
                "source_endpoint": src, "destination_endpoint": dst, "label": label,
                "verify_checksum": True, "sync_level": level, "preserve_timestamp": True,
                "DATA": [{"DATA_TYPE": "transfer_item", "source_path": s, "destination_path": d,
                          "recursive": bool(r)} for s, d, r in items]}
        return self.call("POST", "/transfer", body)["task_id"]

    def delete(self, endpoint: str, paths: list, label: str = "hirise delete") -> str:
        body = {"DATA_TYPE": "delete", "submission_id": self._submission_id(), "endpoint": endpoint,
                "label": label, "recursive": True, "ignore_missing": True,
                "DATA": [{"DATA_TYPE": "delete_item", "path": p} for p in paths]}
        return self.call("POST", "/delete", body)["task_id"]

    def wait(self, task: str, poll: int = 30) -> dict:
        last = None
        while True:
            t = self.call("GET", f"/task/{task}")
            msg = (f"task {task}: {t['status']}, {t.get('files_transferred', 0)}/{t.get('files', 0)} files, "
                   f"{t.get('bytes_transferred', 0) / 1e9:.1f} GB, {t.get('faults', 0)} faults")
            if msg != last:
                print(msg, flush=True)
                last = msg
            if t["status"] == "SUCCEEDED":
                return t
            if t["status"] == "FAILED":
                raise GlobusError(f"task {task} failed: {t.get('nice_status_details') or t}")
            time.sleep(poll)
