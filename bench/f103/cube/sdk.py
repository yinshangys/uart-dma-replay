"""Check the exact STM32F1 and Arm headers and extra C units for the SRAM test."""
import argparse
from contextlib import contextmanager
from tempfile import TemporaryDirectory
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[3]
SPECS = json.loads((ROOT/"firmware/integration/headers.json").read_bytes())
EXTRA = json.loads(Path(__file__).with_name("sources.json").read_bytes())
CACHE = ROOT/"build/cube-sdk"


def manifest():
    for key in ("f1hal", "f1cmsis", "f1rtos", "cmsis"):
        meta = SPECS[key]
        prefix = "https://raw.githubusercontent.com/{repository}/{commit}/".format(**meta)
        for file, digest in meta["sha256"].items():
            yield key+"/"+file, prefix+meta["include"]+file, digest
        for file, (src, digest) in EXTRA.items():
            if file.split("/")[0] == key:
                yield file, prefix+src, digest


def check(root, fetch=False, *, stage=None):
    for name, url, digest in manifest():
        file = Path(root)/name
        if not file.exists() and fetch:
            with urlopen(url, timeout=40) as request:
                data = request.read(2*1024*1024)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"unexpected upstream content for {name}")
            file.parent.mkdir(exist_ok=True, parents=True)
            with file.open("xb") as out:
                out.write(data)
        raw = file.read_bytes() if file.is_file() else None
        if raw is None or hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError(f"missing or different SDK file {file}, see bench/f103/cube/README.md")
        if stage is not None:
            target = stage/name
            target.parent.mkdir(exist_ok=True, parents=True)
            with target.open("xb") as out:
                out.write(raw)


@contextmanager
def prepared(root):
    """Expose only verified files to the compiler, even for a shared cache."""
    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        check(root, stage=stage)
        yield stage


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--sdk", type=Path, default=CACHE)
    cli.add_argument("--fetch", action="store_true", help="download missing pinned sources")
    args = cli.parse_args()
    check(args.sdk, args.fetch)
    print(f"Verified {len(list(manifest()))} SDK files")
