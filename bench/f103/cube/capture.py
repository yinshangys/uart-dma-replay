"""F103C8 SRAM only. Serial and debugger access require explicit opt-in."""
import argparse
from pathlib import Path
import sys

from ..external.stream import _port_name
from ..idle.capture import send
from ..stream.capture import ROOT, _sram_plan, execute
from .cases import ALL, HOLDS
from .check import HOLD, IMAGE, STACK, REPORT, check_case, validate_image

OUT = ROOT/"build"/"cube-captures"


def plan(name, image):
    if name not in ALL:
        raise ValueError("unknown HAL experiment")
    spec = HOLD if name in HOLDS else IMAGE
    validate_image(image, spec)
    layout = (STACK, REPORT, len(image), 256, 0x20000000+len(image))
    return _sram_plan(name, image, True, 35, spec["sha256"], layout=layout)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("case", choices=tuple(ALL))
    p.add_argument("--execute", action="store_true")
    p.add_argument("--f103c8", action="store_true")
    p.add_argument("--openocd", default="openocd")
    p.add_argument("--port")
    p.add_argument("--out", type=Path, default=OUT)
    a = p.parse_args(argv)
    if a.execute and (not a.f103c8 or not a.port or sys.platform != "win32"):
        p.error("execution requires Windows, --f103c8 and the explicit verified --port")
    variant = "f103-hold" if a.case in HOLDS else "f103-cube"
    image = (ROOT/"build"/variant/"firmware.bin").read_bytes()
    commands = plan(a.case, image)
    v, cfg = ALL[a.case]
    if not a.execute:
        print("Preview only. No device access.\n"+"\n".join(commands))
        print(f"{a.case} {len(v.wire)} bytes")
        return
    port = _port_name(a.port)
    dest = (a.out/a.case).resolve()
    dest.mkdir(parents=True, exist_ok=False)
    for name, data in (("firmware", image), ("config", cfg), ("wire", v.wire)):
        (dest/(name+".bin")).write_bytes(data)
    cmd = [a.openocd, "-f", "interface/stlink.cfg", "-c", "transport select swd",
           "-c", "set WORKAREASIZE 0", "-f", "target/stm32f1x.cfg"]
    for command in commands:
        cmd += ["-c", command]
    execute(cmd, dest, 135, lambda: send(v, port))
    r = check_case(dest)
    if a.case in HOLDS:
        print(a.case, r["seq"], "gaps", r["gaps"])
        return
    print(f"{a.case}: {r['nbytes']} B, {r['frames']} frames, {r['idle']} IDLE, "
          f"{r['crc']} CRC, {r['malformed']} malformed, load={r['measured_pct']}")


if __name__ == "__main__":
    main()
