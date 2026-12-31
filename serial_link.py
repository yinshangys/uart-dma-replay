"""Generate or audit one framed UART burst offline. Only 'send' opens a port."""
import argparse
import binascii
import json
from pathlib import Path
import struct
import sys


FRAME_COUNT = 26
PAYLOAD_BYTES = 33
WIRE_BYTES = 41  # 4 header + 33 payload + 2 CRC + 1 COBS overhead + 1 delimiter
FAULTS = ("none", "crc", "delimiter")


def _payload(seq):
    return bytes((19 + 73*j + 31*seq + 7*(seq >> 8)) & 255 for j in range(PAYLOAD_BYTES))


def _encode_frame(seq, bad_crc=False):
    body = struct.pack("<BHB", 0xA5, seq, PAYLOAD_BYTES) + _payload(seq)
    crc = binascii.crc_hqx(body, 0xFFFF) ^ int(bad_crc)
    raw = body + struct.pack("<H", crc)
    # A 39-byte frame cannot reach COBS's 254-byte run limit.
    return b"".join(bytes([len(run) + 1]) + run for run in raw.split(b"\x00"))


def make_stream(fault="none", frame=12) -> bytes:
    """Build one burst. Optionally flip one CRC bit or omit one delimiter."""
    if fault not in FAULTS or frame not in range(FRAME_COUNT):
        raise ValueError("expected none, crc or delimiter and a frame number from 0 to 25")
    data = bytearray()
    for seq in range(FRAME_COUNT):
        data.extend(_encode_frame(seq, fault == "crc" and frame == seq))
        if fault != "delimiter" or frame != seq:
            data.append(0)
    return bytes(data)


def decode_frame(encoded: bytes) -> tuple[int, bytes]:
    """Validate a test frame without its delimiter. The stream enforces ordering."""
    if len(encoded) != WIRE_BYTES - 1:
        raise ValueError("encoded length")
    if 0 in encoded:
        raise ValueError("embedded delimiter")
    raw = bytearray()
    pos = 0
    while pos < len(encoded):
        end = pos + encoded[pos]
        if end > len(encoded):
            raise ValueError("COBS run overrun")
        raw.extend(encoded[pos+1:end])
        if end < len(encoded):
            raw.append(0)
        pos = end
    magic, seq, size = struct.unpack_from("<BHB", raw)
    if magic != 0xA5 or size != PAYLOAD_BYTES:
        raise ValueError("header")
    if binascii.crc_hqx(raw[:-2], 0xFFFF) != int.from_bytes(raw[-2:], "little"):
        raise ValueError("CRC")
    payload = bytes(raw[4:-2])
    if payload != _payload(seq):
        raise ValueError("payload mismatch")
    return seq, payload


def audit_stream(data: bytes) -> dict:
    """Audit a single complete binary capture. Resume at each zero delimiter."""
    seqs, errors = [], []
    offset = 0
    for chunk in data.split(b"\x00")[:-1]:
        try:
            seq, _ = decode_frame(chunk)
            seqs.append(seq)
        except ValueError as exc:
            errors.append({"offset": offset, "length": len(chunk), "error": str(exc)})
        offset += len(chunk) + 1
    if offset < len(data):
        errors.append({"offset": offset, "length": len(data) - offset,
                       "error": "missing final delimiter"})
    target = list(range(FRAME_COUNT))
    return {"ok": not errors and seqs == target, "bytes": len(data),
            "valid_frames": len(seqs), "sequences": seqs,
            "missing": sorted(set(target) - set(seqs)), "errors": errors}


def send_stream(data: bytes, port: str, baud: int) -> int:
    """Return bytes written and flushed locally. No RX is performed."""
    if not port.strip() or baud <= 0:
        raise ValueError("specify a nonempty port and a positive baud rate")
    try:
        from serial import Serial
    except ImportError as exc:
        raise RuntimeError("send requires pyserial (python -m pip install pyserial)") from exc
    sent = 0
    with Serial(port=port, baudrate=baud, bytesize=8, parity="N", stopbits=1,
                xonxoff=False, rtscts=False, dsrdtr=False, write_timeout=5) as link:
        while sent < len(data):
            n = link.write(data[sent:])
            if not n or n < 0 or n > len(data) - sent:
                raise OSError(f"invalid write count after {sent} bytes")
            sent += n
        link.flush()
    return sent


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    generate = commands.add_parser("generate", help="create a new binary reference file")
    generate.add_argument("file", type=Path)
    audit = commands.add_parser("audit", help="check one binary burst against the clean reference")
    audit.add_argument("file", type=Path)
    send = commands.add_parser("send", help="open the selected port and transmit one burst")
    send.add_argument("--port", required=True)
    send.add_argument("--baud", type=int, required=True)
    for sub in (generate, send):
        sub.add_argument("--fault", choices=FAULTS, default="none")
        sub.add_argument("--frame", type=int, default=12, help="fault position, 0..25 (default 12)")
    args = parser.parse_args(argv)
    try:
        if args.action == "audit":
            report = audit_stream(args.file.read_bytes())
            print(json.dumps(report))
            return 0 if report["ok"] else 1
        data = make_stream(args.fault, args.frame)
        report = {"action": args.action, "fault": args.fault,
                  "fault_frame": args.frame if args.fault != "none" else None}
        if args.action == "generate":
            with args.file.open("xb") as f:
                report["generated_bytes"] = f.write(data)
        else:
            count = send_stream(data, args.port, args.baud)
            report.update(port=args.port, baud=args.baud, host_written_bytes=count,
                          receiver_verified=False)
        print(json.dumps(report))
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"{args.action}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
