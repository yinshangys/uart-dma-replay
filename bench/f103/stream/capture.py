"""SRAM only. Preview by default. Never scans or guesses an external port."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import threading
from functools import reduce
from operator import xor
from .check import SHA256 as IMAGE, SOAK_BYTES, SOAK_IMAGE, EXTERNAL_IMAGE, check_case
from ..external.timing import TIMING_IMAGE, check_timing

ROOT = Path(__file__).resolve().parents[3]
BAUD = (115200, 250000, 500000, 1000000)


def config(source, baud, nbytes, run, ticks=None):
    if source not in ("local", "external", "edges") or baud not in BAUD or not 1 <= run <= 9:
        raise ValueError("invalid source, baud or round")
    if source == "edges" and nbytes != 4096:
        raise ValueError("the PA10 timing probe uses a 4096-byte host transmission")
    if nbytes == SOAK_BYTES:
        if source != "local" or baud != 1000000 or ticks not in (64, None):
            raise ValueError("the extended run requires 1 MBd unshifted local input")
    elif nbytes < 4096 or nbytes > 1048576 or nbytes % 128:
        raise ValueError("expected an integral number of rings (4096..1048576 B)")
    brr = (64000000 + baud//2) // baud
    if source != "local" and ticks is not None:
        raise ValueError("the external clock is not set by the timer")
    if ticks is None:
        ticks = brr if source == "local" else 0
    if source == "local" and abs(ticks-brr) > brr//10:
        raise ValueError("timer period outside experiment range")
    sig, mode = {"local": (0x1731f103, 1), "external": (0x1731f103, 2),
                 "edges": (0x1831f103, 3)}[source]
    values = [sig, mode, baud, nbytes, brr, ticks, run]
    return f"{source}-{baud}-{nbytes}-{ticks}-r{run}", struct.pack("<8I", *values, reduce(xor, values))


def plan(case, image, external, seconds):
    if external != case.startswith(("external-", "edges-")):
        raise ValueError("case and sender disagree")
    digest = (TIMING_IMAGE if case.startswith("edges-") else EXTERNAL_IMAGE if external else
              SOAK_IMAGE if case.startswith("local-1000000-10747904-64-r") else IMAGE)
    return _sram_plan(case, image, external, seconds, digest)


def _sram_plan(case, image, external, seconds, digest, *, observe=False, extra=(), layout=None):
    """Shared, guarded SRAM launch only. Callers supply pinned image hashes."""
    stack, result, size, nreport, _ = layout or (0x20003fe0, 0x20004000, 8192, 384, 0x20003400)
    if not (0x200000d8 < 0x20000000+size <= stack and stack+32 == result and
            result+nreport <= 0x20005000 and not nreport%4 and nreport>0):
        raise ValueError("invalid SRAM layout")
    if len(image) != size or hashlib.sha256(image).hexdigest() != digest:
        raise ValueError("image does not match the reviewed build")
    sp, entry = struct.unpack_from("<2I", image)
    if sp != stack or not (entry & 1 and 0x200000d8 <= entry < 0x20000000+size):
        raise ValueError("unexpected SRAM vectors")
    return [
        "gdb port disabled", "telnet port disabled", "tcl port disabled",
        "adapter speed 1000", "init", f"echo CASE={case}",
        "mdw 0xe000ed00 1", "mdw 0xe0042000 1", "mdh 0x1ffff7e0 1",
        "if {[lindex [read_memory 0xe000ed00 32 1] 0] != 0x411fc231} {error WrongCore}",
        "if {[lindex [read_memory 0xe0042000 32 1] 0] != 0x20036410} {error WrongDevice}",
        "if {[lindex [read_memory 0x1ffff7e0 16 1] 0] != 64} {error WrongSize}",
        "if {[read_memory 0 32 2] != [read_memory 0x08000000 32 2]} {error BootMapping}",
        "reset halt", "load_image firmware.bin 0x20000000 bin",
        "verify_image firmware.bin 0x20000000 bin", f"dump_image readback.bin 0x20000000 {size}",
        f"load_image config.bin {stack:#x} bin", f"verify_image config.bin {stack:#x} bin",
        f"mdw {stack:#x} 8", f"mww {result:#x} 0", "mww 0xe000ed08 0x20000000",
        f"reg msp {stack:#x}", "reg xpsr 0x01000000", f"resume {entry & ~1:#x}",
        *(["set armed 0", "sleep 50",
           "if {[lindex [read_memory "+hex(result)+" 32 1] 0] == 2} {set armed 1; echo STREAM_READY}"]
          if external else []),
        "for {set i 0} {$i < "+str(seconds*10)+"} {incr i} {sleep 100; "
        "set state [lindex [read_memory "+hex(result)+" 32 1] 0]; "
        + ("if {($i % 100) == 0} {echo [format {RX=%d} [lindex [read_memory 0x200040c4 32 1] 0]]}; "
           if observe else "") +
        "if {$state == 0xbad00001} {echo RX_FAILED}; "
        "if {$state == 0x50415353 || $state == 0xbad00001} {break}}",
        # Do not resume the original application in the middle of a host
        # transmission, even if the receiver terminated on a peripheral error.
        *(["if {$armed} {for {set i 0} {$i < "+str(seconds*20)+"} {incr i} "
           "{if {[file exists host.json]} {break}; sleep 100}; sleep 100}"]
          if external else []),
        "halt", f"mdw {result:#x} {nreport//4}", "mdw 0xe000ed28 3",
        f"dump_image report.bin {result:#x} {nreport}", *extra, "reset run", "sleep 100",
        "echo [stm32f1x.cpu curstate]", "shutdown"
    ]


def execute(cmd, folder, timeout, sender=None):
    """Start the optional sender only after the board announces RX ready."""
    event = threading.Event()
    result = []
    def transfer():
        try:
            receipt = sender()
            (folder/"host.json").write_text(json.dumps(receipt, indent=2)+"\n", encoding="ascii")
            result.append(receipt)
        except Exception as err:
            result.append(err)
            (folder/"host.json").write_text(json.dumps({"host_complete":False,
                "error":type(err).__name__})+"\n", encoding="ascii")

    worker = None
    with subprocess.Popen(cmd, cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as p:
        def expire():
            event.set()
            p.kill()
        timer = threading.Timer(timeout, expire)
        timer.start()
        try:
            with (folder/"run.log").open("wb") as log:
                for raw in p.stdout:
                    log.write(raw.replace(b"\r\n", b"\n"))
                    log.flush()
                    if sender and raw.strip() == b"RX_FAILED":
                        (folder/"abort.txt").touch()
                    if sender and raw.strip() == b"STREAM_READY" and worker is None:
                        worker = threading.Thread(target=transfer)
                        worker.start()
            code = p.wait()
        finally:
            timer.cancel()
    if worker:
        worker.join()
    trace = (folder/"run.log").read_bytes()
    if event.is_set() or code or b"running" not in trace.splitlines() or b"Error:" in trace:
        raise RuntimeError(f"Inspect {folder}/run.log before retrying. Restart not confirmed.")
    if sender:
        if not result:
            raise RuntimeError("No board ready handshake. Port was not opened.")
        if isinstance(result[0], Exception):
            raise result[0]


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("source",choices=("local","external","edges"))
    p.add_argument("--baud",type=int,choices=BAUD,default=115200)
    p.add_argument("--nbytes",type=int,default=32768)
    p.add_argument("--run",type=int,default=1)
    p.add_argument("--ticks",type=int,help="timer ticks per bit for the local source")
    p.add_argument("--execute",action="store_true")
    p.add_argument("--f103c8",action="store_true")
    p.add_argument("--pa10-free",action="store_true")
    p.add_argument("--port",help="external 3.3 V TTL sender connected to PA10")
    p.add_argument("--openocd",default="openocd")
    p.add_argument("--out",type=Path,default=ROOT/"build"/"stream-runs")
    a=p.parse_args(argv)
    case,blob=config(a.source,a.baud,a.nbytes,a.run,a.ticks)
    ext=a.source!="local"
    if (ext and a.pa10_free) or (not ext and a.port is not None):
        p.error("conflicting source and wiring")
    build = "f103-" + a.source if ext else "f103-soak" if a.nbytes == SOAK_BYTES else "f103-stream"
    image=(ROOT/"build"/build/"firmware.bin").read_bytes()
    seconds=int(1.3*10*a.nbytes/a.baud)+35
    commands=plan(case,image,ext,seconds)
    if not a.execute:
        print("Preview only. No device access.\n"+"\n".join(commands))
        return
    if not a.f103c8 or not (a.port if ext else a.pa10_free):
        p.error("confirm target and appropriate wiring before connecting")
    sender=None
    if ext:
        from bench.f103.external.stream import send, _port_name
        port = _port_name(a.port)
        sender=lambda:send(port,a.baud,a.nbytes)
    folder=(a.out/case).resolve()
    folder.mkdir(parents=True,exist_ok=False)
    (folder/"firmware.bin").write_bytes(image)
    (folder/"config.bin").write_bytes(blob)
    cmd=[a.openocd,"-f","interface/stlink.cfg","-c","transport select swd",
         "-c","set WORKAREASIZE 0","-f","target/stm32f1x.cfg"]
    for c in commands:
        cmd+=["-c",c]
    execute(cmd,folder,(4 if ext else 2)*seconds+20,sender)
    if (folder/"readback.bin").read_bytes()!=image:
        raise ValueError("readback mismatch")
    if a.source=="edges":
        print("Timing", check_timing(folder))
        return
    w=struct.unpack("<96I",(folder/"report.bin").read_bytes())
    print(case, f"status={w[0]:08x}", f"error={w[1]}", f"SR={w[29]}", f"bytes={w[37]}",
          f"matched={w[49]}", f"ticks={(w[55]<<32)+w[54]}", f"dt={w[56:58]}")
    if w[0]!=0x50415353 or w[1]:
        raise ValueError("board reported a failure, see "+str(folder))
    print("Verified", check_case(folder))


if __name__=="__main__":
    main()
