"""Build real FreeRTOS V11.2.0 for M4, optionally run a UART model in QEMU.
The optional HAL include directories are used for a separate compile check.
No physical device, serial port or network is opened.
"""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile
from threading import Timer
import time

ROOT = Path(__file__).resolve().parents[2]
HERE = Path("firmware/integration")
MODEL = HERE/"test"
KERNEL = Path("vendor/FreeRTOS-Kernel")
PORT = KERNEL/"portable/GCC/ARM_CM4F"
COMMON = ["-Oz", "-g0", "-std=c11", "-ffreestanding", "-fno-builtin", "-nostdlib",
          "-Wall", "-Wextra", "-Werror", "-ffunction-sections", "-fdata-sections",
          "-Ifirmware", "-I"+str(HERE), "-Ibench/freertos_support",
          "-Ibench/rtos", "-I"+str(KERNEL/"include")]
FLAGS = ["-target", "thumb-freestanding-eabihf", "-mcpu=cortex_m4+vfp4d16sp",
         "-DSTM32F407xx", *COMMON, "-I"+str(PORT)]
M3_FLAGS = ["-target", "thumb-freestanding-eabi", "-mcpu=cortex_m3", "-DSTM32F103xB",
            *COMMON]
EXPECTED = (0x50415353, 0, 7, 6, 192, 5, 1, 1)


def emulate(qemu, elf):
    """Read the eight-word completion mailbox over local QMP stdio."""
    command = [qemu, "-M", "mps2-an386", "-nodefaults", "-display", "none",
               "-serial", "none", "-monitor", "none", "-qmp", "stdio", "-kernel", elf.name]
    with subprocess.Popen(command, cwd=elf.parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True) as proc:
        def send(op, **args):
            proc.stdin.write(json.dumps(dict(execute=op, arguments=args))+"\n")
            proc.stdin.flush()
            while True:
                line = proc.stdout.readline()
                if not line:
                    raise RuntimeError("QEMU timeout or unexpected exit")
                result = json.loads(line)
                if "error" in result:
                    raise RuntimeError(result["error"])
                if "return" in result:
                    return result["return"]

        timer = Timer(25, proc.kill)
        timer.start()
        try:
            version = json.loads(proc.stdout.readline())["QMP"]["version"]["qemu"]
            send("qmp_capabilities")
            for _ in range(100):
                time.sleep(.05)
                result = send("human-monitor-command", **{"command-line": "xp /1wx 0x20000000"})
                if "50415353" in result.lower() or "bad00001" in result.lower():
                    break
            send("stop")
            send("pmemsave", val=0x20000000, size=32, filename="result.bin")
            send("quit")
            if proc.wait(timeout=5):
                raise RuntimeError("QEMU exit error")
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
    words = struct.unpack("<8I", (elf.parent/"result.bin").read_bytes())
    if words != EXPECTED:
        raise RuntimeError(f"unexpected QEMU result {words}, error line {words[1]}")
    print("PASS QEMU", version, "7 IRQs, 6 service calls, 192 B, 5 frames, 1 gap, 1 restart")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zig", default="zig")
    parser.add_argument("--qemu", help="path to qemu-system-arm")
    parser.add_argument("--f1-inc", type=Path, action="append", default=[],
                        help="F103 HAL, CMSIS and FreeRTOS GCC/ARM_CM3 header directories (repeat)")
    parser.add_argument("--f4-inc", type=Path, action="append", default=[],
                        help="optional real HAL/CMSIS includes, repeat for each directory")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        elf = Path(tmp)/"kernel.elf"
        cc = [args.zig, "cc", *FLAGS]
        for family, includes, flags in (("F103", args.f1_inc, M3_FLAGS),
                                        ("F407", args.f4_inc, FLAGS)):
            if not includes:
                continue
            dirs = [p.resolve(strict=True) for p in includes]
            if any(p == (ROOT/MODEL/sub).resolve() for p in dirs for sub in ("hal", "os")):
                raise ValueError("Test doubles are reserved for the model, supply vendor headers")
            if family == "F103" and not any((p/"portmacro.h").is_file() for p in dirs):
                raise ValueError("Include the FreeRTOS portable/GCC/ARM_CM3 directory")
            for name in ("cube_rx", "receiver", "demo"):
                cmd = [args.zig, "cc", *flags, *("-I"+str(p) for p in dirs), "-c",
                       HERE/(name+".c"), "-o", Path(tmp)/(family+"_"+name+".o")]
                subprocess.run(cmd, cwd=ROOT, check=True)
            print(f"PASS {family} adapter, task and demo compiled with supplied HAL/CMSIS headers")
        cmd = [*cc, "-DUDR_QEMU", "-I"+str(MODEL/"hal"),
               "-Wl,--gc-sections", "-Wl,-T,"+str(MODEL/"qemu.ld"),
               HERE/"cube_rx.c", HERE/"receiver.c", MODEL/"emulated.c", MODEL/"model.c",
               "bench/freertos_support/memory.c", KERNEL/"tasks.c", KERNEL/"list.c",
               KERNEL/"queue.c", PORT/"port.c", "-o", elf]
        subprocess.run(cmd, cwd=ROOT, check=True)
        print("PASS Cortex-M4 FreeRTOS executable with UART/DMA model")
        if args.qemu:
            emulate(args.qemu, elf)


if __name__ == "__main__":
    main()
