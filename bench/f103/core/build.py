"""Build the six existing receive-component tests for SRAM. No hardware access."""
import argparse
import hashlib
from pathlib import Path
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from engine import require
from footprint import ELF, PROGRAM, SECTION, sections

BASE, RAM, FILL = 0x20000000, 8192, 0xA5
RESULT_ADDR = 0x200018C0
EXPECTED = (0x50415353, 0, 130782, 4096, 0)
FLAGS = ("-target", "thumb-freestanding-eabi", "-mcpu=cortex_m3",
         "-Oz", "-fno-lto", "-g", "-std=c11", "-ffreestanding", "-fno-builtin",
         "-nostdlib", "-Wall", "-Wextra", "-Werror", "-ffunction-sections",
         "-fdata-sections", "-Wl,--gc-sections", "-Wl,-T,bench/f103/core/m3.ld",
         "-Ifirmware")


def source():
    """Replace only host dependencies. Keep all six test bodies and assertions."""
    text = (ROOT / "firmware/examples/test_port.c").read_text(encoding="utf8")
    check = (r'#define CHECK(x) do { if (!(x)) { fprintf(stderr, '
             r'"check failed at line %d: %s\n", __LINE__, #x); exit(1); } } while (0)')
    changes = [
        ("#include <stdio.h>", ""),
        ("#include <stdlib.h>", ""),
        ("#include <string.h>", ""),
        (check, """static volatile unsigned result[5] __attribute__((used));
static void fail(unsigned line) { result[1]=line; result[0]=0xBAD00001u; for (;;) {} }
#define CHECK(x) do { if (!(x)) fail(__LINE__); } while(0)"""),
        (r'printf("mixed IDLE: %u bytes, %u frames\n", total, next_seq);',
         "result[2]=total; result[3]=next_seq; result[4]=p.output.gaps;"),
        ('puts("port API checks passed");', "result[0]=0x50415353u;")
    ]
    for old, new in changes:
        require(text.count(old) == 1, f"unexpected test_port.c: {old}")
        text = text.replace(old, new)
    return text + "\n" + (HERE / "startup.inc").read_text(encoding="ascii")


def result_address(raw, header, bss):
    """Get the test mailbox from the ELF symbol table, independent of code size."""
    headers = [SECTION.unpack_from(raw, header[6] + i * SECTION.size)
               for i in range(header[12])]
    found = []
    for section in headers:
        if section[1] != 2:  # SHT_SYMTAB
            continue
        _, _, _, _, offset, length, link, _, _, stride = section
        require(stride == 16 and link < len(headers) and length % stride == 0
                and offset + length <= len(raw), "bad symbol table")
        start, count = headers[link][4:6]
        require(start + count <= len(raw), "bad string table")
        for pos in range(offset, offset + length, stride):
            key, addr, size = struct.unpack_from("<III", raw, pos)
            if key + 7 <= count and raw[start+key:start+key+7] == b"result\0":
                require(size == 20 and addr % 4 == 0 and bss[0] <= addr
                        and addr + size <= sum(bss), "bad result buffer")
                found.append(addr)
    require(len(found) == 1, "missing or duplicate result symbol")
    return found[0]


def image(raw):
    parts = sections(raw)
    require(set(parts) == {".text", ".data", ".bss"} and parts[".text"][0] == BASE,
            "unexpected section layout")
    header = ELF.unpack_from(raw)
    end = max(a + n for a, n in parts.values())
    require(end <= BASE + RAM - 1024, "less than 1 KiB left for the stack")
    data = bytearray([FILL]) * RAM
    ranges = []
    for i in range(header[10]):
        kind, off, addr, phys, n, mem, _, _ = PROGRAM.unpack_from(
            raw, header[5] + i * PROGRAM.size)
        if kind != 1:
            continue
        require(addr == phys and BASE <= addr < addr + mem <= end
                and all(addr + mem <= a or addr >= b for a, b in ranges),
                "overlapping or non-SRAM segment")
        ranges.append((addr, addr + mem))
        data[addr-BASE:addr-BASE+n] = raw[off:off+n]
    sp, pc, *traps = struct.unpack_from("<16I", data)
    require(sp == BASE + RAM and pc == header[4] and len(set(traps)) == 1
            and all(v & 1 and BASE + 64 <= v-1 < sum(parts[".text"])
                    for v in [pc, *traps]), "bad startup vectors")
    require(result_address(raw, header, parts[".bss"]) == RESULT_ADDR,
            "result address changed; use Zig 0.13.0 or review the SRAM layout")
    return data, RESULT_ADDR, end, parts[".text"][1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zig", default="zig", help="path to the Zig executable")
    parser.add_argument("--out", type=Path, default=ROOT / "build/f103-core")
    parser.add_argument("--qemu", metavar="EXE", help="also run qemu-system-arm")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    src, elf = out / "test_m3.c", out / "m3.elf"
    src.write_text(source(), encoding="ascii")
    subprocess.run([args.zig, "cc", *FLAGS, str(src), "-o", str(elf)],
                   cwd=ROOT, check=True)
    ram, res, end, text_size = image(elf.read_bytes())
    (out / "vectors.bin").write_bytes(ram[:64])
    (out / "emulated_sram.bin").write_bytes(ram)
    sp, pc = struct.unpack_from("<II", ram)
    print(f"MSP {sp:#x}, reset {pc:#x}, result {res:#x}, stack reserve {sp-end} B")
    print("8 KiB SRAM image SHA-256", hashlib.sha256(ram).hexdigest())
    if args.qemu:
        from emulate import run
        run(args.qemu, out, ram, BASE, res, end, text_size, FILL, EXPECTED)


if __name__ == "__main__":
    main()
