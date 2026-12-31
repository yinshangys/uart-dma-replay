"""Account for the pinned F103 HAL/FreeRTOS SRAM benchmark, without hardware.

Build a symbol-bearing SRAM ELF only in a temporary directory. Its loadable
bytes must match image.json exactly before any symbol sizes are reported.
A separate, unlinked Cortex-M3 object supplies the target ABI sizeof values.
No file for programming Flash is produced.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory

from footprint import ELF, SECTION
from . import build, sdk

SYMBOL = struct.Struct("<IIIBBH")
HERE = Path(__file__).resolve().parent
PROBES = {
    "receiver": "udr_receiver", "adapter": "udr_cube", "port": "udr_port",
    "ring": "((udr_cube *)0)->ring", "slots": "((udr_cube *)0)->slots",
    "scratch": "((udr_cube *)0)->scratch", "uart_ref": "((udr_cube *)0)->uart",
    "owner": "((udr_cube *)0)->owner", "blocked": "((udr_cube *)0)->blocked",
    "io": "udr_receiver_io", "handle": "((udr_receiver *)0)->uart",
    "tcb": "StaticTask_t", "stack": "((udr_receiver *)0)->stack",
    "uart": "UART_HandleTypeDef", "dma": "DMA_HandleTypeDef",
    "idle_stack": "StackType_t[configMINIMAL_STACK_SIZE]",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sections(raw):
    header = ELF.unpack_from(raw)
    require(header[0][:7] == b"\x7fELF\x01\x01\x01" and header[2] == 40 and
            header[11] == SECTION.size, "expected ARM ELF32 little-endian")
    rows = [SECTION.unpack_from(raw, header[6]+i*SECTION.size) for i in range(header[12])]

    def contents(i):
        off, n = rows[i][4:6]
        require(off+n <= len(raw), "truncated ELF section")
        return raw[off:off+n]

    names = contents(header[13])
    name = [names[row[0]:].split(b"\0", 1)[0].decode("ascii") for row in rows]
    return rows, name, contents


def symbols(raw):
    """Independent symbol sizes, grouping only non-overlapping named objects."""
    rows, names, contents = sections(raw)
    table = names.index(".symtab")
    strings = contents(rows[table][6])
    groups = {key: {} for key in (".text", ".data", ".bss")}
    ranges = {key: [] for key in groups}
    for offset, addr, size, kind, _, section in SYMBOL.iter_unpack(contents(table)):
        typ = kind & 15
        if not size or typ not in (1, 2) or section >= len(names):
            continue
        group = names[section]
        if group not in groups:
            continue
        key = strings[offset:].split(b"\0", 1)[0].decode("utf-8")
        if typ == 2:
            addr &= ~1  # Thumb function pointer
        base, _, length = rows[section][3:6]
        require(base <= addr < addr+size <= base+length, f"bad symbol {key}")
        require(key not in groups[group], f"duplicate symbol {key}")
        ranges[group].append((addr, addr+size))
        groups[group][key] = size
    for intervals in ranges.values():
        spans = sorted(intervals)
        require(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), "overlapping symbols")
    return groups


def compile_sizes(zig, includes, tmp):
    probe, obj = tmp/"sizes.c", tmp/"sizes.o"
    expressions = ",\n".join("sizeof("+expr+")" for expr in PROBES.values())
    probe.write_text('#include "receiver.h"\n'
                     '__attribute__((section(".udr_sizes"), used))\n'
                     'const uint32_t sizes[] = {\n'+expressions+'\n};\n', encoding="ascii")
    # Same target and configuration; use ELF rather than LTO IR for the data.
    flags = [s for s in build.FLAGS if not s.startswith("-Wl,")
             and s not in ("-flto", "-nostdlib")]
    subprocess.run([zig, "cc", *flags, *includes, "-c", probe, "-o", obj],
                   cwd=build.ROOT, check=True)
    _, names, contents = sections(obj.read_bytes())
    values = struct.unpack(f"<{len(PROBES)}I", contents(names.index(".udr_sizes")))
    return dict(zip(PROBES, values))


def link(zig, includes, root, tmp):
    target = tmp/"symbols.elf"
    flags = ["-gline-tables-only" if f == "-g0" else f for f in build.FLAGS]
    app, kernel = build.INTEGRATION, build.KERNEL
    command = [zig, "cc", *flags, *includes, build.HERE/"cube.c", app/"cube_rx.c",
               app/"receiver.c", "bench/freertos_support/memory.c",
               root/"f1hal/stm32f1xx_hal_uart.c", root/"f1hal/stm32f1xx_hal_dma.c",
               root/"f1rtos/port.c", kernel/"tasks.c", kernel/"list.c", kernel/"queue.c",
               "-o", target]
    subprocess.run(command, cwd=build.ROOT, check=True)
    return target.read_bytes()


def account(raw, sizes):
    pin = json.loads((HERE/"image.json").read_bytes())
    image, layout = build.payload(raw)
    require(hashlib.sha256(image).hexdigest() == pin["sha256"] and
            len(image) == pin["bytes"] and pin["bss"] == layout["bss"] and
            pin["msp"] == layout["msp"], "linked payload differs from tested firmware")
    groups = symbols(raw)
    bss = groups[".bss"]
    require(all(bss[k] == sizes[s] for k, s in (
        ("worker", "receiver"), ("uart", "uart"), ("dma", "dma"),
        ("vApplicationGetIdleTaskMemory.uxIdleTaskStack", "idle_stack"),
        ("vApplicationGetIdleTaskMemory.xIdleTaskTCB", "tcb"))), "sizeof vs linked RAM")
    fields = {
        "receiver": ("adapter", "io", "handle", "tcb", "stack"),
        "adapter": ("port", "ring", "slots", "scratch", "uart_ref", "owner", "blocked")
    }
    for group, members in fields.items():
        require(sizes[group] == sum(sizes[k] for k in members), f"unexpected ABI padding in {group}")

    loaded = {k: layout["sections"][k][1] for k in (".vectors", ".text", ".data")}
    require(sum(loaded.values()) == len(image), "gaps in initialized sections")
    static = loaded[".data"] + layout["bss"]
    ram = dict(receiver=bss["worker"], hal_handles=bss["uart"]+bss["dma"],
               monitor=sum(bss[k] for k in ("mode", "target", "in_task", "started",
                                            "overhead", "t0", "delivered", "hashed")),
               idle_task=sizes["tcb"]+sizes["idle_stack"])
    ram["kernel_and_alignment"] = static - sum(ram.values())
    require(ram["kernel_and_alignment"] >= 0, "invalid RAM split")
    require(len(image) + layout["bss"] + sum(layout[k] for k in ("msp", "config", "report"))
            == 20 * 1024, "SRAM accounting mismatch")
    text = groups[".text"]
    named = {k: text[k] for k in ("consume", "irq", "HAL_UARTEx_RxEventCallback",
                                    "xTaskCreateStatic", "vTaskStartScheduler")}
    return dict(sha256=layout["sha256"], unit="bytes", flash_programmed=0,
                flash_equivalent=len(image), initialized_sections=loaded,
                example_text_symbols_after_lto=named, static_ram=static, static_split=ram,
                target_sizeof=sizes, sram_bench=dict(loaded=len(image), bss=layout["bss"],
                msp_reserved=layout["msp"], config=layout["config"], report=layout["report"]))


def measure(root, zig):
    with sdk.prepared(root) as source, TemporaryDirectory() as folder:
        includes = ["-I"+str(source/k) for k in ("f1hal", "cmsis", "f1cmsis", "f1rtos")]
        tmp = Path(folder)
        return account(link(zig, includes, source, tmp), compile_sizes(zig, includes, tmp))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, default=sdk.CACHE)
    parser.add_argument("--zig", default="zig")
    args = parser.parse_args()
    print(json.dumps(measure(args.sdk, args.zig), indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
