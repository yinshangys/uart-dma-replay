"""STM32H7 HAL #120. Replay the posted nested DMA/IDLE call stack on a host."""
import ctypes as ct
from functools import lru_cache
import hashlib
from pathlib import Path
import struct

from engine import BUILD, U16, compile_lib, require
from incidents import match
from ports.events import function, idle_branch
from ports.loader import pinned

REPO = "STMicroelectronics/stm32h7xx-hal-driver"
ISSUE = f"https://github.com/{REPO}/issues/120"
RESULT = Path(__file__).with_name("result.json")
CACHE = BUILD / "incidents" / "h7"
PINS = {
    "base": dict(tag="v1.11.5", commit="57ed86b4c358e2333a71fd895b17f1ccdb68739e",
                 dma="e1b72f89360c46185e557e9ae3ad9c0b36978130dbf010ac54a089a850a9d2cf",
                 uart="24be6acbe1eaad088184086efb3a4ce309e00e90ceeeecbf3e112b8ec23bb429"),
    "new": dict(tag="v1.11.7", commit="65e5c7e40456f4d76d79f972738a16cb3a17762c",
                dma="0866ad377afc04840c4add568150f6511a7c8cae8633e1b4ebbd10cf8597b643",
                uart="2cd40ae61e9d45aba939591dd748c1ae0b1372fb702e4026ef92b3319a9000a2"),
}
# Each pair is (UART source, DMA source). Mixed pairs isolate code changes
# on the host. They are not HAL releases or deployable driver combinations.
PAIRS = (("new", "new"), ("base", "base"), ("new", "base"), ("base", "new"))
ROUTES = ("silent", "defer", "preempt")
EXAMPLES = {2048: 500, 100: 24}
FIELDS = ("stops", "before", "enabled", "nested", "after", "complete", "idle", "size")


class Observation(ct.Structure):
    _fields_ = [(field, ct.c_uint32) for field in FIELDS]


def _source(version, unit, offline):
    pin = PINS[version]
    name = f"stm32h7xx_hal_{unit}.c"
    url = f"https://raw.githubusercontent.com/{REPO}/{pin['commit']}/Src/{name}"
    return pinned(CACHE / version / name, url, pin[unit], offline)


def _extract(uart, dma):
    irq = dma.index("void HAL_DMA_IRQHandler(DMA_HandleTypeDef *hdma)\n{")
    first = dma.index("    if ((tmpisr_dma & (DMA_FLAG_TCIF0_4", irq)
    last = dma.index("    /* manage error case */", first)
    return "\n\n".join((
        function(uart, "static void UART_DMAReceiveCplt(DMA_HandleTypeDef *hdma)"),
        function(dma, "HAL_StatusTypeDef HAL_DMA_Abort(DMA_HandleTypeDef *hdma)"),
        "static void dispatch_tc(DMA_HandleTypeDef *hdma, uint32_t tmpisr_dma)\n{\n"
        "    DMA_Base_Registers *regs_dma = hdma->StreamBaseAddress;\n" + dma[first:last] + "}",
        idle_branch(uart),
    )) + "\n"


@lru_cache(None)
def _compile(name, selected):
    folder = CACHE / name
    folder.mkdir(exist_ok=True)
    (folder / "branches.inc").write_bytes(selected.encode())
    lib = compile_lib(Path(__file__).with_name("probe.c"), "issue120_" + name, folder)
    lib.h7_idle.argtypes = [U16, U16, ct.c_uint32, ct.POINTER(Observation)]
    lib.h7_idle.restype = ct.c_int
    return lib


def _observe(lib, capacity, arrived, route):
    sample = Observation()
    rc = lib.h7_idle(capacity, arrived, ROUTES.index(route), ct.byref(sample))
    require(rc == 0, f"H7 probe failed to finish the abort ({rc})")
    return tuple(getattr(sample, name) for name in FIELDS)


def _expected(dma, capacity, arrived, route):
    # The reference tests observable invariants; it does not execute HAL.
    remaining = capacity - arrived
    enabled = int(dma == "new")
    nested = int(enabled and route == "preempt")
    return (1, remaining, enabled, nested, 0 if nested else remaining,
            nested, 1, capacity if nested else arrived)


def _report(observe):
    rows = []
    for uart, dma in PAIRS:
        for capacity, example in EXAMPLES.items():
            for route in ROUTES:
                sample, wrong, extra = {}, 0, 0
                digest = hashlib.sha256()
                for arrived in range(1, capacity):
                    values = observe(uart, dma, capacity, arrived, route)
                    wrong += values[-1] != arrived
                    extra += values[5] != 0
                    digest.update(struct.pack("<9I", arrived, *values))
                    if arrived == example:
                        sample = dict(zip(FIELDS, values))
                rows.append(dict(uart=uart, dma=dma, route=route, capacity=capacity,
                                 trials=capacity - 1, wrong_size=wrong, extra_complete=extra,
                                 sweep_sha256=digest.hexdigest(), arrived=example, sample=sample))
    return {"schema": "uart-dma/h7-120/v1", "issue": ISSUE,
            "revisions": {k: dict(v) for k, v in PINS.items()}, "cases": rows}


def check(data):
    """Validate counts, exact sample observations and all partial-length digests."""
    match(data, _report(lambda u, d, n, k, r: _expected(d, n, k, r)), "H7 #120")


def run(offline=False):
    """Read the four byte-pinned inputs, compile four pairs, run the full sweep."""
    src = {(k, part): _source(k, part, offline)
           for k in PINS for part in ("uart", "dma")}
    libs = {(u, d): _compile(u + "_" + d, _extract(src[u, "uart"], src[d, "dma"]))
            for u, d in PAIRS}
    data = _report(lambda u, d, n, k, r: _observe(libs[u, d], n, k, r))
    check(data)
    return data
