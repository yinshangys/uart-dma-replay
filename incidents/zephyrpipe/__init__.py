"""Zephyr #121235 section 7. Reopen an HWFC modem pipe with unread RX data."""
import ctypes as ct
import difflib
from functools import lru_cache
import hashlib
from pathlib import Path
import struct

from engine import BUILD, compile_lib, require
from incidents import match
from ports.loader import pinned

REPO = "zephyrproject-rtos/zephyr"
ISSUE = f"https://github.com/{REPO}/issues/121235"
RESULT = Path(__file__).with_name("result.json")
CACHE = BUILD / "incidents" / "zephyrpipe"
COMMIT = "07b01d988b3305130c107e677edb4671d2c52e7a"
SOURCE = "subsys/modem/backends/modem_backend_uart_async_hwfc.c"
PINS = {
    SOURCE: "a831a836ae9b1f662c14650c4f03289c342a5bce7d887d669b377eeb7601d420",
    "subsys/modem/modem_pipe.c": "c8acdeba2e048cfc3cf9fcb9b5bc7b31a28f7239bca1c2986a2abca32d961f78",
    "include/zephyr/modem/pipe.h": "7e24c82ddecc8e022a98f61c8df08ee6b58906daeb6ce174df0f5e70045d68b4",
    "include/zephyr/modem/backend/uart.h": "ec2a4eeb9d196536ecdd499d79ef449353ef10528aae5264d8dcf7f325a6e3c7",
}
VARIANTS = ("upstream", "purge", "drain", "candidate")
FIELDS = ("queued", "partial", "held", "refs", "reopened", "final_held", "final_refs", "length")


class Report(ct.Structure):
    _fields_ = [(name, ct.c_uint32) for name in FIELDS] + [("bytes", ct.c_uint8 * 64)]


def _edit(src, name):
    """Compare local policies at the same point, before allocating the new RX buffer."""
    if name == "upstream":
        return src
    marker = "static int modem_backend_uart_async_hwfc_open(void *data)\n{\n"
    location = src.index(marker)
    anchor = "\tstruct rx_buf_t *buf = rx_buf_alloc(&backend->async);\n\tint ret;\n"
    body = src[location:]
    require(body.count(anchor) == 1, "unexpected Zephyr allocation site")
    if name == "purge":
        action = "\tk_msgq_purge(&backend->async.rx_queue);\n"
    else:
        action = "\tstruct rx_queue_event entry;\n\n"
        if name == "candidate":
            action += """\t/* The previous reader may have consumed only part of one event. */
\tif (backend->async.rx_event.len != 0) {
\t\trx_buf_unref(&backend->async, backend->async.rx_event.buf);
\t\tbackend->async.rx_event = (struct rx_queue_event){0};
\t}
"""
        action += """\twhile (k_msgq_get(&backend->async.rx_queue, &entry, K_NO_WAIT) == 0) {
\t\trx_buf_unref(&backend->async, entry.buf);
\t}
"""
    change = "\tstruct rx_buf_t *buf;\n\tint ret;\n" + action + "\n\tbuf = rx_buf_alloc(&backend->async);\n"
    return src[:location] + body.replace(anchor, change, 1)


def _part(src, beg, end):
    i = src.index(beg)
    return src[i:src.index(end, i)]


def _pipe(src, header, uart):
    sections = [_part(header, "enum modem_pipe_event {", "/**\n * @brief Initialize a modem pipe"),
                _part(uart, "struct modem_backend_uart_isr {", "struct modem_pipe *modem_backend_uart_init("),
                _part(src, "#define PIPE_EVENT_OPENED_BIT", "static void pipe_set_callback("),
                _part(src, "static void pipe_call_callback(", "static int pipe_call_transmit_chain("),
                _part(src, "static int pipe_call_receive(", "int modem_pipe_open_async("),
                _part(src, "int modem_pipe_receive(", "void modem_pipe_release("),
                _part(src, "int modem_pipe_close(", "void modem_pipe_notify_opened("),
                src[src.index("void modem_pipe_notify_opened("):]]
    return "\n".join(sections)


def _backend(src):
    # The untouched RX branches are compiled as C11. Skip the TX chain and stats.
    rx = _part(src, "struct rx_buf_t {", "#if CONFIG_MODEM_STATS")
    rest = src[src.index("static int modem_backend_uart_async_hwfc_receive("):]
    reg = "\t.transmit_chain = modem_backend_uart_async_hwfc_transmit_chain,\n"
    require(rest.count(reg) == 1, "unexpected modem registration")
    text = rx + rest.replace(reg, "")
    # A label can precede a declaration in C23, but needs an empty statement in C11.
    return text.replace("case UART_RX_BUF_REQUEST:\n", "case UART_RX_BUF_REQUEST: ;\n")


@lru_cache(None)
def _compile(name, driver, pipe):
    folder = CACHE / name
    folder.mkdir(exist_ok=True)
    (folder / "backend.inc").write_bytes(_backend(driver).encode())
    (folder / "pipe.inc").write_bytes(pipe.encode())
    lib = compile_lib(Path(__file__).with_name("probe.c"), "issue121235_" + name, folder)
    lib.z_pipe.argtypes = [ct.c_uint] * 4 + [ct.POINTER(Report)]
    lib.z_pipe.restype = ct.c_int
    return lib


def _libraries(offline, lifecycle=False):
    base = f"https://raw.githubusercontent.com/{REPO}/{COMMIT}/"
    driver, src, header, uart = [pinned(CACHE / Path(p).name, base + p, digest, offline)
                                 for p, digest in PINS.items()]
    pipe = _pipe(src, header, uart)
    edits = {k: _edit(driver, k) for k in VARIANTS}
    require(hashlib.sha256(edits["candidate"].encode()).hexdigest() ==
            "fe59c20c72886c72cee5b539bea4ec19427c4b3380b0a6d929395cebc3911882",
            "Zephyr candidate changed")
    if lifecycle:
        from .guard import guarded
        edits["guarded"] = guarded(driver)
    for key in ("candidate", "guarded"):
        if key in edits:
            diff = difflib.unified_diff(driver.splitlines(True), edits[key].splitlines(True),
                                        "a/" + SOURCE, "b/" + SOURCE, n=2)
            (CACHE / (key + ".patch")).write_bytes("".join(diff).encode())
    return {k: _compile(k, src, pipe) for k, src in edits.items()}


def _observe(lib, n, read, split, width):
    out = Report()
    rc = lib.z_pipe(n, read, split, width, ct.byref(out))
    require(rc == 0, f"Zephyr pipe probe failed: {rc} at {n}/{read}/{split}/{width}")
    return tuple(getattr(out, name) for name in FIELDS), bytes(out.bytes[:out.length])

def _inputs():
    # End each burst with a partial block so RX stops only on application close.
    for n in range(1, 48):
        if not n % 12:
            continue
        for read in range(n + 1):
            # Splits exercise two descriptors backed by the same allocation.
            for split in range(2 if n < 24 and n % 12 >= 2 else 1):
                for width in (1, 4, 64):
                    yield n, read, split, width


def _reference(name, n, read, split, width):
    """Compute unread intervals and their block owners, independently of the C queue."""
    ends = list(range(12, n, 12))
    if split:
        ends.append(n - (n % 12 + 1) // 2)
    ends.append(n)
    spans = list(zip([0] + ends[:-1], ends))
    queued = [(a, b) for a, b in spans if read <= a]
    partial = sum(b - read for a, b in spans if a < read < b)
    owners = {a // 12 for a, b in spans if read < b}
    held = len(owners)
    refs = len(queued) + int(partial > 0)
    live = int(held < 4 or name in ("drain", "candidate"))
    if not live:
        return (len(queued), partial, held, refs, 0, held, refs, 0), b""
    remaining = {"upstream": n - read, "purge": partial, "drain": partial, "candidate": 0}[name]
    leftover = [a // 12 for a, _ in queued] if name == "purge" else []
    data = (b"OLD" * 16)[read:read + remaining] + b"NEW"
    return (len(queued), partial, held, refs, live, len(set(leftover)), len(leftover), len(data)), data


SAMPLES = {(3, 0, 0, 4): "unread", (3, 1, 0, 4): "partial", (3, 3, 0, 4): "consumed",
           (4, 1, 1, 4): "shared", (47, 0, 0, 4): "full"}


def _report(observe):
    cases = {}
    for key in VARIANTS:
        digest = hashlib.sha256()
        trials = failed = stale = outstanding = 0
        samples = {}
        for params in _inputs():
            values, data = observe(key, *params)
            s = dict(zip(FIELDS, values))
            trials += 1
            failed += not s["reopened"]
            stale += s["reopened"] and data != b"NEW"
            outstanding += s["reopened"] and s["final_refs"] > 0
            digest.update(struct.pack("<12I", *params, *values))
            digest.update(data)
            if params in SAMPLES:
                s["output"] = data.decode("ascii")
                samples[SAMPLES[params]] = s
        cases[key] = dict(trials=trials, open_failed=failed, stale_reads=stale,
                          outstanding_after_success=outstanding, sweep_sha256=digest.hexdigest(),
                          samples=samples)
    return dict(schema="uart-dma/zephyr-121235-7/v1", issue=ISSUE, commit=COMMIT,
                sources=dict(PINS), scope="HWFC reopen, serialized, synthetic payload",
                examples={k: list(p) for p, k in SAMPLES.items()}, cases=cases)


def check(data):
    """Rebuild each sweep digest, count and demonstration from byte intervals."""
    match(data, _report(_reference), "Zephyr #121235 section 7")


def run(offline=False):
    libs = _libraries(offline)
    data = _report(lambda key, *args: _observe(libs[key], *args))
    check(data)
    return data


def card(data):
    runs = []
    for name, label in (("upstream", "主线"), ("purge", "直接清队列"),
                        ("drain", "逐项释放队列"), ("candidate", "本地候选")):
        row = data["cases"][name]
        s = row["samples"]["partial"]
        other = row["samples"]["unread"]
        steps = [
            ["第一轮接收", "OLD", "测试程序向 Zephyr 的硬件流控串口后端投递三个字节。"],
            ["应用仅读一字节", "取出 O", "队列中的描述符已取出。未读的 LD 留在当前接收事件里。"],
            ["正常关闭", f"队列 {s['queued']} 项", f"驱动已交还缓冲区，但当前事件还指向 {s['partial']} 个未读字节。"],
            ["重新打开", "释放半读事件" if name == "candidate" else "半读事件仍在",
             "分配新缓冲区前，释放上次读取未完成的事件及排队事件的引用。" if name == "candidate" else
             "队列已经为空。只处理队列，仍然会保留上一次读到一半的事件。"],
            ["第二轮只送 NEW", s["output"],
             "本轮读出的字节与输入完全相同。" if s["output"] == "NEW" else
             "应用先读出上次的 LD，再读到这一轮的 NEW。"],
        ]
        note = (f"另一组在关闭前完全不读，重开后读到 {other['output']}，"
                f"读完再关闭仍有 {other['final_refs']} 个缓冲引用。")
        runs.append(dict(label=label, value=s["length"] - 3, expected=0,
                         steps=steps, note=note))
    return dict(id="zephyrpipe", project="Zephyr · #121235", url=ISSUE,
                title="重新打开串口后，为什么 NEW 前面多出 LD？",
                summary="同一条 Modem Pipe 关闭再打开，上一轮的半读事件可能先于新数据被交付。原帖第 7 节讨论跨次打开的残留。",
                metric="重开后读出的旧数据", unit="B", runs=runs,
                setup="主机执行固定提交的 Zephyr Modem Pipe 和异步 UART 硬件流控接收代码。构造两轮正常收发，关闭完成后再打开。旧数据和新数据分别使用 OLD 和 NEW。",
                conclusion="按每次打开只交付本轮数据的目标，本地候选还需释放半读事件。未测并发关闭或实板时序，未复现原帖另述的 NXP 硬件现象。")

