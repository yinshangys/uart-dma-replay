"""Deterministic 8N1 reference streams and host write schedules for v1.9."""
import binascii
from dataclasses import dataclass
from functools import reduce
from operator import xor
import struct

RATES = (115200, 1000000)
CASES = ("blind30", "tail30", "edge63", "edge64", "edge65", "edge127", "edge128",
         "edge129", "control", "delayed", "clean", "damaged", "split",
         "random17", "random43", "random89")


def frame(seq, length, damage=False):
    raw = struct.pack("<BHB",0xa5,seq,length) + bytes((seq*19+i*73)%11 for i in range(length))
    crc = binascii.crc_hqx(raw,0xffff)
    if damage:
        raw = raw[:8] + bytes([raw[8]^1]) + raw[9:]
    raw += struct.pack("<H",crc)
    return b"".join(bytes([len(run)+1])+run for run in raw.split(b"\x00")) + b"\x00"


def random_cases(seed):
    # Specify the generator completely: same bytes and splits on all Python versions.
    def draw(span):
        nonlocal seed
        seed = (1664525*seed+1013904223) & 0xffffffff
        return (seed>>8) % span
    sizes = [0,48]+[draw(49) for _ in range(22)]
    left = sum(sizes)+8*len(sizes)
    chunks = [1]
    left -= 1
    while left:
        chunk = min(left, 20+draw(87))
        chunks.append(chunk)
        left -= chunk
    return sizes, chunks


@dataclass(frozen=True)
class Vector:
    name: str
    baud: int
    mode: int
    wire: bytes
    chunks: tuple
    valid: tuple
    pause_ms: int
    run: int

    @property
    def case(self):
        return f"{self.name}-{self.baud}-r{self.run}"

    @property
    def config(self):
        words = [0x1931f103, self.mode, self.baud, len(self.wire),
                 (64000000+self.baud//2)//self.baud, len(self.valid), self.run]
        return struct.pack("<8I",*words,reduce(xor,words))

    @property
    def admitted(self):
        if self.mode == 4:
            return b""
        return self.wire[128:] if self.mode == 2 else self.wire


def vector(name, baud, run=1):
    if name not in CASES or baud not in RATES or not 1 <= run <= 9:
        raise ValueError("unknown vector, speed or run")
    chunks = []
    pause = 20
    mode = {"delayed":2, "damaged":3, "blind30":4}.get(name, 1)
    if name in ("blind30","tail30"):
        sizes = [22]
    elif name.startswith("edge"):
        size = int(name[4:])
        sizes = [24]*((size+1)//32-1)
        sizes += [size-32*len(sizes)-8]
    elif name.startswith("random"):
        sizes,chunks = random_cases(int(name[6:]))
    elif name == "split":
        sizes = [24]*4
        # Stops inside header, body, immediately before and after delimiters.
        chunks = [1, 2, 27, 1, 32, 1, 1, 62, 1]
    else:
        sizes = [24]*8
        if name in ("control","delayed"):
            chunks = [128,128]
            pause = 80
    packets = [frame(i,n,mode==3 and i==2) for i,n in enumerate(sizes)]
    if mode==3:
        # Remove an encoded byte but preserve the delimiter. CRC fault at #2
        # and a structurally invalid COBS body at #5 are distinct failures.
        packets[5] = packets[5][:-2] + b"\0"
    skip = {1:(), 2:range(5), 3:(2,5), 4:(0,)}[mode]
    valid = tuple((i,n) for i,n in enumerate(sizes) if i not in skip)
    wire = b"".join(packets)
    chunks = tuple(chunks) or (len(wire),)
    if sum(chunks)!=len(wire) or min(chunks)<=0 or len(chunks)>28 or len(wire)>2048:
        raise ValueError("invalid write schedule")
    return Vector(name, baud, mode, wire, chunks, valid, pause if len(chunks)>1 else 0, run)


MATRIX = {v.case:v for baud in RATES for v in (vector(name,baud) for name in CASES)}
