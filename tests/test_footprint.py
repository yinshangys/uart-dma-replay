"""Check load accounting and exercise the live component harness without a board."""
import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

import footprint
from serial_link import make_stream

ROOT = footprint.ROOT


class FootprintTests(unittest.TestCase):
    def test_perf_memory_map(self):
        rows = footprint.board_sizes()
        self.assertEqual([(r["baud"], r["loaded_sram"], r["bss"]) for r in rows],
                         [(115200, 7860, 6860), (460800, 7860, 6860), (1000000, 7856, 6856)])
        for row in rows:
            self.assertEqual(row["loaded_sram"], sum(row[k] for k in
                             ("vectors", "text_including_rodata", "data")))
            self.assertEqual(sum(row[k] for k in ("loaded_sram", "bss", "capture", "msp_reserved",
                                                   "code_region_free", "capture_region_free")), 128*1024)

    def test_invalid_sections(self):
        elf = (footprint.DATA/"1000000.elf").read_bytes()
        with self.assertRaises(ValueError):
            footprint.sections(elf[:-10])
        header = footprint.ELF.unpack_from(elf)
        for offset in (18, header[6]+2*40+12, header[6]+5*40+20):
            damaged = bytearray(elf)
            damaged[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                footprint.sections(damaged)

    def test_cli_check_needs_no_compiler(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(footprint.main(["check", "--out", tmp]), 0)
            result = json.loads((Path(tmp)/"check.json").read_bytes())
            self.assertEqual(result, json.loads(stream.getvalue()))
            self.assertNotIn("components", result)
            self.assertEqual(len(result["perf"]), 3)

    def test_native_call_paths(self):
        cc = [s.strip('"') for s in shlex.split(os.environ.get("CC", "cc"), posix=os.name != "nt")]
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/"live.c"
            source.write_text(HOST.replace("INPUT", ",".join(map(str, make_stream()[:64]))), encoding="ascii")
            exe = Path(tmp)/("live.exe" if os.name == "nt" else "live")
            for core in range(1, 5):
                with self.subTest(core=core):
                    subprocess.run([*cc, "-std=c11", "-Os", "-Wall", "-Wextra", "-Werror",
                                    f"-DCORE={core}", "-Ibench", "-Ifirmware", str(source),
                                    "bench/cursor.c", "-o", str(exe)], check=True, cwd=ROOT)
                    subprocess.run([str(exe)], check=True, cwd=tmp)

    def test_arm_live_sections_when_zig_available(self):
        try:
            cmd = footprint.compiler()
        except ValueError:
            self.skipTest("Set ARM_CC to Zig cc to recompile the Cortex-M4 cores")
        if not shutil.which(cmd[0]):
            self.skipTest("Zig cc not found")
        with tempfile.TemporaryDirectory() as tmp:
            rows = footprint.build_components(tmp)
        self.assertEqual([r["core"] for r in rows], list(footprint.CORES))
        for row in rows:
            self.assertGreater(row["text"], 0)
            self.assertEqual(row["static_ram"], row["state_and_alignment"] + row["queue_storage"]
                             + row["snapshot"] + row["ring"])
        self.assertEqual(rows[3]["static_ram"]-rows[2]["static_ram"], 60)


HOST = r"""
#undef NDEBUG
#include <assert.h>
#include <string.h>
#include "footprint.c"
static unsigned received;
static void sink(uint16_t seq, const uint8_t *data, unsigned size) {
    assert(seq==0 && size==33 && data[0]==19);
    ++received;
}
int main(void) {
    static const uint8_t wire[]={INPUT};
    uint8_t raw[512];
    Command c={.action=RESET,.out=raw,.sink=sink,.ndtr=64,.flags=1};
    assert(udr_entry(&c)==1 && c.ring);
    memcpy(c.ring,wire,64);
    c.action=RECEIVE;
    assert(udr_entry(&c)==64);
#if CORE >= 2
    c.action=DRAIN;
    assert(udr_entry(&c)==64);
#endif
    assert(!memcmp(raw,wire,64) && received==(CORE>=3));
#if CORE == 4
    c.action=RAISE; c.flags=UDR_FAULT_ORE;
    assert(udr_entry(&c)==UDR_RX_BLOCKED);
    c.action=RECEIVE; c.flags=1;
    assert(udr_entry(&c)==0);
    c.action=REARM; c.result=1;
    assert(udr_entry(&c)==UDR_RX_RUNNING);
    c.action=RECEIVE;
    assert(udr_entry(&c)==64);
    c.action=DRAIN;
    assert(udr_entry(&c)==64 && received==1);
#endif
    return 0;
}
"""


if __name__ == "__main__":
    unittest.main()
