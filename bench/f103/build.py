"""Build the F103 peripheral test. Does not contact the probe."""
import argparse
import struct
import subprocess
from pathlib import Path

from footprint import ELF, PROGRAM, sections

ROOT = Path(__file__).resolve().parents[2]
BASE = 0x20000000


def extract(raw):
    layout = sections(raw)
    if layout.get(".capture") != (0x20003000, 384):
        raise ValueError("missing F103 report")
    h = ELF.unpack_from(raw)
    image = bytearray(8192)
    for i in range(h[10]):
        kind, offset, vaddr, addr, size, mem, _, _ = PROGRAM.unpack_from(raw, h[5]+i*32)
        if kind != 1:
            continue
        if not size and addr == 0x20003000 and mem == 384:
            continue
        if vaddr != addr or not BASE <= addr <= addr+mem <= BASE+len(image):
            raise ValueError("unexpected segment outside SRAM")
        image[addr-BASE:addr-BASE+size] = raw[offset:offset+size]
    sp, *handlers = struct.unpack_from("<32I", image)
    if sp != 0x20003000 or handlers[0] != h[4] or not all(
            v & 1 and BASE+128 <= v < BASE+layout[".text"][1] for v in handlers):
        raise ValueError("unexpected F103 vectors")
    return image


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--zig", default="zig")
    p.add_argument("mode", choices=("timer", "uart"))
    args = p.parse_args()
    folder = ROOT/"build"/("f103-"+args.mode)
    folder.mkdir(parents=True, exist_ok=True)
    flags = ["-target","thumb-freestanding-eabi","-mcpu=cortex_m3","-Oz","-g0",
             "-fno-lto","-ffreestanding","-fno-builtin","-nostdlib","-std=c11",
             "-Werror","-Wall","-Wextra","-ffunction-sections","-fdata-sections",
             "-Wl,--gc-sections","-Wl,-T,bench/f103/dma.ld","-Ifirmware"]
    if args.mode == "uart":
        flags.append("-DRX_BIAS")
    elf = folder/"dma.elf"
    subprocess.run([args.zig,"cc",*flags,"bench/f103/dma.c","-o",str(elf)],
                   cwd=ROOT, check=True)
    raw = elf.read_bytes()
    binary = folder/"firmware.bin"
    binary.write_bytes(extract(raw))
    print(binary, sections(raw))


if __name__ == "__main__":
    main()
