"""ST C5 #15. A successful receive restart can be undone by the caller."""
import ctypes as ct
import difflib
from functools import lru_cache
import hashlib
from pathlib import Path
import re
import struct

from engine import BUILD, compile_lib, require
from incidents import match
from ports.events import function
from ports.loader import pinned

REPO = "STMicroelectronics/stm32c5xx-drivers"
ISSUE = f"https://github.com/{REPO}/issues/15"
CACHE = BUILD / "incidents" / "c5"
RESULT = Path(__file__).with_name("result.json")
UART = "hal/stm32c5xx_hal_uart.c"
DEF = "hal/stm32c5xx_hal_def.h"
PINS = {
    "reported": dict(commit="7bbce49b0a50f70b3ed705061d74bdbaf508d51b",
                     uart="bacbdb4c890d08e184eb3ba2dd23c0b5fc8a1a0f8ae4979a56f7887f97f47633",
                     header="44149fa34fae22a75c3cfdf6607c5047d9f01141ba683b9b905c953ca31fb338"),
    "current": dict(commit="f048b294b326c05be9ec46ed3f8e6f5fc0edf138",
                    uart="d134c52c2129db9244f5f11697c1c3ffaee36d636298e015990baa77a204618d",
                    header="a87a278e15daf04ea8aaff5387b4af86ca31372cece6e9eb7583cadd53c05348"),
}
PROPOSED = "deb7e0e4328292944e54fa98f341cfcf525e4b3c303bd8c2004e1ba13e633bfe"
VERSIONS = (*PINS, "proposed")
MODES = ("IDLE", "RTO", "CM")
FIELDS = ("first", "event", "active_entry", "busy", "active_return", "active_exit",
          "second", "callbacks", "flushed", "unserved", "data_error", "second_event")
U32 = ct.c_uint32


class Observed(ct.Structure):
    _fields_ = [(key, U32) for key in FIELDS]


def _proposal(src):
    """Recreate the change suggested by the reporter, not an upstream revision."""
    key = "          huart->p_rx_cplt_callback(huart, nb_rx_data, rx_type);"
    require(src.count(key) == 1, "unexpected C5 completion callback")
    start = src.rindex("          LL_USART_DisableIT_CR1(p_uartx, it_to_clear);", 0, src.index(key))
    start = src.index("\n", start) + 1
    line = "          huart->rx_state = HAL_UART_RX_STATE_IDLE;\n"
    end = src.index(line, start)
    updated = src[:start] + line + src[start:end] + src[end + len(line):]
    require(hashlib.sha256(updated.encode()).hexdigest() == PROPOSED, "unexpected C5 candidate")
    return updated


def _select(src, name):
    sig = re.search(r"^(?:static )?(?:void|hal_status_t) " + name + r"\([^;{}]+?\)(?=\n\{)", src, re.M)
    require(sig is not None, "missing C5 function " + name)
    return function(src, sig.group(0))


def _extract(src, header):
    # Retain RX dispatch, mode selection and non-DMA completion. No error,
    # wakeup or transmit interrupts are injected by this narrow fixture.
    irq = _select(src, "HAL_UART_IRQHandler")
    dispatch = irq[:irq.index("  /* If some errors occur */")]
    event = irq[irq.index("  if (reception_type != HAL_UART_RX_STANDARD)"):
                irq.index("  /* UART wakeup from Stop mode interrupt")]
    rx = dispatch + "  (void)error_code; (void)cr2_its;\n" + event + "}\n"
    macro = header.index("#define HAL_CHECK_UPDATE_STATE")
    begin = header.rindex("#if defined(USE_HAL_CHECK_PROCESS_STATE)", 0, macro)
    stop = header.index("#endif /* USE_HAL_CHECK_PROCESS_STATE == 1 */", macro)
    check = header[begin:header.index("\n", stop)]
    # Only widen the ARM address casts for the host. Model an uncontended store.
    require(check.count("(uint32_t)&") == 2, "unexpected C5 state macro")
    check = check.replace("(uint32_t)&", "(uintptr_t)&")
    functions = ("UART_RxISR_8BIT", "UART_Start_Receive_IT", "HAL_UART_ReceiveToIdle_IT",
                 "HAL_UART_ReceiveUntilTMO_IT", "HAL_UART_ReceiveUntilCM_IT")
    return "\n\n".join([check, *(_select(src, k) for k in functions), rx])


@lru_cache(None)
def _compile(name, body, checked, registered):
    label = f"{name}_{checked}_{registered}"
    folder = CACHE / label
    folder.mkdir(exist_ok=True, parents=True)
    conf = (f"#define USE_HAL_CHECK_PROCESS_STATE {checked}\n"
            f"#define USE_HAL_UART_REGISTER_CALLBACKS {registered}\n"
            "#define USE_HAL_CHECK_PARAM 1\n")
    (folder / "config.inc").write_bytes(conf.encode())
    (folder / "receive.inc").write_bytes(body.encode())
    lib = compile_lib(Path(__file__).with_name("probe.c"), "c5_15_" + label, folder)
    lib.c5_pair.argtypes = [U32] * 5 + [ct.POINTER(Observed)]
    lib.c5_pair.restype = ct.c_int
    return lib


def _libraries(offline):
    def get(tag, path, field):
        pin = PINS[tag]
        return pinned(CACHE / tag / Path(path).name,
                      f"https://raw.githubusercontent.com/{REPO}/{pin['commit']}/{path}",
                      pin[field], offline)
    sources = {tag: (get(tag, UART, "uart"), get(tag, DEF, "header")) for tag in PINS}
    current, header = sources["current"]
    candidate = _proposal(current)
    sources["proposed"] = (candidate, header)
    delta = difflib.unified_diff(current.splitlines(True), candidate.splitlines(True),
                                 "a/" + UART, "b/" + UART)
    (CACHE / "issue15-local.patch").write_bytes("".join(delta).encode())
    return {(tag, c, r): _compile(tag, _extract(src, hdr), c, r)
            for tag, (src, hdr) in sources.items() for c in (0, 1) for r in (0, 1)}


def _observe(lib, mode, deferred, n, a, b):
    o = Observed()
    rc = lib.c5_pair(mode, n, a, b, deferred, ct.byref(o))
    require(rc == 0, f"C5 probe failed at mode={mode}, lengths={a}/{b}, rc={rc}")
    return tuple(getattr(o, f) for f in FIELDS)


def _expected(tag, checked, registered, mode, deferred, n, a, b):
    # A full buffer takes the normal TC route. Delayed rearm runs after
    # the ISR and cannot be reset by it. Callback selection is immaterial.
    entered_active = tag != "proposed" and a < n
    fails = entered_active and not deferred
    busy = fails and checked
    # Success sets ACTIVE. HAL_BUSY leaves the earlier ACTIVE state untouched.
    return (a, mode if a < n else 0, int(entered_active), int(busy),
            1, int(not deferred and not fails),
            0 if fails else b, 1 if fails else 2, b if fails and not busy else 0,
            b if busy else 0, 0, mode if not fails and b < n else 0)


def _row(observe, tag, checked, registered, mode, deferred):
    digest = hashlib.sha256()
    trials = missed = busy = flush = 0
    for n in (4, 16, 32):
        for a in range(1, n + 1):
            for b in range(1, n + 1):
                obs = observe(tag, checked, registered, mode, deferred, n, a, b)
                digest.update(struct.pack("<15I", n, a, b, *obs))
                trials += 1
                missed += obs[6] != b
                busy += obs[3]
                flush += obs[8]
                if n == 16 and b == 3 and a in (3, 16):
                    if a == 3:
                        sample = dict(zip(FIELDS, obs))
                    else:
                        full = dict(zip(FIELDS, obs))
    return dict(version=tag, checked=checked, registered=registered, mode=MODES[mode - 1],
                deferred=deferred, trials=trials, missing_second=missed, busy=busy,
                flushed_bytes=flush, sample=sample, full_control=full, sweep_sha256=digest.hexdigest())


def _report(observe):
    return dict(schema="uart-dma/c5-15/v1", issue=ISSUE, paths=[UART, DEF],
                revisions={k: dict(v) for k, v in PINS.items()}, proposal_sha256=PROPOSED,
                cases=[_row(observe, t, c, r, m, d) for t in VERSIONS
                       for c in (0, 1) for r in (0, 1) for m in (1, 2, 3) for d in (0, 1)])


def check(data):
    match(data, _report(_expected), "STM32C5 #15")


def run(offline=False):
    libs = _libraries(offline)
    data = _report(lambda t, c, r, *args: _observe(libs[t, c, r], *args))
    check(data)
    return data


def trace(row):
    """Translate an immediate-rearm C5 sample into public observation fields."""
    from incidents.rearm import SCHEMA
    require(row["deferred"] == 0, "rearm must occur within the callback")
    s = row["sample"]
    return dict(schema=SCHEMA, at_callback="active" if s["active_entry"] else "idle",
                restart="busy" if s["busy"] else "ok",
                after_restart="active" if s["active_return"] else "idle",
                after_irq="active" if s["active_exit"] else "idle",
                expected_next=3, reported_next=s["second"])


def examples(data):
    for row in data["cases"]:
        if row["mode"] != "IDLE" or row["deferred"] or row["registered"]:
            continue
        if row["version"] == "current":
            yield "busy" if row["checked"] else "reset", trace(row)
        elif row["version"] == "proposed" and not row["checked"]:
            yield "proposal", trace(row)


def card(data):
    rows = {(row["version"], row["checked"], row["deferred"]): row for row in data["cases"]
            if row["mode"] == "IDLE" and not row["registered"]}
    runs = []
    for key, label in [(("current", 0, 0), "主线 · 默认配置"),
                       (("current", 1, 0), "主线 · 开启状态检查"),
                       (("current", 0, 1), "主线 · 中断退出后重启"),
                       (("proposed", 0, 0), "本地验证 · 原帖建议")]:
        row = rows[key]
        s = row["sample"]
        delayed = bool(row["deferred"])
        steps = [
            ["发送第一帧", "AAA", "接收区可容纳 16 字节。收到 3 字节后线路空闲，进入完成回调。"],
            ["进入回调", "ACTIVE" if s["active_entry"] else "IDLE",
             "第一帧已经结束，驱动却仍标记为接收中。" if s["active_entry"] else
             "按原帖的建议，调用回调前先把旧接收置为空闲。"],
        ]
        arm = ["重新启动接收", "HAL_BUSY" if s["busy"] else "HAL_OK",
               "状态检查发现旧接收仍为 ACTIVE，拒绝本次重启。" if s["busy"] else
               "启动函数执行完毕，此时接收状态为 ACTIVE。"]
        leave = ["退出中断", "ACTIVE" if s["active_exit"] else "IDLE",
                 "应用还没有请求新接收，此时空闲符合预期。" if delayed else
                 "驱动没有再改写状态，新接收继续等待字节。" if s["active_exit"] else
                 "旧接收结束时才写入 IDLE，回调里的重启请求已被拒绝。" if s["busy"] else
                 "驱动在回调之后写入 IDLE，把刚成功重启的接收状态覆盖了。"]
        steps.extend([leave, arm] if delayed else [arm, leave])
        steps.append(["发送第二帧 BBB", f"回调交付 {s['second']} B",
                      "第二帧的三个字节按顺序读出，又收到一次完成通知。" if s["second"] else
                      "接收中断没有重新使能，三个字节均未进入接收处理程序。" if s["busy"] else
                      "每个字节都触发了中断。处理函数发现状态空闲，逐次请求清除接收数据。"])
        runs.append(dict(label=label, value=s["second"], expected=3, steps=steps,
                         note=f"本组 {row['trials']:,} 对帧长度中，{row['missing_second']:,} 对未交付第二帧。"
                              "第一帧刚好填满时走另一条完成路径，两帧都能读到。"))
    return dict(id="c5", project="STM32C5 · #15", url=ISSUE,
                title="重启接收返回成功，为什么第二帧还是丢了？",
                summary="连续发送 AAA 和 BBB，中间留出空闲。观察首次完成回调执行前后，谁最后一次写了接收状态。",
                metric="第二帧交付长度", unit="B", runs=runs,
                setup="按原帖构造 16 字节缓冲区，在主机执行 HAL 2.2.0 的非 DMA 中断接收路径。模拟 8 位接收，关闭 FIFO，比较立即重启与延后重启。",
                conclusion="原帖建议在通知应用前先结束旧接收。我们对照了 2.1.0、2.2.0 和本地修改版。状态检查和回调注册开关均已覆盖，尚未上板。")
