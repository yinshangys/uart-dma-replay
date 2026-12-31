"""Record one OpenOCD run and pair its SRAM observations with a report."""
from decimal import Decimal
import re
import struct
import subprocess as sp
import sys

from engine import require


def run_logged(command, folder, timeout):
    """Run a reset-and-resume plan once. Never reconnect on an uncertain exit."""
    path = folder / "openocd.log"
    try:
        result = sp.run(command, cwd=folder, stdout=sp.PIPE, stderr=sp.STDOUT, timeout=timeout)
    except sp.TimeoutExpired as exc:
        print(f"OpenOCD timed out. Target state unknown. Check the board and {path} "
              "before retrying.", file=sys.stderr)
        # Preserve even an incomplete last line or an empty transcript.
        path.write_bytes(exc.output or b"")
        raise
    log = result.stdout.replace(b"\r\n", b"\n")
    path.write_bytes(log)
    require(result.returncode == 0 and b"running" in log.splitlines(),
            f"OpenOCD failed or restart not confirmed. Check the board and {path} before retrying.")
    return log


def verify_log(log, capture, image_size, *, probe_v=None, session="capture"):
    """Check transfers, header and fault registers. Return the logged voltage string."""
    def check(ok, why):
        require(ok, f"bad evidence: {session}: {why}")

    check(len(capture) >= 128, "truncated capture header")
    words = struct.unpack_from("<32I", capture)
    offset = 0
    operations, voltages = [], []
    for raw in log.decode("ascii", errors="replace").splitlines():
        line = " ".join(raw.lower().split())
        check(not re.match(r"error\s*:", line), "OpenOCD error")
        if "target voltage:" in line:
            voltages.append(line.partition("target voltage:")[2].strip())
        elif line.startswith(("downloaded ", "verified ", "dumped ")) or \
                " bytes written at address " in line or line == "running":
            operations.append(line.partition(" in ")[0])
        elif line.startswith("0x20008"):
            # OpenOCD can wrap mdw across lines. Each line must resume at the next word.
            address, colon, values = line.partition(":")
            check(colon and values.strip() and address == f"{0x20008000+offset*4:#x}",
                  "wrong header address or duplicate header")
            if offset == 0:
                operations.append("header")
            for value in values.split():
                check(offset < len(words) and value == f"{words[offset]:08x}",
                      f"header word {offset} differs from capture")
                offset += 1
        elif line.startswith(("0xe000ed2", "0xe000ed3")):
            check(offset == len(words), "incomplete header before fault registers")
            check(line == "0xe000ed28: 00000000 00000000 00000000",
                  "invalid CFSR, HFSR or DFSR fault registers")
            operations.append("fault registers")

    check(len(voltages) == 1 and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", voltages[0])
          and Decimal(voltages[0]) > 0, "invalid or missing probe voltage")
    if probe_v is not None:
        check(re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", str(probe_v))
              and Decimal(voltages[0]) == Decimal(str(probe_v)), "probe voltage differs from manifest")
    check(operations == [
        f"{image_size} bytes written at address 0x20000000",
        f"downloaded {image_size} bytes", f"verified {image_size} bytes",
        f"dumped {image_size} bytes", "header", "fault registers",
        f"dumped {len(capture)} bytes", "running",
    ], "missing or out-of-order OpenOCD records, wrong byte count or restart not confirmed")
    return voltages[0]
