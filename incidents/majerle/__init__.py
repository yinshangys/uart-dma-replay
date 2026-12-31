"""Replay MaJerle issue #2 at the UART consumer boundary, not just the wire."""
import ctypes as ct
from functools import lru_cache
from pathlib import Path

from engine import BUILD, Case, NAMES, U8, U16, capture, compile_lib, execute, require
from incidents import match
from ports.loader import Receiver, pinned

REPO = "MaJerle/stm32-usart-uart-dma-rx-tx"
ISSUE = f"https://github.com/{REPO}/issues/2"
PATH = "projects/idle_line_irq_rtos_F4/Src/main.c"
PINS = {
    "before": ("6adc18f14f66972a961e25c2a5c80e1c1175b50b",
               "66de1b92d2e1f493b292796ffd5a3e04abf97dd1d11884086b12267e1ae700f1"),
    "after": ("e916a5971b269cfa321e71be98ba5032202857cc",
              "e86407ef9d60234317e4c7139e95842057369f745ad294934b61f677b6f99526"),
}
CACHE = BUILD / "incidents" / "majerle"
RESULT = Path(__file__).with_name("result.json")


def _metadata():
    return {"issue": ISSUE, "path": PATH,
            "revisions": {k: {"commit": rev, "sha256": sha} for k, (rev, sha) in PINS.items()}}


def _source(revision, offline):
    rev, digest = PINS[revision]
    return pinned(CACHE / revision / "main.c",
                  f"https://raw.githubusercontent.com/{REPO}/{rev}/{PATH}", digest, offline)


@lru_cache(None)
def _compile(revision, source):
    # SHA-256 has already authenticated the original file on every run. Redirect
    # only the call sites inside usart_rx_check, forwarding to the original sink.
    lines = source.splitlines()
    start = lines.index("usart_rx_check(void) {") - 1
    sink = lines.index("usart_process_data(const void* data, size_t len) {") - 1
    end = lines.index("}", start)
    require(lines[13].startswith("void usart_process_data(") and
            lines[19].startswith("#define ARRAY_LEN(") and
            lines[26] == "usart_rx_dma_buffer[64];" and
            start == 114 and lines[start] == lines[sink] == "void", "wrong F4 example")
    inc = [lines[13], lines[19], *lines[25:27],
           "#define usart_process_data observe", *lines[start:end + 1],
           "#undef usart_process_data", *lines[sink:lines.index("}", sink) + 1]]
    folder = CACHE / revision
    (folder / "upstream.inc").write_text("\n".join(inc) + "\n", encoding="utf-8")
    app = compile_lib(Path(__file__).with_name("observe.c"), "issue_m2_" + revision, folder)
    app.rx_reset.argtypes, app.rx_reset.restype = [U16], None
    app.rx_set_remaining.argtypes, app.rx_set_remaining.restype = [U16], None
    app.rx_event.argtypes = [U8, U16, ct.POINTER(U8), ct.POINTER(U8)]
    app.rx_event.restype = U16
    app.take_calls.argtypes, app.take_calls.restype = [ct.POINTER(U16)], U16
    return app


class _Probe(Receiver):
    def __init__(self, app, events):
        self.name, self.n, self.app, self.events = "majerle", 64, app, events
        self.calls = []

    def rx_event(self, *args):
        delivered = super().rx_event(*args)
        pairs = (U16 * 4)()
        count = self.app.take_calls(pairs)
        require(count <= 2, "unexpected number of consumer calls")
        self.calls.append([list(pairs[2*i:2*i+2]) for i in range(count)])
        return delivered


def run(offline=False):
    """Run both pinned C revisions. Never load a URL or code from a report."""
    apps = {k: _compile(k, _source(k, offline)) for k in PINS}
    data = dict(_metadata(), cases=[])
    for name, length, delay in (("wrap", 64, 0), ("late", 65, 1), ("half", 32, 0)):
        events = capture(Case(64, (length,), delay))
        tx = bytes(range(length))
        row = {"name": name, "tx": tx.hex(), "events": [
            {"irq": NAMES[irq], "at": at, "ndtr": 64 - at % 64} for at, irq, _ in events]}
        for key, app in apps.items():
            probe = _Probe(app, events)
            _, log = execute(probe, 64, tx, events, record=True)
            row[key] = {"calls": probe.calls, "rx": "".join(step["out"] for step in log)}
        data["cases"].append(row)
    check(data)
    return data


def check(data):
    """Independent hand-derived call contracts. No compiler, driver or network."""
    expected = dict(_metadata(), cases=[])
    for name, end, ndtr, old, fixed in (
        ("wrap", 64, 64, [[32, 32], [0, 0]], [[32, 32]]),
        ("late", 65, 63, [[32, 32], [0, 1]], [[32, 32], [0, 1]]),
        ("half", 32, 32, None, None),
    ):
        stream = bytes(range(end)).hex()
        events = [{"irq": "HT", "at": 32, "ndtr": 32}]
        if end > 32:
            events.append({"irq": "TC", "at": end, "ndtr": ndtr})
        events.append({"irq": "IDLE", "at": end, "ndtr": ndtr})
        row = {"name": name, "tx": stream, "events": events}
        for key, calls in (("before", old), ("after", fixed)):
            groups = [[[0, 32]]] + ([calls] if calls is not None else []) + [[]]
            row[key] = {"calls": groups, "rx": stream}
        expected["cases"].append(row)
    match(data, expected, "MaJerle #2")
