"""Check the two firmware cursors against STM32CubeF4 and the sent bytes.

The host supplies stable DMA snapshots. No probe or board is accessed.
First use fetches two SHA-256-pinned files. Use --offline after that.
"""
import argparse
import ctypes as ct
import subprocess
import sys

from engine import BUILD, IDLE, TC, U8, U16, compile_lib, execute, pattern, require, verdict
from ports.campaign import check_baseline, event_list, pending, primary, split_holdout
from ports.loader import compile_port, port_spec

N = port_spec("cube").RING
Buffer = U8 * N


def build_cursor():
    # Export one function on Windows without adding host code to the firmware.
    source = BUILD / "cross_cursor.c"
    source.write_text("""\
#include "bench/cursor.c"
#ifdef _WIN32
__declspec(dllexport)
#endif
uint16_t compare_cursor(uint16_t *pos, uint16_t n, uint16_t sample,
                        uint8_t mode, const volatile uint8_t *ring, uint8_t *out)
{
    return udr_deliver(pos, n, sample, mode, ring, out);
}
""", encoding="ascii")
    fn = compile_lib(source, "cross_cursor").compare_cursor
    fn.argtypes = [ct.POINTER(U16), U16, U16, U8, ct.POINTER(U8), ct.POINTER(U8)]
    fn.restype = U16
    return fn


def transitions(cube, deliver):
    """Exercise every old_pos / Size pair using distinct data in each slot."""
    ring = Buffer(*range(1, N + 1))
    a, b = Buffer(), Buffer()
    checked = 0
    for old in range(N + 1):
        for size in range(1, N + 1):
            cube.rx_reset(N)
            if old:
                require(cube.rx_event(IDLE, old, ring, a) == old, "Cube setup failed")
            cursor = U16(old)
            x = cube.rx_event(IDLE, size, ring, a)
            y = deliver(ct.byref(cursor), N, size, 0, ring, b)
            require(x == y <= N and a[:x] == b[:y] and cursor.value == size,
                    f"Size output differs at old={old}, Size={size}")
            # The application keeps old_pos private. A probe at N reveals the
            # final cursor through the length and contents of its unread suffix.
            z = cube.rx_event(TC, N, ring, a)
            require(z == N - size and a[:z] == ring[size:],
                    f"Cube cursor differs at old={old}, Size={size}")
            checked += 1
    print(f"Cube vs Size: {checked} transitions matched.", flush=True)


class Comparison:
    """One engine ring is shared read-only by all three C implementations."""

    def __init__(self, cube, deliver, tx, rows):
        self.cube, self.deliver = cube, deliver
        self.tx, self.rows = tx, rows

    def rx_reset(self, n):
        require(n == N, "unexpected ring size")
        self.cube.rx_reset(n)
        self.size, self.live = U16(), U16()
        self.i = self.written = 0
        self.ndtr_bytes = bytearray()
        self.buf = Buffer()

    def rx_event(self, kind, pos, ring, out):
        at, irq, reported = self.rows[self.i]
        require((kind, pos) == (irq, reported), "unexpected event order")
        require(0 <= at - self.written < N, "a full unseen lap is ambiguous")
        count = self.cube.rx_event(kind, pos, ring, out)
        size = self.deliver(ct.byref(self.size), N, pos, 0, ring, self.buf)
        require(size == count <= N and out[:count] == self.buf[:size] and self.size.value == pos,
                f"Size differs from Cube at event {self.i}")
        # Derive NDTR from actual cumulative writes, never from HAL Size.
        ndtr = N - at % N
        live = self.deliver(ct.byref(self.live), N, ndtr, 1, ring, self.buf)
        require(live == at - self.written and self.live.value == at % N and
                bytes(self.buf[:live]) == self.tx[self.written:at],
                f"NDTR delivery differs from TX at event {self.i}")
        self.ndtr_bytes.extend(self.buf[:live])
        self.i += 1
        self.written = at
        return count


def suite(cube, deliver, offline, name, cases, order, expected, distinct=None):
    errors = total = callbacks = 0
    for case in cases:
        length = sum(case.bursts)
        tx = bytes(range(length)) if name == "split" else pattern(length, N)
        rows = event_list("cube", case, order, offline)
        if distinct is not None:
            distinct.add((tx, tuple(rows)))
        app = Comparison(cube, deliver, tx, rows)
        try:
            result, _ = execute(app, N, tx, rows)
            require(app.i == len(rows), "incomplete replay")
            require(verdict(tx, app.ndtr_bytes)["kind"] == "pass", "NDTR stream differs")
            # The altered order is a positive control. For d=1,2 bytes past a
            # boundary, a stale Size causes N-d extra bytes after the valid TX.
            d = length % (N // 2)
            if order == "idle-first" and d:
                require(result == {"kind": "extra", "offset": length, "received": length + N - d},
                        f"unexpected delayed-boundary result {result}")
            else:
                require(result["kind"] == "pass", f"unexpected Cube result {result}")
        except ValueError as exc:
            raise ValueError(f"{name} / {order} / {case}: {exc}") from exc
        errors += result["kind"] != "pass"
        callbacks += len(rows)
        total += 1
    require((total, errors) == expected, f"{name} changed: {total} cases, {errors} differences")
    print(f"{name} / {order}: {total} runs, {callbacks} callbacks. "
          f"TX differences: Cube={errors}, Size={errors}, NDTR=0.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="use only cached upstream files")
    args = parser.parse_args()
    check_baseline()
    require(N == 20, "the pinned F446RE example uses a 20-byte ring")
    print("Compiling the firmware cursor, Cube receiver and HAL branches...", flush=True)
    cube = compile_port("cube", args.offline)
    deliver = build_cursor()
    transitions(cube, deliver)
    distinct = set()
    for name, cases, count in (("primary", primary(N), 794), ("split", split_holdout(N), 7020)):
        suite(cube, deliver, args.offline, name, cases, "paired", (count, 0), distinct)
    require(len(distinct) == 6070, "distinct input count changed")
    print(f"Main grid: {len(distinct)} distinct TX and event sequences.")
    for order, errors in (("paired", 0), ("idle-first", 10)):
        suite(cube, deliver, args.offline, "pending", pending(N), order, (15, errors))
    print("PASS: host-side comparison matched at every callback.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print("ERROR:", exc, file=sys.stderr)
        sys.exit(2)
