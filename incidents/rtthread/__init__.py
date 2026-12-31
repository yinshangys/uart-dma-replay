"""RT-Thread #6547. Compare the notification lengths for a cold DMA ring."""
import ctypes as ct
from functools import lru_cache
import hashlib
from pathlib import Path
import struct

from engine import BUILD, Case, HT, NAMES, U16, compile_lib, require, schedule
from incidents import match
from ports.events import function
from ports.loader import pinned

REPO = "RT-Thread/rt-thread"
ISSUE = f"https://github.com/{REPO}/pull/6547"
PATH = "bsp/stm32/libraries/HAL_Drivers/drv_usart.c"
CACHE = BUILD / "incidents" / "rtthread"
RESULT = Path(__file__).with_name("result.json")
PINS = {
    "before": ("5f7d9b3e0e905b6d17629d7c452e0358d5c24127",
               "cb665459d6b90c158c34cac9177abb98052c7373225b248ad9e0b949b7af20bf"),
    "after": ("9c6d8d96ce57ea1387a621e7245ad0a99be7c5ed",
              "6c424420a017840ad0e6bf66e14b4fcf09bf878a9fba863bd640f453c1dba3b2"),
}


def _extract(src):
    init = function(src, "static rt_err_t stm32_configure(struct rt_serial_device *serial, struct serial_configure *cfg)")
    start = init.index("    if (!(serial->parent.open_flag & RT_DEVICE_OFLAG_OPEN))")
    stop = init.index("\n#endif", start)
    require("dma_recv_isr(serial, UART_RX_DMA_IT_IDLE_FLAG);" in src, "missing RT-Thread IDLE route")
    return "\n\n".join((
        "static void configure_rx(struct stm32_uart *uart, struct rt_serial_device *serial,\n"
        "                         struct serial_configure *cfg)\n{\n    (void)cfg;\n" + init[start:stop] + "\n}",
        function(src, "static void dma_recv_isr(struct rt_serial_device *serial, rt_uint8_t isr_flag)"),
        function(src, "void HAL_UART_RxHalfCpltCallback(UART_HandleTypeDef *huart)"),
        function(src, "void HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart)"),
    )) + "\n"


@lru_cache(None)
def _compile(label, selected):
    folder = CACHE / label
    (folder / "branches.inc").write_bytes(selected.encode())
    lib = compile_lib(Path(__file__).with_name("probe.c"), "rtt6547_" + label, folder)
    lib.rtt_replay.argtypes = [U16, U16] + [ct.POINTER(U16)] * 3
    lib.rtt_replay.restype = ct.c_int
    return lib


def _capture(lib, ring, events):
    count = len(events)
    irq = (U16 * count)(*(kind for at, kind in events))
    ndtr = (U16 * count)(*(ring - at % ring for at, kind in events))
    words = (U16 * (1 + count * 2))()
    require(lib.rtt_replay(ring, count, irq, ndtr, words) == 0, "RT-Thread probe failed")
    return tuple(words)


def _oracle(label, ring, events):
    """Use absolute progress. A cold old ring first synchronizes on a nonzero
    cursor at IDLE or a delayed TC. Only a partial lap is visible then."""
    cold = label == "before"
    saved = 0 if cold else ring
    words = [saved]
    previous = 0
    for at, kind in events:
        if cold:
            delta = 0 if kind == HT else at % ring
        else:
            delta = at - previous
        if delta:
            saved = ring - at % ring
            previous = at
            cold = False
        words.extend((delta, saved))
    return tuple(words)


def _sweep(observe, label, ring, route):
    digest = hashlib.sha256()
    short = early_miss = 0
    start = {"single": 1, "split": ring, "late_tc": ring + 1}[route]
    for length in range(start, 2 * ring + 1):
        q = ring // 4
        bursts = (q, length - q) if route == "split" else (length,)
        case = Case(ring, bursts, delay=int(route == "late_tc"))
        events = tuple(schedule(case))
        words = observe(label, ring, events)
        reported = sum(words[1::2])
        short += int(reported < length)
        early_miss += int(events[0][1] == HT and words[1] == 0)
        digest.update(struct.pack("<3H", length, len(events), words[0]))
        for (at, irq), count, saved in zip(events, words[1::2], words[2::2]):
            digest.update(struct.pack("<4H", at, irq, count, saved))
        if length == ring + q:
            sample = dict(bursts=list(bursts), initial=words[0], total=reported,
                          events=[dict(at=at, irq=NAMES[kind], ndtr=ring - at % ring,
                                       reported=n, saved=left)
                                  for (at, kind), n, left in zip(events, words[1::2], words[2::2])])
    return dict(version=label, ring=ring, route=route, first=start, last=2 * ring,
                trials=2 * ring + 1 - start, short=short, missed_initial_ht=early_miss,
                sweep_sha256=digest.hexdigest(), sample=sample)


def _report(observe):
    return {"schema": "uart-dma/rtthread-6547/v1", "issue": ISSUE, "path": PATH,
            "revisions": {k: {"commit": rev, "sha256": sha} for k, (rev, sha) in PINS.items()},
            "cases": [_sweep(observe, tag, ring, route) for tag in PINS
                      for ring in (8, 128, 512) for route in ("single", "split", "late_tc")]}


def check(data):
    match(data, _report(_oracle), "RT-Thread #6547")


def run(offline=False):
    drivers = {}
    for tag, (rev, digest) in PINS.items():
        src = pinned(CACHE / tag / "drv_usart.c", f"https://raw.githubusercontent.com/{REPO}/{rev}/{PATH}",
                     digest, offline)
        drivers[tag] = _compile(tag, _extract(src))
    data = _report(lambda tag, n, events: _capture(drivers[tag], n, events))
    check(data)
    return data


def card(data):
    rows = {(r["version"], r["route"]): r for r in data["cases"] if r["ring"] == 128}
    runs = []
    for version, route, label in (("before", "single", "修复前 · 连发"),
                                  ("after", "single", "修复后 · 连发"),
                                  ("before", "split", "修复前 · 提前停顿")):
        row = rows[version, route]
        sample = row["sample"]
        cold = sample["initial"] == 0
        steps = [["首次配置", f"保存余量 {sample['initial']} B",
                  "硬件准备接收 128 字节。旧版将软件记录置零。" if cold else
                  "首次启动，软件记录与 DMA 计数器都从 128 开始。"]]
        for e in sample["events"]:
            n = e["reported"]
            if cold and e["irq"] == "HT":
                note = "剩余 64 不小于保存的 0。半满中断到达，驱动没有上报，保存值仍为 0。"
            elif cold and e["irq"] == "TC":
                note = "计数器重载至 128。驱动算得 128 + 0 − 128 = 0，首圈没有通知。"
            else:
                note = f"DMA 还剩 {e['ndtr']} 字节。驱动记录更新为 {e['saved']}。"
            steps.append([f"{e['irq']} · 到达 {e['at']} B", f"上报 {n} B", note])
            if n:
                cold = False
        note = (f"将前 32 字节单独发送，IDLE 先校准了旧版的计数。"
                if route == "split" else "同一连续输入，DMA 每满一圈立即重载。")
        note += f"扫描 {row['first']} 至 {row['last']} 字节，共 {row['short']} 个长度上报不足。"
        runs.append(dict(label=label, value=sample["total"], expected=sum(sample["bursts"]),
                         steps=steps, note=note))
    return dict(id="rtthread", project="RT-Thread · #6547", url=data["issue"],
                title="首包连发 160 字节，为什么只上报 32？",
                summary="同一批数据，中间停一次就能收齐通知。比较首次配置时保存的 DMA 剩余量。",
                metric="累计上报长度", unit="B", runs=runs,
                setup="按公开问题构造 128 字节循环缓冲区。主机模拟 DMA 剩余计数，执行 RT-Thread 的配置分支、半满及完成回调和接收中断处理。统计串口层收到的长度。",
                conclusion="旧版首次半满时没有上报，首圈结束也未补报。修复把初始余量设为缓冲区容量。主机观测到的是驱动通知，未运行应用读任务。")
