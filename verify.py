"""Regression matrix. Run from a clean source tree with --upstream to include ST."""
import argparse
import json
from pathlib import Path

from engine import Case, DEFAULT, ROOT, make_trace, read_trace, replay, require, save_trace
from search_cases import search

SAMPLES = ROOT / "samples"
VIEWER = ROOT / "viewer.html"
BEGIN = "/* DEMOS-BEGIN */"
END = "/* DEMOS-END */"
# Samples are intentionally distinct from the search algorithm and its inputs.
FIXTURES = (
    ("01-before", "旧版 HAL · 192 字节只交付 64 字节", "before", DEFAULT, Case(128, (192,))),
    ("02-after", "修复版 HAL · 相同发送序列", "after", DEFAULT, Case(128, (192,))),
    ("03-overwrite", "旧版 HAL · 第 65 字节被覆盖", "before", DEFAULT, Case(128, (193,))),
    ("04-rescue", "旧版 HAL · 空闲回调补齐数据", "before", DEFAULT, Case(128, (128,))),
    ("05-tc", "应用错误 · 全满回调延后一个字节", "model", "bad_tc.c", Case(128, (129,), 1)),
    ("06-idle", "应用错误 · 两段短消息重复交付", "model", "bad_idle.c", Case(128, (1, 1))),
    ("07-wrap", "应用错误 · 回绕遗漏末字节", "model", "bad_wrap.c", Case(128, (128,))),
    ("08-length", "应用错误 · 把位置当成长度", "model", "bad_length.c", Case(128, (64,))),
)


def receiver(item):
    return item if isinstance(item, Path) else ROOT / "examples" / item


def check_samples(live, write):
    demos = []
    for slug, title, source, adapter, case in FIXTURES:
        path = SAMPLES / (slug + ".json")
        if live or source == "model":
            obj = make_trace(case, receiver(adapter), source, title)
            if write:
                save_trace(path, obj)
            require(obj == read_trace(path), f"sample changed: {slug}")
        else:
            obj = read_trace(path)
        require(replay(obj, receiver(adapter))[1] is None, f"replay drift: {slug}")
        demos.append(obj)
    html = VIEWER.read_text(encoding="utf8")
    head, tail = html.split(BEGIN)
    embedded, foot = tail.split(END)
    if write:
        body = json.dumps(demos, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
        VIEWER.write_text(head + BEGIN + body + END + foot, encoding="utf8")
    else:
        require(json.loads(embedded) == demos, "viewer samples are stale")
    print("Matched 8 stored traces and viewer data.", flush=True)


def run_matrix(live):
    jobs = [("model", DEFAULT, None)]
    if live:
        jobs += [("before", DEFAULT, Case(128, (192,))), ("after", DEFAULT, None)]
    jobs += [("model", "bad_tc.c", Case(128, (129,), 1)), ("model", "bad_wrap.c", Case(128, (128,))),
             ("model", "bad_idle.c", Case(128, (1, 1))), ("model", "bad_length.c", Case(128, (1, 1)))]
    summary = []
    for mode, adapter, expected in jobs:
        path = receiver(adapter)
        case, stats = search(128, 384, 2, 256, 407, path, mode)
        print(f"{mode:6s} {path.name:14s} {stats['failed_single']:4d}/{stats['single']} single, "
              f"{stats['failed_multi']:3d}/{stats['multi']} multi   {case}", flush=True)
        require(case == expected, f"unexpected result for {mode} {path.name}: {case!r}")
        if case:
            obj = make_trace(case, path, mode)
            require(replay(obj, path)[1] is None, "reduction is not reproducible")
            if mode == "model":
                require(replay(obj)[0]["result"]["kind"] == "pass", "reference failed on reduced case")
            if mode == "before":
                require(make_trace(case, DEFAULT, "after")["result"]["kind"] == "pass", "ST fix failed")
        summary.append({"source": mode, "adapter": path.name, "counts": stats,
                        "reduced": vars(case) if case else None})
    out = ROOT / "build" / "matrix.json"
    out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf8")
    print("PASS: expected historical and deliberate failures reproduced. See build/matrix.json.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", action="store_true", help="compile and scan both pinned HAL revisions")
    parser.add_argument("--refresh", action="store_true", help="maintainers: replace saved traces and viewer data")
    args = parser.parse_args()
    if args.refresh and not args.upstream:
        parser.error("--refresh needs --upstream")
    check_samples(args.upstream, args.refresh)
    run_matrix(args.upstream)
