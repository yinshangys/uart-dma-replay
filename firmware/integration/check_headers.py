"""Recreate the pinned F1/F4 object builds. Networking is explicit and opt-in."""
import argparse
import hashlib
import json
from pathlib import Path
from subprocess import run
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PINNED = json.loads((HERE / "headers.json").read_text(encoding="utf-8"))


def verify(data, digest, path):
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"header does not match pinned SHA-256: {path}")


def prepare(cache, out, fetch):
    """Compile only with verified copies. Never overwrite a local header."""
    for key, spec in PINNED.items():
        prefix = ("https://raw.githubusercontent.com/"
                  f"{spec['repository']}/{spec['commit']}/{spec['include']}")
        for name, digest in spec["sha256"].items():
            src = cache / key / name
            if not src.exists():
                if not fetch:
                    raise FileNotFoundError(f"missing {src}, see docs/API.md or use --fetch")
                with urlopen(prefix + name, timeout=40) as response:
                    data = response.read(2 * 1024 * 1024)
                verify(data, digest, src)
                src.parent.mkdir(parents=True, exist_ok=True)
                with src.open("xb") as fp:
                    fp.write(data)
            data = src.read_bytes()
            verify(data, digest, src)
            dest = out / key / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, default=ROOT / "build/hal-headers")
    p.add_argument("--fetch", action="store_true", help="download missing pinned headers")
    p.add_argument("--zig", default="zig")
    p.add_argument("--qemu", help="also run the M4 kernel and peripheral model")
    args = p.parse_args()
    with TemporaryDirectory() as tmp:
        out = Path(tmp)
        prepare(args.cache, out, args.fetch)
        cmd = [sys.executable, str(HERE / "check_arm.py"), "--zig", args.zig]
        for family, names in (("f1", ("f1hal", "f1cmsis", "cmsis", "f1rtos")),
                              ("f4", ("f4hal", "f4cmsis", "cmsis"))):
            for name in names:
                cmd.extend([f"--{family}-inc", str(out / name)])
        if args.qemu:
            cmd.extend(["--qemu", args.qemu])
        run(cmd, cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
