"""Zephyr #68313. Replay a delayed response to a DMA buffer request in the shell."""
import ctypes as ct
from functools import lru_cache
import hashlib
from pathlib import Path
import struct

from engine import BUILD, compile_lib, require
from incidents import match
from ports.loader import pinned

REPO = "zephyrproject-rtos/zephyr"
ISSUE = f"https://github.com/{REPO}/issues/68313"
PR = f"https://github.com/{REPO}/pull/69038"
RESULT = Path(__file__).with_name("result.json")
CACHE = BUILD / "incidents" / "zephyr"
PINS = {
    "before": dict(commit="2f04a8c91edc41d25d52a1d0f72c20ebd2c068a1",
                   uart="5ad0d7993eb70567875cc8578e933b5fc3d760ac3a74aa92d7aa3cfae550fcd5"),
    "after": dict(commit="4affeaab2098270522303da2f52f32836503e8ba",
                  uart="53d0b72ea96a6b16a19eba26eadfffdca17f40764ebb1b9dc72c6eff054f2ff2"),
}
SHARED = {
    "subsys/shell/backends/shell_uart.c": "5bdcc4e4eaf11c5c1caa32cb26dcf753632761066e2f4682289a4e965177dfe7",
    "drivers/serial/uart_async_rx.c": "414477ed18e1bcdb4004a70f431cac665cb8960a217d8e2d24caf997aadf35e7",
    "include/zephyr/drivers/serial/uart_async_rx.h": "d4fdab0aac2e8e04ac6d8f4619a96758a6f67689e18aa05cf402a6cdc58e24aa",
}
FIELDS = ("first", "stopped", "responses", "denied", "restarts", "enabled", "following")
U32 = ct.c_uint32


class Observation(ct.Structure):
    _fields_ = [(field, U32) for field in FIELDS]


def _functions(src, names):
    """Extract complete top-level definitions from known C files."""
    out = []
    for name in names.split():
        starts = [i for i, line in enumerate(src.splitlines())
                  if line and line[0].isalpha() and " " + name + "(" in line]
        require(len(starts) == 1, f"expected one Zephyr function: {name}")
        body = "\n".join(src.splitlines()[starts[0]:])
        out.append(body[:body.index("\n}", body.index("\n{")) + 2])
    return "\n\n".join(out) + "\n"


def _extract(driver, shell, pool, header):
    driver = _functions(driver, """
        async_user_callback async_evt_rx_rdy async_evt_rx_err async_evt_rx_buf_request
        async_evt_rx_buf_release uart_stm32_dma_rx_flush uart_stm32_dma_rx_enable
        uart_stm32_dma_rx_disable uart_stm32_async_rx_disable uart_stm32_dma_replace_buffer
        uart_stm32_dma_rx_cb uart_stm32_async_rx_enable uart_stm32_async_rx_timeout
        uart_stm32_async_rx_buf_rsp
    """)
    # DMA addresses are unused on the host. Avoid truncating 64-bit host pointers.
    cast = "(uint32_t)data->dma_rx.buffer"
    require(driver.count(cast) == 2, "unexpected Zephyr address conversion")
    driver = driver.replace(cast, "(uintptr_t)data->dma_rx.buffer")
    header = header[header.index("struct uart_async_rx_buf {"):
                    header.index("/** @brief Initialize the helper instance.")]
    helper = header + pool[pool.index("static uint8_t inc("):]
    return {"driver.inc": driver, "helper.inc": helper,
            "shell.inc": _functions(shell, "async_callback rx_enable async_read")}


@lru_cache(None)
def _compile(key, driver, shell, pool, header):
    folder = CACHE / key
    for name, code in _extract(driver, shell, pool, header).items():
        (folder / name).write_bytes(code.encode())
    lib = compile_lib(Path(__file__).with_name("probe.c"), "issue68313_" + key, folder)
    lib.z_rx.argtypes = [ct.c_uint] * 4 + [ct.POINTER(Observation)]
    lib.z_rx.restype = ct.c_int
    lib.z_busy.argtypes = [ct.c_uint, ct.POINTER(U32), ct.POINTER(U32)]
    lib.z_busy.restype = ct.c_int
    return lib


def _libraries(offline):
    url = f"https://raw.githubusercontent.com/{REPO}/"
    shared = [pinned(CACHE / Path(p).name, url + PINS["before"]["commit"] + "/" + p,
                     digest, offline) for p, digest in SHARED.items()]
    drivers = {}
    for key, pin in PINS.items():
        path = "drivers/serial/uart_stm32.c"
        drivers[key] = pinned(CACHE / key / Path(path).name,
                              url + pin["commit"] + "/" + path, pin["uart"], offline)
    def unchanged(src):
        fn = _functions(src, "uart_stm32_async_rx_buf_rsp").rstrip()
        return src.replace(fn, "")
    require(unchanged(drivers["before"]) == unchanged(drivers["after"]),
            "expected only the response handler to differ")
    return {k: _compile(k, src, *shared) for k, src in drivers.items()}


def _observe(lib, n, count, early, tail):
    s = Observation()
    rc = lib.z_rx(n, count, early, tail, ct.byref(s))
    require(rc == 0, f"Zephyr host read failed: {rc} at {n}/{count}/{early}/{tail}")
    return tuple(getattr(s, f) for f in FIELDS)


def _busy(lib, n):
    busy, retained = U32(), U32()
    rc = lib.z_busy(n, ct.byref(busy), ct.byref(retained))
    require(rc == 0, f"Zephyr duplicate response failed: {rc}")
    return (busy.value, retained.value)


def _expected(key, n, count, early, tail):
    # Each buffer is read once. A late response must explicitly restart RX.
    stopped = int(not early)
    restart = int(stopped and key == "after")
    live = int(early or restart)
    return (n * count, stopped, 1 + live, restart, restart, live, tail * live)


def _report(observe, duplicate):
    cases = []
    for key in PINS:
        for early in (0, 1):
            for count in (4, 8):
                digest = hashlib.sha256()
                trials = missed = 0
                for n in range(2, 253):
                    for tail in range(1, n):
                        row = observe(key, n, count, early, tail)
                        digest.update(struct.pack("<9I", n, tail, *row))
                        trials += 1
                        missed += row[-1] != tail
                        if (n, tail) == (8, 7):
                            example = dict(zip(FIELDS, row))
                cases.append(dict(revision=key, schedule="early" if early else "late",
                                  buffers=count, trials=trials, missing_tail=missed,
                                  sweep_sha256=digest.hexdigest(), capacity=8, tail=7,
                                  sample=example))
    busy = {}
    for key in PINS:
        rows = [duplicate(key, n) for n in range(2, 253)]
        busy[key] = dict(trials=len(rows), rejected=sum(e for e, _ in rows),
                         retained=sum(r for _, r in rows))
    return dict(schema="uart-dma/zephyr-68313/v1", issue=ISSUE, fix=PR,
                revisions={k: dict(v) for k, v in PINS.items()},
                common_at_before=dict(SHARED), cases=cases, duplicate=busy)


def check(data):
    """Independently reconstruct each sample, sweep digest and duplicate control."""
    match(data, _report(_expected, lambda k, n: (1, 1) if k == "after" else (0, 0)),
          "Zephyr #68313")


def run(offline=False):
    libs = _libraries(offline)
    result = _report(lambda k, *a: _observe(libs[k], *a), lambda k, n: _busy(libs[k], n))
    check(result)
    return result


def card(data):
    rows = {(r["revision"], r["schedule"]): r for r in data["cases"] if r["buffers"] == 4}
    runs = []
    for version, timing, label in (("before", "late", "修复前 · 延后读"),
                                   ("after", "late", "修复后 · 延后读"),
                                   ("before", "early", "修复前 · 提前读")):
        row = rows[version, timing]
        sample = row["sample"]
        steps = [
            ["写满前三块", "24 B", "第四块正在接收。驱动请求下一块缓冲区，但 Shell 还没读走数据，暂时无法补充。"],
            ["归还缓冲区" if timing == "early" else "写满第四块",
             "RX 仍在接收" if not sample["stopped"] else "RX 已停止",
             "先读走前三块，及时腾出缓冲区。第四块写满时已有下一块接替。" if timing == "early" else
             "下一块还没到。DMA 完成回调安排一次超时处理，测试程序执行它，驱动关闭接收。"],
            ["首次补交缓冲区", "−EACCES" if sample["denied"] else "返回 0",
             "驱动明确告诉 Shell 接收已停。" if sample["denied"] else
             ("缓冲区已排队，接收仍在进行。" if timing == "early" else "驱动返回成功，Shell 无从得知接收已停。")],
            ["前四块均读完", f"重启 {sample['restarts']} 次",
             f"已读 {sample['first']} B，逐字节一致。Shell 仅在收到 −EACCES 后调用接收启动函数。"],
            ["再送入短包", f"读到 {sample['following']} B",
             "接收已开启。短包触发超时处理，Shell 读出全部字节。" if sample["enabled"] else
             "驱动仍处于禁用状态，模拟 DMA 无法写入后续数据。"],
        ]
        runs.append(dict(label=label, value=sample["following"], expected=row["tail"],
                         steps=steps, note=f"四块缓冲区下，{row['trials']:,} 组容量和短包长度组合中，"
                         f"有 {row['missing_tail']:,} 组未读全后续短包。"))
    return dict(id="zephyr", project="Zephyr · #68313", url=ISSUE,
                title="前 32 字节全对，为什么接下来再也收不到？",
                summary="Zephyr 的异步串口 Shell 来不及归还缓冲区。接收停止后，驱动的一次成功返回让应用错过了重启机会。",
                metric="后续短包读出长度", unit="B", runs=runs,
                setup="主机执行 STM32 串口驱动、异步缓冲管理和 Shell 的接收代码。用四块各 8 字节的缓冲区重建原帖的耗尽条件，再送 7 字节。容量、载荷与调度为程序构造。",
                conclusion="上游修复 #69038 让迟到的请求返回 −EACCES。原有 Shell 随即重启接收。提前消费时，两版都能继续读到数据。")

