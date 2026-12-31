"""Fetch only explicitly pinned upstream files, then build host adapters."""
import base64
import ctypes as ct
from functools import lru_cache
import hashlib
import importlib
import json
from urllib.parse import quote
from urllib.request import Request, urlopen

from engine import ROOT, BUILD, U8, U16, require, compile_lib

PORTS = ("cube", "majerle", "g071")


def read_url(url):
    with urlopen(Request(url, headers={"User-Agent": "uart-dma-replay/0.7"}), timeout=20) as r:
        return r.read(2_000_000)


def pinned(path, url, expected, offline=False):
    """Existing caches are checked too. A digest mismatch always fails closed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raw = path.read_bytes()
    else:
        require(not offline, f"offline source missing: {path.name}")
        print("Fetching " + url.rsplit("/", 1)[-1], flush=True)
        try:
            raw = read_url(url)
        except OSError:
            owner, repo, ref, rel = url.split("/", 6)[3:]
            api = f"https://api.github.com/repos/{owner}/{repo}/contents/{quote(rel)}?ref={ref}"
            raw = base64.b64decode(json.loads(read_url(api))["content"])
    require(hashlib.sha256(raw).hexdigest() == expected, f"unexpected source bytes: {url}")
    if not path.exists():
        path.write_bytes(raw)
    return raw.decode("utf-8-sig").replace("\r\n", "\n")


def port_spec(name):
    require(name in PORTS, "unsupported port")
    return importlib.import_module("ports." + name + ".prepare")


def pins_for(spec):
    return ((spec.URL, spec.SHA256),) + tuple(getattr(spec, "EXTRA_SOURCES", ()))


@lru_cache(None)
def compile_port(name, offline=False):
    spec = port_spec(name)
    folder = BUILD / "ports" / name
    inputs = [pinned(folder / ("raw.c" if not j else f"raw{j}.c"), url, sha, offline)
              for j, (url, sha) in enumerate(pins_for(spec))]
    selected = spec.extract("\n".join(inputs))
    (folder / "upstream.inc").write_text(selected, encoding="utf-8")
    app = compile_lib(ROOT / "ports" / name / "shim.c", "port_" + name, folder)
    app.rx_reset.argtypes, app.rx_reset.restype = [U16], None
    app.rx_event.argtypes, app.rx_event.restype = [U8, U16, ct.POINTER(U8), ct.POINTER(U8)], U16
    if name == "majerle":
        app.rx_set_remaining.argtypes, app.rx_set_remaining.restype = [U16], None
    return app


class Receiver:
    """Keep the v0.5 ring writer unchanged. LL observes NDTR independently of Size."""
    def __init__(self, name, events, offline=False):
        self.name = name
        self.n = port_spec(name).RING
        self.app = compile_port(name, offline)
        self.events = events

    def rx_reset(self, n):
        require(n == self.n, f"{self.name} requires a {self.n}-byte ring")
        self.i = 0
        self.app.rx_reset(n)

    def rx_event(self, kind, pos, ring, out):
        at, irq, size = self.events[self.i]
        require((kind, pos) == (irq, size), "input event order changed")
        self.i += 1
        if self.name == "majerle":
            self.app.rx_set_remaining(self.n - at % self.n)
        return self.app.rx_event(kind, pos, ring, out)
