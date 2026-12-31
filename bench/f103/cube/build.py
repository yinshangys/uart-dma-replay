"""Build the STM32F103 SRAM bench with real HAL and FreeRTOS sources.

The SDK directory is an input, not a download target. No device access.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess

from footprint import ELF, PROGRAM, sections
from .sdk import CACHE, prepared

ROOT = Path(__file__).resolve().parents[3]
HERE = Path("bench/f103/cube")
INTEGRATION = Path("firmware/integration")
KERNEL = Path("vendor/FreeRTOS-Kernel")
BASE, SP, MAIL = 0x20000000, 0x20004EE0, 0x20004F00
FLAGS = [
    "-target", "thumb-freestanding-eabi", "-mcpu=cortex_m3",
    "-Oz", "-g0", "-flto", "-ffreestanding", "-fno-builtin", "-nostdlib", "-std=c11",
    "-Wall", "-Wextra", "-Werror", "-ffunction-sections", "-fdata-sections",
    "-Wl,--gc-sections", "-Wl,-T,"+str(HERE/"cube.ld"),
    "-DSTM32F103xB", "-DUSE_HAL_DRIVER",
    "-I"+str(HERE), "-Ifirmware", "-I"+str(INTEGRATION), "-Ibench/freertos_support",
    "-I"+str(KERNEL/"include"),
]


def payload(raw):
    layout = sections(raw)
    if layout.get(".vectors") != (BASE, 216) or layout.get(".capture") != (MAIL, 256):
        raise ValueError("wrong vector or report layout")
    end, bss = layout[".bss"]
    if not BASE < end < end+bss <= SP-1024:
        raise ValueError("invalid SRAM usage")
    header = ELF.unpack_from(raw)
    data = bytearray(end-BASE)
    for i in range(header[10]):
        kind, offset, va, pa, n, mem, _, _ = PROGRAM.unpack_from(raw, header[5]+i*PROGRAM.size)
        if kind != 1:
            continue
        if not n and va == pa == MAIL and mem == 256:
            continue
        if va != pa or not BASE <= va <= va+n <= end or va+mem > end+bss:
            raise ValueError("segment outside SRAM")
        data[va-BASE:va-BASE+n] = raw[offset:offset+n]
    vectors = struct.unpack_from("<54I", data)
    if vectors[:2] != (SP, header[4]) or not all(
            v & 1 and BASE+216 < v <= end for v in vectors[1:]):
        raise ValueError("unexpected exception vectors")
    return bytes(data), dict(loaded=len(data), bss=bss, msp=SP-end-bss, config=32,
                             report=256, sections=layout, sha256=hashlib.sha256(data).hexdigest())


def build(sdk, zig, out, hold=False):
    with prepared(sdk) as source:
        return _compile(source, zig, out, hold)


def _compile(sdk, zig, out, hold):
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    includes = ["-I"+str(sdk/k) for k in ("f1hal", "cmsis", "f1cmsis", "f1rtos")]
    elf = out/"cube.elf"
    command = [
        zig, "cc", *FLAGS, *(["-DUDR_HOLD"] if hold else []), *includes, HERE/"cube.c", INTEGRATION/"cube_rx.c",
        INTEGRATION/"receiver.c", "bench/freertos_support/memory.c",
        sdk/"f1hal/stm32f1xx_hal_uart.c", sdk/"f1hal/stm32f1xx_hal_dma.c",
        sdk/"f1rtos/port.c", KERNEL/"tasks.c", KERNEL/"list.c", KERNEL/"queue.c",
        "-o", elf,
    ]
    subprocess.run(command, cwd=ROOT, check=True)
    image, info = payload(elf.read_bytes())
    (out/"firmware.bin").write_bytes(image)
    (out/"layout.json").write_bytes((json.dumps(info, indent=2)+"\n").encode())
    return info


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, default=CACHE)
    parser.add_argument("--zig", default="zig")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--hold", action="store_true", help="separate masked IRQ experiment")
    args = parser.parse_args()
    folder = args.out or ROOT/"build"/("f103-hold" if args.hold else "f103-cube")
    print(build(args.sdk, args.zig, folder, args.hold))
