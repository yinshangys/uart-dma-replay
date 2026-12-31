"""Explicit, local-only STM32F103C8 SRAM runs. No Flash commands or network servers."""
import argparse
import hashlib
import re
import struct
import subprocess
from pathlib import Path

from .check import IMAGES, check_case

ROOT = Path(__file__).resolve().parents[2]
BASE = 0x20000000
LAYOUT = {"core": (0x200018c0, 5, "core.bin", 0x20002000),
          "timer": (0x20003000, 96, "dma.bin", 0x20003000),
          "uart": (0x20003000, 112, "dma.bin", 0x20003000)}


def plan(case, image):
    if not re.fullmatch(r"(core|timer|uart)-r[1-3]", case):
        raise ValueError("expected <mode>-r1 through <mode>-r3")
    mode = case.split("-")[0]
    addr, count, filename, sp = LAYOUT[mode]
    if len(image) != 8192:
        raise ValueError("expected exactly 8 KiB")
    stack, entry = struct.unpack_from("<II", image)
    if stack != sp or not entry & 1 or not BASE + 64 <= entry < BASE + len(image):
        raise ValueError("unexpected M3 vector table")
    # The timer and jumper variants share an ABI. Never trust just the folder
    # name to decide whether the image will enable a GPIO output.
    if hashlib.sha256(image).hexdigest() != IMAGES[mode]:
        raise ValueError("wrong image or build changed; review it before updating the expected hash")
    # Stop before reset if the attached target changed. No bank programming, no
    # work area. Verify and read back all transferred bytes before executing.
    return [
        "gdb port disabled", "telnet port disabled", "tcl port disabled",
        "adapter speed 1000", "init", f"echo CASE={case}",
        "mdw 0xe000ed00 1", "mdw 0xe0042000 1", "mdh 0x1ffff7e0 1",
        "if {([lindex [read_memory 0xe000ed00 32 1] 0] & 0xff0ffff0) != 0x410fc230} {error WrongCore}",
        "if {([lindex [read_memory 0xe0042000 32 1] 0] & 0xfff) != 0x410} {error WrongDevice}",
        "if {[lindex [read_memory 0x1ffff7e0 16 1] 0] != 64} {error WrongSize}",
        "if {[read_memory 0 32 2] != [read_memory 0x08000000 32 2]} {error BootMapping}",
        "reset halt", "load_image firmware.bin 0x20000000 bin",
        "verify_image firmware.bin 0x20000000 bin", "dump_image readback.bin 0x20000000 8192",
        *([f"mww {addr:#x} 0"] if mode != "core" else []),
        "mww 0xe000ed08 0x20000000", f"reg msp {stack:#x}", "reg xpsr 0x01000000",
        f"resume {entry & ~1:#x}",
        "for {set i 0} {$i < 500} {incr i} {sleep 50; set state [lindex [read_memory "
        + hex(addr) + " 32 1] 0]; if {$state == 0x50415353 || $state == 0xbad00001} {break}}",
        "halt", f"mdw {addr:#x} {count}", "mdw 0xe000ed28 3",
        f"dump_image {filename} {addr:#x} {count*4}",
        "reset run", "sleep 100", "echo [stm32f1x.cpu curstate]", "shutdown"
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("case")
    parser.add_argument("--openocd", default="openocd")
    parser.add_argument("--out", type=Path, default=ROOT/"build"/"f103-runs")
    parser.add_argument("--execute", action="store_true",
                        help="reset the connected F103C8 and overwrite volatile SRAM")
    parser.add_argument("--pa10-free", action="store_true",
                        help="confirm that PA10 is disconnected")
    parser.add_argument('--f103c8', action='store_true', help='confirm the actual board marking')
    args = parser.parse_args(argv)
    mode = args.case.split("-")[0]
    if mode not in LAYOUT:
        parser.error("unknown mode")
    path = ROOT/"build"/("f103-" + mode)/("emulated_sram.bin" if mode == "core" else "firmware.bin")
    data = path.read_bytes()
    commands = plan(args.case, data)
    if not args.execute:
        print("Preview only. No target access.\n" + "\n".join(commands))
        return
    if not args.f103c8:
        parser.error('Confirm the target marking with --f103c8')
    if mode == "uart" and not args.pa10_free:
        parser.error("USART mode requires an unconnected PA10 input")
    folder = (args.out/args.case).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    (folder/"firmware.bin").write_bytes(data)
    command = [args.openocd, "-f", "interface/stlink.cfg", "-c", "transport select swd",
               "-c", "set WORKAREASIZE 0", "-f", "target/stm32f1x.cfg"]
    for line in commands:
        command.extend(["-c", line])
    try:
        result = subprocess.run(command, cwd=folder, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=55)
    except subprocess.TimeoutExpired as exc:
        (folder/"run.log").write_bytes(exc.stdout or b"")
        raise RuntimeError("Target state unknown. Check the connection before retrying.") from exc
    log = result.stdout.replace(b"\r\n", b"\n")
    (folder/"run.log").write_bytes(log)
    print(log.decode("ascii", "replace"))
    if result.returncode or b"running" not in log.splitlines() or b"Error:" in log:
        raise RuntimeError(f"Inspect {folder}/run.log and target state before retrying")
    if (folder/"readback.bin").read_bytes() != data:
        raise ValueError("Image readback mismatch")
    _, count, name, _ = LAYOUT[mode]
    values = struct.unpack(f"<{count}I", (folder/name).read_bytes())
    if values[0] != 0x50415353 or values[1]:
        raise ValueError(f"Board failure {values}")
    print(args.case, "PASS", check_case(folder))


if __name__ == "__main__":
    main()
