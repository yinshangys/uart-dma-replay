"""Build the standalone offline reader for the close and reopen experiment."""
import json
from pathlib import Path

from engine import ROOT, read_json
from .lifecycle import RESULT, check


def render(data):
    check(data)
    folder = Path(__file__).parent
    template = (folder / "viewer.html").read_text(encoding="utf8")
    code = (folder / "viewer.js").read_text(encoding="utf8")
    encoded = json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
    return template.replace("__CODE__", code).replace("__FACTS__", encoded)


if __name__ == "__main__":
    path = ROOT / "build" / "modem-pipe.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(render(read_json(RESULT)).encode())
    print(path)
