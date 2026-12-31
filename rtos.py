"""Build, capture, or verify the FreeRTOS dual DMA experiment on KW407A."""
import argparse
import csv
import datetime as dt
import hashlib
import os
from pathlib import Path
import shlex
import struct
import subprocess as sp
import sys
import board
from bench.openocd import run_logged, verify_log
from engine import require

ROOT = board.ROOT
OUT = board.BUILD/'rtos'
DATA = board.HERE/'rtos'/'captures'
KERNEL = ROOT/'vendor'/'FreeRTOS-Kernel'
SIZE = 97928
RATES = (115200, 460800, 1000000)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify_kernel():
    for row in (KERNEL/'SHA256SUMS').read_text(encoding='utf8').splitlines():
        digest, name = row.split(maxsplit=1)
        require(sha((KERNEL/name).read_bytes()) == digest, f"kernel source changed: {name}")


def load_image(path):
    raw, pc = board.image(path.read_bytes(), ram_end=board.BASE+0x20000)
    for index in (11, 14, 15):
        vector, = struct.unpack_from("<I", raw, 4*index)
        require(vector & 1 and board.BASE+300 <= vector-1 < board.BASE+len(raw), "invalid scheduler vector")
    return raw, pc


def build(baud, loops, folder, capacity=512, *, gate_phase=None, monitor=False, recovery=False, experiment=None):
    verify_kernel()
    folder.mkdir(parents=True, exist_ok=True)
    elf = folder/"rtos.elf"
    compiler = [v.strip('"') for v in shlex.split(os.getenv("ARM_CC", "zig cc"), posix=os.name!="nt")]
    zig = "zig" in Path(compiler[0]).name.lower()
    cpu = (["-target", "thumb-freestanding-eabihf", "-mcpu=cortex_m4+vfp4d16sp", "-Oz"] if zig else
           ["-mthumb", "-mcpu=cortex-m4", "-mfloat-abi=hard", "-mfpu=fpv4-sp-d16", "-Os", "-Wl,--build-id=none"])
    k = "vendor/FreeRTOS-Kernel/"
    port = k+"portable/GCC/ARM_CM4F"
    source = "bench/rtos/main.c"
    if experiment is not None:
        require(experiment in ("resilience", "perf", "fast", "soak", "port", "port_before", "live") and gate_phase is None and not monitor
                and not recovery and loops == 1 and capacity == 512, "bad experiment")
        source = f"bench/rtos/{experiment}.c"
        cpu.append("-O2" if experiment in ("soak", "fast", "port", "port_before", "live") else "-Os")
    if recovery:
        require(gate_phase is None and not monitor and loops == 1 and capacity == 512, "bad recovery options")
        source = "bench/rtos/recovery.c"
        cpu.append("-Os")
    if monitor:
        require(gate_phase is not None, "monitor requires IRQ experiment")
        cpu.append("-DUDR_MONITOR")
    if gate_phase is not None:
        require(gate_phase in (0, 1, 2) and capacity == 512 and loops == 1, "bad IRQ experiment parameters")
        cpu.append(f"-DUDR_GATE_PHASE={gate_phase}")
    sp.run(compiler+cpu+[f"-DUDR_FIFO_CAP={capacity}", "-g0", "-std=c11", "-ffreestanding", "-fno-builtin", "-nostdlib",
           "-Wall", "-Wextra", "-Werror", "-ffunction-sections", "-fdata-sections",
           "-Wl,--gc-sections", "-Wl,-T,bench/rtos/ram.ld", "-Ibench/rtos", "-Ibench",
           "-Ifirmware", "-Ibench/freertos_support", "-I"+k+"include", "-I"+port,
           f"-DRTOS_BAUD={baud}", f"-DRTOS_LOOPS={loops}", source,
           "bench/cursor.c", "bench/freertos_support/memory.c", k+"tasks.c", k+"list.c",
           k+"queue.c", port+"/port.c", "-o", str(elf)], cwd=ROOT, check=True)
    raw, pc = load_image(elf)
    print(baud, loops, len(raw), hex(pc), sha(raw), flush=True)
    return elf


def plan(executable, raw, pc, baud, loops, *, wait_ms=None):
    delay = (18*1027+loops*16387)*10000//baud+900+loops*65
    if wait_ms is not None:
        require(isinstance(wait_ms, int) and 1000 <= wait_ms <= 150000, "invalid observation window")
        delay = wait_ms
    cmd = [executable, "-f", "interface/stlink.cfg", "-c", "transport select swd",
           "-c", "set WORKAREASIZE 0", "-f", "target/stm32f4x.cfg"]
    steps = ["gdb port disabled", "telnet port disabled", "tcl port disabled",
             "adapter speed 1000", "init",
             "set dev [lindex [read_memory 0xe0042000 32 1] 0]",
             'if {($dev & 0xfff) != 0x413} {error "Unexpected MCU ID"}',
             "mdw 0xe0042000 1", "mdw 0xe000ed00 1", "mdh 0x1fff7a22 1",
             "reset halt", "load_image firmware.bin 0x20000000 bin",
             "verify_image firmware.bin 0x20000000 bin",
             f"dump_image readback.bin 0x20000000 {len(raw)}",
             "mww 0x20008000 0", "reg xpsr 0x01000000", f"resume {pc:#x}",
             f"sleep {delay}", "halt", "mdw 0x20008000 32", "mdw 0xe000ed28 3",
             f"dump_image capture.bin 0x20008000 {SIZE}", "reset run", "sleep 50",
             "echo [stm32f4x.cpu curstate]", "shutdown"]
    return cmd, steps, delay


def measure(executable, elf, folder, baud, loops, preview=False, *, wait_ms=None):
    raw, pc = load_image(elf)
    cmd, steps, delay = plan(executable, raw, pc, baud, loops, wait_ms=wait_ms)
    if preview:
        print("Preview only. No device access.")
        print(sp.list2cmdline(cmd))
        print("\n".join(steps))
        return
    folder.mkdir(parents=True)
    (folder/"firmware.bin").write_bytes(raw)
    for line in steps:
        cmd.extend(["-c", line])
    print("SWD SRAM capture:", folder.name, flush=True)
    transcript = run_logged(cmd, folder, timeout=delay//1000+25)
    require(raw == (folder/"readback.bin").read_bytes(), "SRAM readback differs")
    data = (folder/"capture.bin").read_bytes()
    require(len(data) == SIZE, "wrong capture length")
    verify_log(transcript, data, len(raw), session=folder.name)
    return data


def _collection(directory, capacity):
    """Verify all file hashes before decoding. Soak warm-ups are not extra repeats."""
    from bench.rtos_decode import decode
    verify_kernel()
    with (directory/"sessions.csv").open(encoding="utf8",newline="") as f:
        table=list(csv.DictReader(f))
    names={f"{rate}-r{i}" for rate in RATES for i in (1,2,3)}
    if capacity == 512:
        names.add("1000000-soak")
    require(len(table)==len(names) and {v["session"] for v in table}==names and
            {p.stem for p in directory.glob("*.bin")}==names and
            {p.stem for p in directory.glob("*.log")}==names, "incomplete session matrix")
    rows,segments=[],[]
    for row in sorted(table,key=lambda item:item["session"]):
        key=row["session"]
        rate=int(key.split("-")[0])
        soak=key.endswith("-soak")
        count=512 if soak else 1
        elf=directory/f"rtos-{rate}-{count}.elf"
        raw,_=load_image(elf)
        transcript=(directory/(key+".log")).read_bytes()
        data=(directory/(key+".bin")).read_bytes()
        require(len(raw)==int(row["bytes"]) and sha(raw)==row["image_and_sram_sha256"] and
                sha(transcript)==row["log_sha256"] and sha(data)==row["capture_sha256"] and
                row["probe_V"], "bad evidence: "+key)
        verify_log(transcript, data, len(raw), probe_v=row["probe_V"], session=key)
        trials,blocks=decode(data,0 if soak else int(key[-1]),rate,count,capacity)
        if not soak:
            rows.extend(trials)
        segments.extend(blocks)
    rows.sort(key=lambda v:(v["baud"],v["repeat"],v["delay"],v["mode"]))
    segments.sort(key=lambda v:(v["baud"],v["repeat"],v["segment"]))
    return rows,segments


def snapshot():
    """Keep the baseline sweep and just the new strategy from the sizing run."""
    base, long_runs = _collection(DATA, 512)
    larger, extra = _collection(DATA.parent/"capacity", 1024)
    controls = {(r["baud"], r["repeat"], r["delay"], r["mode"]): r for r in base}
    for r in larger:
        if r["mode"] == "fifo1024":
            base.append(r)
        else:
            ref = controls[r["baud"], r["repeat"], r["delay"], r["mode"]]
            require(all(r[k]==ref[k] for k in ("tx_hex","rx_hex","dropped")),
                    "control group changed in capacity study")
    require(all(not (s["dropped"] or s["errors"]) and s["rx"]==s["tx"] for s in extra),
            "sizing control transfer differs")
    return base, long_runs


def main():
    from bench.rtos_decode import decode, export
    p=argparse.ArgumentParser(description=__doc__)
    s=p.add_subparsers(dest="action",required=True)
    s.add_parser("check",help="verify all stored captures and generate dashboard + CSV without hardware")
    inspect=s.add_parser("analyze",help="decode one UDR1 SRAM readback")
    inspect.add_argument("file",type=Path)
    inspect.add_argument("--out",type=Path)
    compile_cmd=s.add_parser("build",help="compile pinned FreeRTOS and firmware with Zig CC")
    live=s.add_parser("capture",help="reset an F407, load SRAM, measure and reset to normal boot")
    for arg in (compile_cmd,live):
        arg.add_argument("--baud",type=int,choices=RATES,required=True)
        arg.add_argument("--capacity",type=int,choices=(512,1024),default=512,help="third short-run FIFO")
        arg.add_argument("--soak",action="store_true",help="512 long transfers at 1000000 Bd")
    live.add_argument("--target",required=True,choices=["f407"])
    live.add_argument("--preview",action="store_true",help="print commands only")
    live.add_argument("--openocd",default="openocd")
    live.add_argument("--elf",type=Path,help="trusted matching image instead of the archived build")
    args=p.parse_args()
    if args.action=="check":
        return export(*snapshot(),OUT/"check")
    if args.action=="analyze":
        require(args.file.stat().st_size==SIZE,"wrong capture length")
        return export(*decode(args.file.read_bytes()),args.out or args.file.with_suffix(".results"))
    require(not args.soak or (args.baud==1000000 and args.capacity==512), "soak requires 1000000 baud, default queue")
    loops=512 if args.soak else 1
    if args.action=="build":
        build(args.baud,loops,OUT/f"image-{args.baud}-{loops}-{args.capacity}",args.capacity)
        return 0
    source=DATA if args.capacity==512 else DATA.parent/"capacity"
    elf=args.elf or source/f"rtos-{args.baud}-{loops}.elf"
    folder=OUT/dt.datetime.now().strftime("kw407a-%Y%m%d-%H%M%S-%f")
    data=measure(args.openocd,elf,folder,args.baud,loops,args.preview)
    if args.preview:
        return 0
    return export(*decode(data,baud=args.baud,loops=loops,capacity=args.capacity),folder)


if __name__=="__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, sp.SubprocessError, csv.Error, struct.error) as exc:
        print("Error:",exc,file=sys.stderr)
        sys.exit(2)
