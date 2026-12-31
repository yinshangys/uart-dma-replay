"""Capture one named F103 IDLE experiment. Device access is opt-in."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys

from ..external.stream import _port_name, _PS_INIT, _PS_LINK
from ..stream.capture import ROOT, _sram_plan, execute
from ..stream.check import require
from .check import IMAGE, check_case
from .vectors import CASES, RATES, vector

WRITES = r"""
try {
    $link.Open()
    $link.WriteTimeout=3000
    $clock=[Diagnostics.Stopwatch]::StartNew()
    $off=0
    $last=0
    foreach($text in $env:UDR_CHUNKS.Split(',')) {
        if($off -gt 0) {
            $next = $last + [int]$env:UDR_PAUSE
            while ($clock.ElapsedMilliseconds -lt $next) {
                $rest = $next - $clock.ElapsedMilliseconds
                if ($rest -gt 0) { Start-Sleep -Milliseconds $rest }
            }
        }
        $n=[int]$text
        $link.Write($bytes,$off,$n)
        $off+=$n
        while($link.BytesToWrite -gt 0) {
            if($clock.ElapsedMilliseconds -ge 10000) { exit 22 }
            Start-Sleep -Milliseconds 1
        }
        $last=$clock.ElapsedMilliseconds
        [Console]::WriteLine("$n $last")
    }
} finally {
    $link.Dispose()
}
[Console]::WriteLine("$off $sum")
"""
TRACE = (
    "dump_image trace.bin 0x20002000 5120",
    "set records [lindex [read_memory 0x20004060 32 1] 0]",
    "if {$records > 0 && $records <= 256} {mdw 0x20002000 [expr {$records * 5}]}",
)


def send(v, port):
    require(os.name=="nt", "the recorded split sender uses Windows SerialPort")
    exe = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    digest=hashlib.sha256(v.wire).hexdigest()
    env=dict(os.environ, UDR_PORT=_port_name(port), UDR_BAUD=str(v.baud),
             UDR_COUNT=str(len(v.wire)), UDR_SHA256=digest,
             UDR_CHUNKS=",".join(map(str,v.chunks)), UDR_PAUSE=str(v.pause_ms))
    child=subprocess.run([str(exe),"-NoProfile","-NonInteractive","-Command",_PS_INIT+_PS_LINK+WRITES],
                         input=v.wire,env=env,capture_output=True,timeout=20,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    lines=child.stdout.decode("ascii").splitlines()
    require(not child.returncode and len(lines)==len(v.chunks)+1
            and lines[-1]==f"{len(v.wire)} {digest}",f"incomplete sender: {child.stderr[:320]!r}")
    writes=[list(map(int,line.split())) for line in lines[:-1]]
    require(tuple(n for n,_ in writes)==v.chunks, "host write schedule mismatch")
    return dict(port=port,backend="powershell",baud=v.baud,sha256=digest,written=len(v.wire),
                pause_ms=v.pause_ms,writes=writes,host_complete=True,board_verified=False)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("case",choices=CASES)
    p.add_argument("--baud",type=int,choices=RATES,default=115200)
    p.add_argument("--run",type=int,default=1)
    p.add_argument("--execute",action="store_true")
    p.add_argument("--f103c8",action="store_true")
    p.add_argument("--port")
    p.add_argument("--openocd",default="openocd")
    p.add_argument("--out",type=Path,default=ROOT/"build"/"idle-runs")
    a=p.parse_args(argv)
    v=vector(a.case,a.baud,a.run)
    image=(ROOT/"build"/"f103-idle"/"firmware.bin").read_bytes()
    commands=_sram_plan(v.case,image,True,35,IMAGE,extra=TRACE)
    if not a.execute:
        print("Preview only. No device access.\n"+"\n".join(commands))
        print("Writes:",v.chunks,"pause (ms):",v.pause_ms)
        return
    if not a.f103c8 or not a.port:
        p.error("confirm target and specify the verified external USB UART port")
    port=_port_name(a.port)
    if sys.platform!="win32":
        p.error("this sender uses Windows SerialPort")
    folder=(a.out/v.case).resolve()
    folder.mkdir(parents=True,exist_ok=False)
    for name, data in (("config",v.config),("wire",v.wire),("firmware",image)):
        (folder/f"{name}.bin").write_bytes(data)
    cmd=[a.openocd,"-f","interface/stlink.cfg","-c","transport select swd",
         "-c","set WORKAREASIZE 0","-f","target/stm32f1x.cfg"]
    for c in commands:
        cmd+=["-c",c]
    execute(cmd,folder,135,lambda:send(v,port))
    row=check_case(folder)
    print(f"{row['case']}  {row['accepted']}/{row['wire_size']} B  {row['frames']} frames  "
          f"IDLE={row['idle']} gap={row['gaps']} CRC={row['crc_errors']} format={row['format_errors']}")


if __name__=="__main__":
    main()
