"""Betaflight #15912. One physical TX queue, two views during a DMA handoff."""
import ctypes as ct
from functools import lru_cache
import hashlib
from pathlib import Path
import struct

from engine import BUILD, compile_lib, require
from incidents import match, tx
from ports.events import function
from ports.loader import pinned

REPO = "betaflight/betaflight"
ISSUE = f"https://github.com/{REPO}/issues/15912"
FIX = f"https://github.com/{REPO}/pull/15927"
CACHE = BUILD / "incidents" / "betaflight"
RESULT = Path(__file__).with_name("result.json")
UART = "src/main/drivers/serial_uart.c"
LL = "src/platform/STM32/serial_uart_ll.c"
PINS = {
    "before": ("5fbd06144d75998d9c1a94d5ae8b7afb188c6669", "10b4c3c5e5f884800e08209b31a75659c942a03d9d7d972ab6f2e65b36b942d0"),
    "after": ("bd42aa4c26f2c515c7cfe45af401194272bf9552", "532e977dbd83cba180b773be6516c14d9a68037c40c604dcb2270e6392089c4d"),
}
START_SHA = "f5120f34b5c3cfe7e5d16856c1fe6f517c54ad3b673144d8ebba2ee0e120bc52"
POINTS = ("quiet", "before", "split", "counter", "late")
U32 = ct.c_uint32


def _inputs(offline):
    def get(folder, path, commit, sha):
        return pinned(folder / Path(path).name,
                      f"https://raw.githubusercontent.com/{REPO}/{commit}/{path}", sha, offline)
    ll = get(CACHE, LL, PINS["before"][0], START_SHA)
    sources = {k: get(CACHE / k, UART, *pin) for k, pin in PINS.items()}
    return function(ll, "void uartTryStartTxDMA(uartPort_t *s)"), sources


def _instrument(label, src):
    calc = function(src, "static uint32_t uartTotalTxBytesFree(const serialPort_t *instance)")
    # Old code tests the two indices and then reads them again for the
    # subtraction. Interrupt after the decision, before that second read.
    if label == "before":
        marker = "        bytesUsed = uartPort->port."
        require(calc.count(marker) == 2, "unrecognized TX occupancy calculation")
        return calc.replace(marker, "        inject(SPLIT);\n" + marker)
    marker = "        txBufferHead = uartPort->port.txBufferHead;"
    require(calc.count(marker) == 1, "unrecognized TX retry loop")
    return calc.replace(marker, marker + "\n        inject(SPLIT);")


@lru_cache(None)
def _compile(label, start, free):
    folder = CACHE / label
    for name, code in (("start", start), ("free", free)):
        (folder / (name + ".inc")).write_bytes((code + "\n").encode())
    lib = compile_lib(Path(__file__).with_name("probe.c"), "bf15912_" + label, folder)
    lib.sample_tx.argtypes = [U32] * 4 + [ct.POINTER(U32)]
    lib.sample_tx.restype = None
    return lib


def _observe(lib, n, h, t, point):
    values = (U32 * 6)()
    lib.sample_tx(n, h, t, POINTS.index(point), values)
    require(values[5] == 0, "missed TX injection point")
    return tuple(values[:5])


def _expected(label, n, h, t, point):
    # Count outstanding bytes independently of the selected C functions.
    waiting = (h - t) % n
    chunk = 0 if point == "quiet" else min(waiting, n - t)
    end = (t + chunk) % n
    free = n - 1 - waiting
    reads = 1
    if label == "before":
        if point == "split" and h < t:
            free = 0  # old wrap branch + new tail
        elif point == "counter":
            free = max(0, free - chunk)  # new DMA block counted twice
    elif chunk and point in ("split", "counter", "late"):
        reads += 1
    return free, end, chunk, reads, t if chunk else n


def _states():
    for n in (4, 8, 16, 32, 64):
        for h in range(n):
            for t in range(n):
                yield n, h, t
    # Reporter's index example plus adjacent, non-wrapping and full controls.
    for h, t in ((8, 1022), (8, 1023), (8, 0), (8, 8), (8, 9), (0, 1023)):
        yield 1024, h, t


def _row(label, point, observe):
    digest = hashlib.sha256()
    trials = wrong = false_full = retry = 0
    for n, h, t in _states():
        free, end, chunk, reads, offset = observe(label, n, h, t, point)
        digest.update(struct.pack("<8I", n, h, t, free, end, chunk, reads, offset))
        ideal = n - 1 - (h - t) % n
        trials += 1
        wrong += free != ideal
        false_full += free == 0 and ideal > 0
        retry += reads > 1
        if (n, h, t) == (1024, 8, 1022):
            sample = {"schema": tx.SCHEMA, "capacity": n, "reported": free,
                      "before": {"head": h, "tail": t, "remaining": 0},
                      "after": {"head": h, "tail": end, "remaining": chunk}}
            sample_reads = reads
    return dict(revision=label, point=point, trials=trials, wrong=wrong,
                false_full=false_full, retried=retry, sweep_sha256=digest.hexdigest(),
                sample=sample, reads=sample_reads)


def _report(observe):
    return {"schema": "uart-dma/betaflight-15912/v1", "issue": ISSUE, "fix": FIX,
            "path": UART, "start": dict(path=LL, commit=PINS["before"][0], sha256=START_SHA),
            "revisions": {k: dict(commit=r, sha256=s) for k, (r, s) in PINS.items()},
            "cases": [_row(k, p, observe) for k in PINS for p in POINTS]}


def check(data):
    match(data, _report(_expected), "Betaflight #15912")


def run(offline=False):
    start, inputs = _inputs(offline)
    libs = {key: _compile(key, start, _instrument(key, src)) for key, src in inputs.items()}
    data = _report(lambda k, *args: _observe(libs[k], *args))
    check(data)
    return data


def card(data):
    cases = {(r["revision"], r["point"]): r for r in data["cases"]}
    runs = []
    for key, label in [(("before", "split"), "旧版 · 两次读尾指针之间"),
                       (("before", "counter"), "旧版 · 读 DMA 余量前"),
                       (("after", "split"), "修复后 · 重新取样")]:
        row = cases[key]
        sample = row["sample"]
        report = tx.inspect(sample)
        extra = row["reads"] > 1
        reason = ("尾指针变了，丢弃第一次取样。重读后队列还有 8 字节，加上 DMA 的 2 字节，合计仍为 10。"
                  if extra else "旧版先算出有 10 字节排队，又加了一次已经包含在其中的 2 字节。"
                  if key[1] == "counter" else
                  "第一次读到尾指针 1022，选了跨圈公式。第二次却读到 0，程序把整圈也算进去，最后把可用空间截成 0。")
        steps = [
            ["发送队列", "8 / 1022", "写指针为 8，尾指针为 1022。末尾 2 字节加开头 8 字节，一共排队 10 字节。"],
            ["读取两个指针", "跨圈", "软件读取队列位置时，上一段 DMA 已经完成，下一段尚未启动。"],
            ["中断启动下一段", "1022 → 0", "把末尾 2 字节交给 DMA。尾指针归零，DMA 余量变为 2，此时没有新字节发出。"],
            ["读取 DMA 余量", f"{row['reads']} 次", reason],
            ["报告可用空间", f"{report['reported']} B", "保留一个槽位。无论在哪个瞬间计算，正确值都是 1024 − 1 − 10 = 1013 字节。"],
        ]
        note = f"相同时序的 {row['trials']:,} 组指针组合中，{row['wrong']:,} 组余量不符，{row['false_full']:,} 组误报已满。"
        runs.append(dict(label=label, value=report["reported"], expected=report["expected"],
                         steps=steps, note=note))
    return dict(id="betaflight", project="Betaflight · #15912", url=data["issue"],
                title="发送队列只占 10 字节，为什么会报满？",
                summary="同一段数据从软件队列交给 DMA 时，旧驱动可能把两次读取拼成一个从未存在过的状态。",
                metric="可用发送空间", unit="B", runs=runs,
                setup="按原帖示例取写指针 8、尾指针 1022，构造容量 1024 的环。执行上游计数和 STM32 LL 启动函数，指定一次抢占。",
                conclusion="修复后复查尾指针，位置变化就重读。主机验证了余量计算，未测量设备上中断发生频率或日志丢失量。")
