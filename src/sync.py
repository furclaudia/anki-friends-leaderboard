"""Sharing stats with friends, and keeping the add-on up to date.

Stats live in a small Firebase Realtime Database:
  /stats/<name>  -> a JSON string with that person's latest stats
  /meta          -> read-only settings: who's in the group and where updates live

Nothing in here touches Anki's GUI, so it can be tested on its own. All network
calls are meant to run in a background thread.
"""

import hashlib
import json
import os
import re
import tempfile
import time
import urllib.parse
import urllib.request

VERSION = 10

DB_URL = "https://anki-friends-leaderboard-default-rtdb.europe-west1.firebasedatabase.app"
DEFAULT_MEMBERS = ["Zak", "Kukla", "Jake"]
DEFAULT_UPDATE_BASE = "https://raw.githubusercontent.com/furclaudia/anki-friends-leaderboard/main/"

PACKAGE = "friends_leaderboard"
TIMEOUT = 15
NAME_OK = re.compile(r"^[A-Za-z0-9_-]{1,24}$")


# --- HTTP ---------------------------------------------------------------

def _http(method, url, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    try:
        import requests  # ships with Anki, and brings its own certificates
        r = requests.request(method, url, data=data, timeout=TIMEOUT,
                             headers={"Content-Type": "application/json"})
        r.raise_for_status()
        return r.content
    except ImportError:
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.read()


def _get_json(url):
    return json.loads(_http("GET", url).decode("utf-8"))


# --- identity and local cache ---------------------------------------------

class Store:
    """Files in the add-on's user_files folder, which Anki keeps across updates."""

    def __init__(self, folder):
        self.folder = folder
        os.makedirs(folder, exist_ok=True)

    def _path(self, name):
        return os.path.join(self.folder, name)

    def read(self, name, default):
        try:
            with open(self._path(name), encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default

    def write(self, name, value):
        tmp = self._path(name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(value, f)
        os.replace(tmp, self._path(name))


# --- syncing ---------------------------------------------------------------

def upload(name, payload):
    if not NAME_OK.match(name):
        raise ValueError("bad name %r" % name)
    url = "%s/stats/%s.json" % (DB_URL, urllib.parse.quote(name))
    _http("PUT", url, json.dumps(payload, separators=(",", ":")))


def download():
    """-> ({name: payload}, meta)"""
    raw = _get_json(DB_URL + "/stats.json") or {}
    stats = {}
    for name, blob in raw.items():
        try:
            stats[name] = json.loads(blob) if isinstance(blob, str) else blob
        except ValueError:
            pass
    try:
        meta = _get_json(DB_URL + "/meta.json") or {}
    except Exception:
        meta = {}
    return stats, meta


def members(meta, stats, me):
    """Everyone to show, in a stable order, without `me`."""
    out = []
    for n in list(meta.get("members") or DEFAULT_MEMBERS) + sorted(stats):
        if n != me and n not in out:
            out.append(n)
    return out


# --- updates ---------------------------------------------------------------

def check_update(meta):
    """Download a newer version if there is one. -> path to the file, or None."""
    base = meta.get("update_base") or DEFAULT_UPDATE_BASE
    if not base.startswith("https://"):
        return None
    if not base.endswith("/"):
        base += "/"
    latest = _get_json(base + "latest.json?t=%d" % time.time())
    if int(latest.get("version", 0)) <= VERSION:
        return None
    blob = _http("GET", urllib.parse.urljoin(base, latest["file"]))
    if hashlib.sha256(blob).hexdigest() != latest.get("sha256"):
        raise ValueError("update file didn't match its checksum")
    path = os.path.join(tempfile.gettempdir(),
                        "friends_leaderboard-%d.ankiaddon" % int(latest["version"]))
    with open(path, "wb") as f:
        f.write(blob)
    return path


def package_ok(path):
    """Only install files that really are this add-on."""
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            manifest = json.loads(z.read("manifest.json").decode("utf-8"))
            return manifest.get("package") == PACKAGE
    except Exception:
        return False
