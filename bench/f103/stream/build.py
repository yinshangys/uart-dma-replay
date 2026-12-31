"""Build the F103 peripheral test. Does not contact the probe."""
import argparse
import struct
import subprocess
from pathlib import Path

from footprint import ELF, PROGRAM, sections

ROOT = Path(__file__).resolve().parents[3]
BASE = 0x20000000


def extract(raw):
    layout = sections(raw)
    if layout.get(".capture") != (0x20004000, 384):
        raise ValueError("missing F103 report")
    h = ELF.unpack_from(raw)
    image = bytearray(8192)
    for i in range(h[10]):
        kind, offset, vaddr, addr, size, mem, _, _ = PROGRAM.unpack_from(raw, h[5]+i*32)
        if kind != 1:
            continue
        if not size and addr == 0x20004000 and mem == 384:
            continue
        if vaddr != addr or not BASE <= addr <= addr+mem <= BASE+len(image):
            raise ValueError("unexpected segment outside SRAM")
        image[addr-BASE:addr-BASE+size] = raw[offset:offset+size]
    sp, *handlers = struct.unpack_from("<54I", image)
    if sp != 0x20003fe0 or handlers[0] != h[4] or not all(
            v & 1 and BASE+216 <= v < BASE+layout[".text"][1] for v in handlers):
        raise ValueError("unexpected F103 vectors")
    return image


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--zig", default="zig")
    variant = p.add_mutually_exclusive_group()
    variant.add_argument("--soak", action="store_true", help="build the fixed 10,747,904 B experiment")
    variant.add_argument("--external", action="store_true", help="build the RX-only image with no stimulus")
    variant.add_argument("--edges", action="store_true", help="measure falling edges on PA10 using TIM1")

    variant.add_argument("--endurance", action="store_true", help="external 1 MBd, 16-bit sequence wrap")
    variant.add_argument("--idle", action="store_true", help="IDLE and DMA boundary experiments")
    args = p.parse_args()
    name = "edges" if args.edges else "external" if args.external else "soak" if args.soak else "stream"
    if args.endurance or args.idle:
        name = "endurance" if args.endurance else "idle"
    folder = ROOT/"build"/("f103-" + name)
    folder.mkdir(parents=True, exist_ok=True)
    flags = ["-target","thumb-freestanding-eabi","-mcpu=cortex_m3","-Os","-g0",
             "-fno-lto","-ffreestanding","-fno-builtin","-nostdlib","-std=c11",
             "-Werror","-Wall","-Wextra","-ffunction-sections","-fdata-sections",
             "-Wl,--gc-sections","-Wl,-T,bench/f103/stream/continuous.ld","-Ifirmware"]
    if args.soak:
        flags.append("-DSOAK")
    if args.endurance:
        flags.append("-DENDURANCE")
    if args.external or args.endurance:
        flags.append("-DEXTERNAL_RX")
    src = "bench/f103/external/timing.c" if args.edges else "bench/f103/stream/continuous.c"
    if args.idle:
        src = "bench/f103/idle/idle.c"
    elf = folder/(Path(src).stem + ".elf")
    subprocess.run([args.zig,"cc",*flags,src,"-o",str(elf)],
                   cwd=ROOT, check=True)
    raw = elf.read_bytes()
    binary = folder/"firmware.bin"
    binary.write_bytes(extract(raw))
    print(binary, sections(raw))


if __name__ == "__main__":
    main()
