"""QMP runner for the offline Cortex-M3 receive-component tests."""
import json
import struct
import subprocess
from threading import Timer
import time

from engine import require


def run(qemu, out, ram, base, result_addr, end, text_size, fill, expected):
    # Mirror only the reset vectors at address zero. All test code runs in SRAM.
    cmd = [qemu, "-M", "stm32vldiscovery", "-cpu", "cortex-m3", "-nodefaults",
           "-display", "none", "-serial", "none", "-monitor", "none", "-qmp", "stdio",
           "-kernel", "vectors.bin", "-device",
           f"loader,file=emulated_sram.bin,addr={base:#x},force-raw=on"]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          cwd=out, text=True) as proc:
        def receive():
            line = proc.stdout.readline()
            require(line, "QEMU timed out or closed QMP unexpectedly")
            return json.loads(line)

        def send(op, **args):
            proc.stdin.write(json.dumps(dict(execute=op, arguments=args)) + "\n")
            proc.stdin.flush()
            while True:
                response = receive()
                if "error" in response:
                    raise RuntimeError(response["error"])
                if "return" in response:
                    return response["return"]

        # Bound both boot time and QMP reads on Windows and POSIX.
        timer = Timer(30, proc.kill)
        timer.start()
        try:
            print("QEMU", receive()["QMP"]["version"]["qemu"])
            send("qmp_capabilities")
            for _ in range(100):
                time.sleep(.1)
                status = send("human-monitor-command",
                              **{"command-line": f"xp /1wx {result_addr:#x}"})
                if "50415353" in status.lower() or "bad00001" in status.lower():
                    break
            send("stop")
            dump = out / "qemu_after.bin"
            send("pmemsave", val=base, size=len(ram), filename=dump.name)
            after = dump.read_bytes()
            send("quit")
            require(proc.wait(timeout=5) == 0, "QEMU exit error")
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()

    require(len(after) == len(ram), "incomplete SRAM dump")
    result = struct.unpack_from("<5I", after, result_addr - base)
    require(result == expected, f"unexpected result {result}, generated line {result[1]}")
    require(after[:text_size] == ram[:text_size], "code changed during execution")
    untouched = next((i for i, b in enumerate(after[end-base:]) if b != fill),
                     len(ram) - (end - base))
    require(untouched >= 128, "less than 128 untouched bytes below the stack")
    print(f"PASS QEMU: {result[2]} bytes, {result[3]} frames, {result[4]} gaps, "
          f"{untouched} B untouched below stack (synthetic input)")
