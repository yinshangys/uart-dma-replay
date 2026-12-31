"""Control over SWD, one-way data from a named Windows USB UART."""
import argparse
import hashlib
import os
from pathlib import Path
import struct
import subprocess
from time import monotonic

from ..check import _wire
from ..external.stream import _PS_INIT, _PS_LINK, _port_name
from ..stream.capture import ROOT, _sram_plan, execute
from ..stream.check import require

IMAGE = "1607077676ac7704a47619ffad145a53671e6cc56c28b7889df1ef938af31361"
BLOCK = 2 * 1024 * 1024
BAUD = 1_000_000
ROUNDS = (2, 80)
WRITE = r"""
try {
    $link.Open()
    $link.WriteTimeout = 6000
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $total = 0
    for($n=1;$n -le [int]$env:UDR_BLOCKS;$n++) {
        for($i=0;$i -lt $bytes.Length;$i+=32768) {
            if(($i % 131072) -eq 0) {
                if ([IO.File]::Exists($env:UDR_STATUS)) {exit 26}
            }
            $link.Write($bytes,$i,32768)
            $total+=32768
        }
        [Console]::WriteLine("$total $($clock.ElapsedMilliseconds)")
    }
    $deadline=$clock.ElapsedMilliseconds+6000
    while ($link.BytesToWrite -gt 0) {
        if ($clock.ElapsedMilliseconds -gt $deadline) {exit 22}
        Start-Sleep -Milliseconds 2
    }
} finally {
    $link.Dispose()
}
[Console]::WriteLine($sum)
"""


def config(rounds):
    require(rounds in ROUNDS, "expected 2 or 80 complete sequence cycles")
    n = BLOCK * rounds
    sig = 0x1731f103
    return (f"endurance-{rounds}", struct.pack("<8I",sig,2,BAUD,n,64,0,1,
                                              sig ^ 2 ^ BAUD ^ n ^ 64 ^ 1))


def send(port, rounds, data, log, seconds):
    require(os.name == "nt" and rounds in ROUNDS and len(data)==BLOCK, "Windows UART setup")
    backend = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    digest = hashlib.sha256(data).hexdigest()
    env = dict(os.environ, UDR_COUNT=str(BLOCK), UDR_SHA256=digest, UDR_PORT=_port_name(port),
               UDR_BAUD=str(BAUD), UDR_BLOCKS=str(rounds), UDR_STATUS=str(log))
    start = monotonic()
    child = subprocess.run([str(backend),"-NoProfile","-NonInteractive","-Command",
                            _PS_INIT+_PS_LINK+WRITE], input=data, env=env, capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=seconds-10)
    ms = round((monotonic()-start)*1000)
    lines = child.stdout.decode("ascii").splitlines()
    require(not child.returncode and len(lines)==rounds+1 and lines[-1]==digest,
            f"host transfer incomplete, PowerShell exit {child.returncode}: {child.stderr[:480]!r}")
    points = [list(map(int,line.split())) for line in lines[:-1]]
    require([p[0] for p in points] == [BLOCK*i for i in range(1,rounds+1)], "partial write")
    return dict(port=port, backend="powershell", baud=BAUD, block_sha256=digest,
                blocks=rounds, written=points[-1][0], milestones=points, elapsed_ms=ms,
                host_complete=True, board_verified=False)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--blocks",type=int,choices=ROUNDS,default=2)
    p.add_argument("--execute",action="store_true")
    p.add_argument("--f103c8",action="store_true")
    p.add_argument("--port")
    p.add_argument("--openocd",default="openocd")
    p.add_argument("--out",type=Path,default=ROOT/"build"/"marathon")
    args = p.parse_args()
    case, blob = config(args.blocks)
    image = (ROOT/"build"/"f103-endurance"/"firmware.bin").read_bytes()
    seconds = args.blocks*28+50
    plan = _sram_plan(case,image,True,seconds,IMAGE,observe=True)
    if not args.execute:
        print("Preview only. No device access.\n"+"\n".join(plan))
        return
    if not args.f103c8 or not args.port:
        p.error("confirm F103C8 and specify USB UART port")
    port = _port_name(args.port)
    data = b"".join(_wire(i) for i in range(65536))
    folder = (args.out/case).resolve()
    folder.mkdir(parents=True,exist_ok=False)
    (folder/"firmware.bin").write_bytes(image)
    (folder/"config.bin").write_bytes(blob)
    cmd = [args.openocd,"-f","interface/stlink.cfg","-c","transport select swd","-c",
           "set WORKAREASIZE 0","-f","target/stm32f1x.cfg"]
    for c in plan:
        cmd.extend(["-c",c])
    execute(cmd,folder,seconds*4+20,lambda:send(port,args.blocks,data,folder/"abort.txt",seconds))
    require((folder/"readback.bin").read_bytes()==image, "SRAM mismatch")
    w = struct.unpack("<96I",(folder/"report.bin").read_bytes())
    print(case, hex(w[0]), w[1], "frames",w[49], "cycles", (w[55]<<32)+w[54])
    require(w[:2]==(0x50415353,0) and w[49]==BLOCK*args.blocks//32,"receiver did not finish")


if __name__=="__main__":
    main()
