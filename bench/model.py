"""Functional ARM test for the F4 RAM image. No board or timing claim.

Only the firmware executes on Unicorn. Python supplies a scripted RX stream,
register side effects and serial handler dispatch. There is no physical UART,
NVIC timing model or DWT. All generated captures carry the 0xFEED ID marker.
Needs unicorn==2.1.4 and pyelftools==0.32.
"""
import argparse
from pathlib import Path
from struct import pack, unpack, unpack_from

from elftools.elf.elffile import ELFFile
from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_MODE_MCLASS, UC_MODE_THUMB,
                     UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE)
from unicorn.arm_const import (UC_CPU_ARM_CORTEX_M4, UC_ARM_REG_LR, UC_ARM_REG_PC,
                               UC_ARM_REG_PRIMASK, UC_ARM_REG_SP)


BASE = 0x20000000
OUT = BASE + 0x8000
SIZE = 0x2040
RETURN = BASE + 0x1FFF0
USART = 0x40011000
DMA = 0x40026400
S2 = DMA + 0x40
ISER = 0xE000E104
ISPR = 0xE000E204
IPR = 0xE000E400
ICPR = 0xE000E284
D_IRQ, U_IRQ = 58, 37
HALF, FULL = 1 << 20, 1 << 21
IDLE = 1 << 4
LENGTHS = (10, 11, 12, 20, 21, 22, 31, 41)


def check(condition, msg):
    if not condition:
        raise RuntimeError(msg)


class Model:
    def __init__(self, elf, cable):
        self.cable = cable
        self.irq_return = None
        self.done = 0
        self.events = []
        self.sent = []
        self.sr_seen = False
        self.enabled = 0
        cpu = self.cpu = Uc(UC_ARCH_ARM, UC_MODE_MCLASS | UC_MODE_THUMB)
        cpu.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M4)
        cpu.mem_map(BASE, 0x20000)
        cpu.mem_map(0x40000000, 0x30000)
        cpu.mem_map(0xE0000000, 0x10000)
        cpu.mem_map(0xE0042000, 0x1000)
        self.put(0xE0042000, 0xFEED0413)  # reserved fixture marker
        self.put(USART, 0xC0)           # always ready to transmit
        self.put(0x40023800, 0x83)      # reset HSI
        with elf.open("rb") as stream:
            image = ELFFile(stream)
            check(image['e_machine'] == 'EM_ARM', "expected ARM ELF")
            unmask = set()
            for seg in image.iter_segments():
                if seg['p_type'] != 'PT_LOAD':
                    continue
                start = seg['p_vaddr']
                end = start + seg['p_memsz']
                check(BASE <= start <= end <= BASE + 0x20000, "not a RAM image")
                blob = seg.data()
                if blob:
                    cpu.mem_write(start, blob)
                if seg['p_flags'] & 1:
                    # Hook only the instruction immediately after CPSIE i.
                    unmask.update(start + off + 2 for off in range(0, len(blob)-1, 2)
                                  if blob[off:off+2] == b'\x62\xb6')
        check(unmask, "no CPSIE i instruction")
        for addr in unmask:
            cpu.hook_add(UC_HOOK_CODE, self.release, begin=addr, end=addr)
        for addr in (USART+4, S2+4, DMA+8, ISER, ICPR, OUT+8):
            cpu.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=addr, end=addr)
        cpu.hook_add(UC_HOOK_MEM_READ, self.read_data, begin=USART+4, end=USART+4)
        if cable:
            cpu.hook_add(UC_HOOK_MEM_READ, self.read_status, begin=USART, end=USART)
        cpu.reg_write(UC_ARM_REG_SP, self.get(BASE))
        cpu.reg_write(UC_ARM_REG_PRIMASK, 1)

    def get(self, addr):
        return unpack("<I", self.cpu.mem_read(addr, 4))[0]

    def put(self, addr, value):
        self.cpu.mem_write(addr, pack("<I", value))

    def pending(self, irq, active):
        mask = 1 << (irq - 32)
        bits = self.get(ISPR)
        self.put(ISPR, bits | mask if active else bits & ~mask)

    def read_status(self, cpu, access, addr, size, value, user):
        self.sr_seen = True

    def read_data(self, cpu, access, addr, size, value, user):
        if self.sr_seen:
            self.put(USART, self.get(USART) & ~IDLE)
            self.pending(U_IRQ, False)
            self.sr_seen = False

    def write(self, cpu, access, addr, size, value, user):
        if addr == OUT+8 and value in (2, 3):
            self.done = value
            cpu.emu_stop()
        elif addr == ISER:
            self.enabled |= value
        elif addr == ICPR:
            self.put(ISPR, self.get(ISPR) & ~value)
        elif addr == DMA+8:  # LIFCR
            self.put(DMA, self.get(DMA) & ~value)
            if not (self.get(DMA) & (HALF | FULL)):
                self.pending(D_IRQ, False)
        elif addr == S2+4 and value:
            check(value == 20, "unexpected DMA capacity")
            self.sent.append(bytearray())
            self.events.append([])
        elif addr == USART+4:
            self.transmit(value & 255)

    def transmit(self, byte):
        check(self.sent and len(self.sent) <= 2*len(LENGTHS), "unexpected TX")
        check(self.get(USART+12) & 0x200C == 0x200C, "UE/TE/RE missing")
        self.sent[-1].append(byte)
        if not self.cable:
            return
        cr = self.get(S2)
        check((cr >> 25) & 7 == 4 and cr & 0x519 == 0x519,
              "expected CH4, MINC, CIRC, TCIE, HTIE and EN")
        check(self.get(S2+8) == USART+4 and self.get(USART+20) & 0x40,
              "PAR or DMAR missing")
        remaining = self.get(S2+4)
        check(1 <= remaining <= 20, "invalid NDTR")
        self.cpu.mem_write(self.get(S2+12) + 20-remaining, bytes([byte]))
        remaining -= 1
        self.put(S2+4, remaining or 20)
        if remaining in (10, 0):
            self.put(DMA, self.get(DMA) | (HALF if remaining else FULL))
            self.pending(D_IRQ, True)
        # The fixture advances to the end of a burst and through its idle gap.
        if len(self.sent[-1]) == LENGTHS[(len(self.sent)-1)//2]:
            self.sr_seen = False
            self.put(USART, self.get(USART) | IDLE)
            if self.get(USART+12) & IDLE:
                self.pending(U_IRQ, True)

    def release(self, cpu, address, size, user):
        if self.get(ISPR) & self.enabled and not cpu.reg_read(UC_ARM_REG_PRIMASK):
            self.irq_return = address
            cpu.emu_stop()

    def dispatch(self):
        # Ordinary calls into the actual handlers, restoring the foreground CPU
        # afterwards. This does not exercise exception entry, stacking or tail-chaining.
        for _ in range(3):
            pending = self.get(ISPR) & self.enabled
            todo = [i for i in (U_IRQ, D_IRQ) if pending & (1 << (i-32))]
            if not todo:
                return
            irq = min(todo, key=lambda i: (self.cpu.mem_read(IPR+i, 1)[0], i))
            self.events[-1].append((len(self.sent[-1]), irq))
            self.pending(irq, False)
            context = self.cpu.context_save()
            vector = self.get(BASE + 4 * (16+irq))
            check(vector & 1, f"missing handler {irq}")
            self.cpu.reg_write(UC_ARM_REG_LR, RETURN | 1)
            self.cpu.emu_start(vector, RETURN, timeout=2_000_000)
            check(self.cpu.reg_read(UC_ARM_REG_PC) == RETURN, f"IRQ {irq} stalled")
            self.cpu.context_restore(context)
        raise RuntimeError("unexpected interrupt loop")

    def run(self):
        entry = self.get(BASE+4)
        try:
            for _ in range(160):
                self.irq_return = None
                self.cpu.emu_start(entry, RETURN, timeout=10_000_000)
                if self.done:
                    break
                check(self.irq_return, "firmware stopped without a result")
                entry = self.irq_return | 1
                self.dispatch()
        except (UcError, RuntimeError) as exc:
            pc = self.cpu.reg_read(UC_ARM_REG_PC)
            raise RuntimeError(f"{exc}, pc={pc:#x}, bursts={list(map(len,self.sent))}, "
                               f"pending={self.get(ISPR):#x}") from exc
        status, error = self.get(OUT+8), self.get(OUT+16)
        check((status, error) == ((2, 0) if self.cable else (3, 4)),
              f"unexpected state={status}, error={error}, TX={list(map(len,self.sent))}, "
              f"IRQ={self.events[-1:]}")
        if self.cable:
            check(list(map(len, self.sent)) == [n for n in LENGTHS for _ in range(2)],
                  "unexpected sent lengths")
            for i, events in enumerate(self.events):
                n = len(self.sent[i])
                boundary = n // 10 * 10
                want = [(k,D_IRQ) for k in range(10, boundary, 10)]
                order = (U_IRQ, D_IRQ) if i%2 else (D_IRQ, U_IRQ)
                want.extend((n, irq) for irq in order)
                check(events == want, f"IRQ sequence differs in case {i}: {events}")
        data = bytes(self.cpu.mem_read(OUT, SIZE))
        check(self.get(OUT+28) == 0xFEED0413 and not self.get(OUT+32),
              "expected fixture chip marker and no timing evidence")
        if self.cable:
            verify_output(data)
        print(f"Functional model | cable={self.cable}, state={status}, error={error}, "
              f"cases={len(self.sent)}, callbacks={sum(map(len,self.events))}")
        return data


def verify_output(data):
    """Independent final payload oracle for the 16 deliberate pending pairs."""
    check(unpack_from("<4I", data) == (0x38524455, 1, 2, 16), "invalid report header")
    for i in range(16):
        base = 64 + 512*i
        n = LENGTHS[i//2]
        row = unpack_from("<5I", data, base)
        tx = bytes((19 + 73*(j%20) + 2*(j//20)) & 255 for j in range(n))
        # After a delayed boundary arrives last, a backward Size is interpreted
        # as a wrap. Read old or unwritten slots up to that boundary exactly once.
        ring = bytearray(20)
        for j, byte in enumerate(tx):
            ring[j%20] = byte
        extra = b""
        if i%2 and n%10:
            extra = bytes(ring[j%20] for j in range(n, n+20-n%10))
        check(row == (n, i%2, n//10+1, n+len(extra), n), f"row counts differ at {i}")
        for offset, expected in ((64, tx), (112, tx+extra), (176, tx), (480, ring)):
            start = base + offset
            check(data[start:start+len(expected)] == expected,
                  f"unexpected payload at case {i}, field {offset}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--disconnected", type=Path)
    args = parser.parse_args()
    for connected, path in ((True, args.output), (False, args.disconnected)):
        data = Model(args.elf, connected).run()
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)


if __name__ == "__main__":
    main()
