"""F103 external transmitter. Only an explicit send opens a specified USB TTY."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from ..check import _wire

BAUDS = (115200, 250000, 500000, 1000000)
DEFAULT_BYTES = 32768
BACKENDS = ("auto", "pyserial", "powershell")


def make_stream(nbytes=DEFAULT_BYTES):
    """Sequence zero through nbytes/32 - 1, two little-endian sequence bytes."""
    if type(nbytes) is not int or not 4096 <= nbytes <= 1048576 or nbytes % 128:
        raise ValueError("length must be a multiple of 128 in 4096..1048576")
    return b"".join(_wire(seq) for seq in range(nbytes // 32))


def _digest(data):
    return dict(nbytes=len(data), frames=len(data) // 32, sha256=hashlib.sha256(data).hexdigest())


def reference(nbytes=DEFAULT_BYTES):
    return _digest(make_stream(nbytes))


def _port_name(port):
    # COM1 is the onboard legacy port. Avoid aliases, paths and URL handlers.
    if isinstance(port, str):
        if re.fullmatch(r"COM[1-9][0-9]{0,3}", port, re.I | re.ASCII) and port.upper() != "COM1":
            return port.upper()
        if os.name != "nt" and re.fullmatch(r"/dev/tty(?:USB|ACM)[0-9]+", port):
            return port
    raise ValueError("specify an explicit USB serial port, e.g. COM5 or /dev/ttyUSB0")


def _write_serial(serial, port, baud, data, timeout):
    try:
        with closing(serial.Serial(port=None, baudrate=baud, bytesize=8, parity="N",
                                  stopbits=1, xonxoff=False, rtscts=False, dsrdtr=False,
                                  write_timeout=timeout)) as link:
            link.dtr = link.rts = False
            link.port = port
            link.open()
            limit = time.monotonic() + timeout
            written = 0
            while written < len(data):
                remaining = limit - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("serial write deadline exceeded")
                link.write_timeout = remaining
                count = link.write(data[written:written + 32768])
                if type(count) is not int or not 0 < count <= min(32768, len(data)-written):
                    raise RuntimeError(f"invalid write count at offset {written}")
                written += count
            # Bound the wait for the driver's transmit queue. Avoid an unbounded flush.
            while True:
                queued = link.out_waiting
                if type(queued) is not int or queued < 0:
                    raise RuntimeError("invalid host transmit queue length")
                if time.monotonic() >= limit:
                    raise TimeoutError("serial drain deadline exceeded")
                if not queued:
                    return written
                time.sleep(0.005)
    except serial.SerialTimeoutException as exc:
        raise TimeoutError("serial write timed out, delivery unknown") from exc


# No user values are interpolated into the program. Use raw stdin, not the
# text pipeline, since valid COBS frames can contain CR, LF and Ctrl-Z.
_PS_LINK = """
$link = [System.IO.Ports.SerialPort]::new($env:UDR_PORT, [int]$env:UDR_BAUD,
    [System.IO.Ports.Parity]::None, 8, [System.IO.Ports.StopBits]::One)
$link.Handshake = [System.IO.Ports.Handshake]::None
$link.DtrEnable = $false
$link.RtsEnable = $false
"""
_PS_INIT = """
$ErrorActionPreference='Stop'
$stream = [System.IO.MemoryStream]::new()
[Console]::OpenStandardInput().CopyTo($stream)
$bytes = $stream.ToArray()
$stream.Dispose()
$sha = [System.Security.Cryptography.SHA256]::Create()
$sum = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '').ToLowerInvariant()
$sha.Dispose()
if ($bytes.Length -ne [int]$env:UDR_COUNT -or $sum -ne $env:UDR_SHA256) { exit 21 }
"""
_PS_TX = """
$ms = [int]$env:UDR_MS
$off = 0
try {
    $link.Open()
    $clock = [System.Diagnostics.Stopwatch]::StartNew()
    while ($off -lt $bytes.Length) {
        $left = $ms - $clock.ElapsedMilliseconds
        if ($left -le 0) { exit 22 }
        $link.WriteTimeout = [int]$left
        $count = [Math]::Min(32768, $bytes.Length-$off)
        # SerialPort.Write returns void. An incomplete operation raises.
        $link.Write($bytes, $off, $count)
        $off += $count
    }
    while ($link.BytesToWrite -gt 0) {
        if ($clock.ElapsedMilliseconds -ge $ms) { exit 22 }
        Start-Sleep -Milliseconds 5
    }
    if ($clock.ElapsedMilliseconds -ge $ms) { exit 22 }
} catch [System.TimeoutException] {
    exit 22
} finally {
    $link.Dispose()
}
[Console]::WriteLine(('{0} {1}' -f $off, $sum))
"""


def _write_windows(port, baud, data, timeout):
    if os.name != "nt":
        raise RuntimeError("PowerShell backend requires Windows")
    exe = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    digest = hashlib.sha256(data).hexdigest()
    env = dict(os.environ, UDR_PORT=port, UDR_BAUD=str(baud), UDR_COUNT=str(len(data)),
               UDR_SHA256=digest, UDR_MS=str(int(timeout*1000)))
    try:
        proc = subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-Command",
                               _PS_INIT + _PS_LINK + _PS_TX],
                              input=data, capture_output=True, env=env, timeout=timeout+10,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("PowerShell timed out, delivery unknown") from exc
    if proc.returncode == 22:
        raise TimeoutError("serial write or drain timed out, delivery unknown")
    if proc.returncode == 21:
        raise RuntimeError("binary input size or digest mismatch before serial open")
    if proc.returncode or proc.stdout.strip() != f"{len(data)} {digest}".encode("ascii"):
        raise RuntimeError(f"no complete local write receipt for {port} (exit {proc.returncode})")
    return len(data)


def send(port, baud=115200, nbytes=DEFAULT_BYTES, *, backend="auto"):
    """One host write. Never retry on a different backend after opening a port."""
    port = _port_name(port)
    if type(baud) is not int or baud not in BAUDS or backend not in BACKENDS:
        raise ValueError("unsupported baud or backend")
    data = make_stream(nbytes)
    if backend != "powershell":
        try:
            import serial
        except ImportError as exc:
            if backend == "pyserial" or os.name != "nt":
                raise RuntimeError("pyserial required for this backend") from exc
            backend = "powershell"
        else:
            if not hasattr(serial, "Serial") or not hasattr(serial, "SerialTimeoutException"):
                raise RuntimeError("serial is not pyserial")
            backend = "pyserial"
    timeout = max(5.0, nbytes * 20 / baud + 2)
    start = time.monotonic()
    try:
        if backend == "pyserial":
            written = _write_serial(serial, port, baud, data, timeout)
        else:
            written = _write_windows(port, baud, data, timeout)
    except TimeoutError:
        raise
    except OSError as exc:
        raise RuntimeError(f"serial write on {port} failed, delivery unknown") from exc
    if written != nbytes:
        raise RuntimeError("incomplete host write")
    return dict(**_digest(data), port=port, baud=baud, backend=backend, written=written,
                elapsed_ms=round(1000 * (time.monotonic() - start), 3),
                host_complete=True, board_verified=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="action", required=True)
    for cmd in ("reference", "send"):
        p = sub.add_parser(cmd, allow_abbrev=False)
        p.add_argument("--nbytes", type=int, default=DEFAULT_BYTES)
        if cmd == "send":
            p.add_argument("--port", required=True)
            p.add_argument("--baud", type=int, choices=BAUDS, default=115200)
            p.add_argument("--backend", choices=BACKENDS, default="auto")
    args = parser.parse_args(argv)
    try:
        if args.action == "reference":
            receipt = reference(args.nbytes)
        else:
            receipt = send(args.port, args.baud, args.nbytes, backend=args.backend)
    except (OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(receipt))
    return 0


if __name__ == "__main__":
    sys.exit(main())
