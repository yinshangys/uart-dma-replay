"""Build actual F4/G0 callback paths. Preserve the original v0.5 scheduler."""
from functools import lru_cache
import ctypes as ct

from engine import BUILD, ROOT, HT, TC, IDLE, U8, U16, capture, compile_lib, require, schedule
from ports.loader import pinned

HAL_FILES = {
    "g0": ("https://raw.githubusercontent.com/karlyamashita/Nucleo-G071RB_UART_DMA_Idle_Circular/"
           "2f8911bb90cf7a3647a579f52e17b5c887ce43b9/Drivers/STM32G0xx_HAL_Driver/Src/stm32g0xx_hal_uart.c",
           "286df00b6c6995f4953d740f4a86f3f3542dead1deab77266f393dca5dfe5812"),
    "f4": ("https://raw.githubusercontent.com/STMicroelectronics/stm32f4xx-hal-driver/"
           "fc6e7d820491b7bd42758024cdf07902caf4a9f8/Src/stm32f4xx_hal_uart.c",
           "a74ed3a9a13a4fcbaada9e6f88f7d4fcabe2a75852a6ce4c09f8d4314a2e851a"),
}
NATIVE = {"cube": "f4", "g071": "g0", "majerle": "ll"}


def function(src, signature):
    """Select an unindented function from the fixed, verified HAL inputs."""
    start = src.index(signature + "\n{")
    return src[start:src.index("\n}", start) + 2]


def idle_branch(src):
    marker = src.index("/* Check if DMA mode is enabled in UART */")
    start = src.index("    if (HAL_IS_BIT_SET(huart->Instance->CR3, USART_CR3_DMAR))", marker)
    end = src.index("\n    else\n    {\n      /* DMA mode not enabled */", start)
    return "static void idle_dma(UART_HandleTypeDef *huart)\n{\n" + src[start:end] + "\n}"


def branches(src):
    blocks = [function(src, f"static void {name}(DMA_HandleTypeDef *hdma)")
              for name in ("UART_DMAReceiveCplt", "UART_DMARxHalfCplt")]
    return "\n".join([*blocks, idle_branch(src)])


@lru_cache(None)
def build_hal(label, offline=False):
    url, digest = HAL_FILES[label]
    folder = BUILD / "ports" / label
    folder.mkdir(parents=True, exist_ok=True)
    src = pinned(BUILD / (label + ".c"), url, digest, offline)
    return compile_hal(label, src, folder, "native_" + label)


def compile_hal(label, src, folder, target):
    """Compile callback paths from an already pinned F4 or G0 source."""
    require(label in HAL_FILES, "unsupported HAL family")
    (folder / "branches.inc").write_text(branches(src), encoding="utf-8")
    # Adapt only our register stub to the F4 stream layout. Source slices stay intact.
    shim = (ROOT / "hal_probe.c").read_text(encoding="utf-8")
    if label == "f4":
        shim = shim.replace("uint32_t CCR, CR1, CR3;", "uint32_t CR, CR1, CR3;")
        shim = shim.replace("uint16_t remaining;", "uint16_t remaining;\n    struct { int Mode; } Init;")
        shim = shim.replace("DMA_CCR_CIRC = 1,", "DMA_SxCR_CIRC = 1, DMA_CIRCULAR = 1,")
        shim = shim.replace(".CCR = DMA_CCR_CIRC", ".CR = DMA_SxCR_CIRC")
        shim = shim.replace("&dma_regs, &uart, n }", "&dma_regs, &uart, n, {DMA_CIRCULAR} }")
    path = folder / ("probe_" + label + ".c")
    path.write_text(shim, encoding="utf-8")
    app = compile_lib(path, target, folder)
    app.hal_reset.argtypes, app.hal_reset.restype = [U16], None
    app.hal_event.argtypes, app.hal_event.restype = [U8, U16], ct.c_int
    return app


def paired(case, name, offline=False, idle_first=False):
    """Optional IDLE-first is a counterfactual when both interrupts are pending."""
    label = NATIVE[name]
    if not idle_first:
        steps = schedule(case)
    else:
        steps = sorted(schedule(case), key=lambda row: (row[0], row[1] != IDLE))
    lib = None if label == "ll" else build_hal(label, offline)
    if lib:
        lib.hal_reset(case.ring)
    events = []
    for at, kind in steps:
        rem = case.ring - at % case.ring
        pos = lib.hal_event(kind, rem) if lib else (at % case.ring or case.ring)
        # In this G0 release an exact lap can end without a separate IDLE callback.
        if label == "g0" and kind == IDLE and rem == case.ring:
            require(pos == -1, "unexpected G0 end-of-ring notification")
            continue
        require(1 <= pos <= case.ring, "missing or invalid callback")
        if lib:
            expected = {HT: case.ring // 2, TC: case.ring, IDLE: at % case.ring or case.ring}
            require(pos == expected[kind], f"{label} output differs from its documented event model")
        events.append((at, kind, pos))
    return events
