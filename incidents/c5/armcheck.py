"""Optional STM32C542xx compile-only check using local, unmodified header trees."""
import argparse
from hashlib import sha1, sha256
import itertools
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from engine import read_json, require
from incidents import c5

ARM = c5.RESULT.parent / "arm"
SWITCHES = ("USE_HAL_CHECK_PROCESS_STATE", "USE_HAL_UART_REGISTER_CALLBACKS",
            "USE_HAL_UART_DMA", "USE_HAL_DMA_MODULE")


def configure(template):
    def keep(m):
        return m[0] if m[2] in ("RCC", "UART") else m[1] + "0U"

    text = re.sub(r"(#define USE_HAL_(\w+)_MODULE[ \t]+)1U?", keep, template)
    for key in SWITCHES:
        text, n = re.subn(r"^#define " + key + r"\s+\dU?\s*$",
                          "/* set " + key + " on command line */", text, flags=re.M)
        require(n == 1, "unexpected configuration switch " + key)
    return text.encode()


def stage(folder, trees, info):
    raw = (trees["hal"] / c5.UART).read_bytes()
    require(sha256(raw).hexdigest() == c5.PINS["current"]["uart"], "check UART version and LF endings")
    (folder / "current.c").write_bytes(raw)
    (folder / "rearm.c").write_bytes(c5._proposal(raw.decode()).encode())
    for key, expected in read_json(ARM / "input-blobs.json")["digests"].items():
        name, rel = key.split("|")
        data = (trees[name] / rel).read_bytes()
        blob = b"blob %d\0" % len(data) + data
        require(sha1(blob).hexdigest() == expected, "wrong Git blob or line endings for " + key)
        dest = folder / (rel.removeprefix("CMSIS/Core/Include/") if name == "cmsis" else Path(rel).name)
        if dest.name == "stm32c5xx_hal_conf.h":
            data = configure(data.decode().replace("\r\n", "\n"))
            require(sha256(data).hexdigest() == info["configuration_sha256"], "unexpected HAL config")
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes(data)


def sequence(asm, source, checked, registered):
    def body(name):
        _, found, tail = asm.partition("\n" + name + ":\n")
        require(found, "missing assembly label " + name)
        return tail.partition(".Lfunc_end")[0]

    exclusive = bool(re.search(r"\bldrex\b", body("HAL_UART_Receive_IT")))
    require(exclusive == bool(checked), "unexpected state check")
    store_line = 5874 if source == "current" else 5868
    callback_line = (5870 if registered else 5872) + int(source == "rearm")
    line = None
    ordered = []
    for text in body("HAL_UART_IRQHandler").splitlines():
        if text.strip().startswith(".loc"):
            tag = re.match(r"\s*\.loc\s+1\s+(\d+)", text)
            line = int(tag[1]) if tag else None
            continue
        instr = " ".join(text.partition("@")[0].split())
        if ((line == store_line and instr.startswith("str ")) or
                (line == callback_line and
                 re.fullmatch(r"b(lx|x) r\d+|b(l|\.w)? HAL_UART_RxCpltCallback", instr))):
            ordered.append(dict(source_line=line, asm=instr))
    expected = [callback_line, store_line]
    if source == "rearm":
        expected.reverse()
    require([t["source_line"] for t in ordered] == expected, "unexpected callback/store sequence")
    return ordered


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("hal", "device", "cmsis"):
        parser.add_argument("--" + name, type=Path, required=True, help="source tree with original line endings")
    parser.add_argument("--zig", default="zig", help="Zig 0.13.0 executable")
    opts = parser.parse_args()
    exe = shutil.which(opts.zig)
    require(exe, "Zig executable not found")
    zig = Path(exe).resolve()
    info = read_json(ARM / "summary.json")
    require(subprocess.check_output([zig, "version"], text=True).strip() == info["compiler"],
            "use the compiler version in arm/summary.json")
    inc = zig.parent / "lib/libc/include"
    compiler = [zig, "cc", "-target", "thumb-freestanding-eabi", "-mcpu=cortex_m33", "-ffreestanding",
                "-idirafter", inc / "arm-linux-musl", "-idirafter", inc / "generic-musl",
                "-DSTM32C542xx", "-DUSE_HAL_DRIVER", "-I.", "-std=c11", "-O2", "-Wall", "-Werror"]
    rows = []
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        stage(work, vars(opts), info)
        for ver, chk, reg, dma in itertools.product(("current", "rearm"), range(2), range(2), range(2)):
            flags = [f"-D{k}={v}" for k, v in zip(SWITCHES, (chk, reg, dma, dma))]
            base = compiler + flags
            subprocess.run([*base, "-c", ver + ".c", "-o", "uart.o"], check=True, cwd=work)
            subprocess.run([*base, "-gline-tables-only", "-S", ver + ".c", "-o", "uart.s"],
                           check=True, cwd=work)
            ordered = sequence((work / "uart.s").read_text(encoding="utf8"), ver, chk, reg)
            rows.append(dict(version=ver, check=chk, registered=reg, dma_compiled=dma,
                             receive_it_ldrex=bool(chk), ordered=ordered))
    require(rows == read_json(ARM / "instruction-order.json"), "assembly differs from recorded evidence")
    print("PASS: all 16 Cortex-M33 builds and callback/store pairs match. No firmware executed.")


if __name__ == "__main__":
    main()
