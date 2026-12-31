"""Build a single portable evidence viewer. Never opens a serial port."""
import json
from pathlib import Path
from statistics import median

from engine import read_json
from incidents.zephyrpipe import viewer as pipe_viewer
from incidents.cards import cards
from incidents.reports import collect
from incidents.view import render as render_incidents
import triage
import triage_sources
import triage_view
from bench.f103.cube import check as cube
from bench.f103.cube.replay import reconstruct
from bench.f103.endurance.check import check_archive as endurance
from bench.f103.idle.check import check_archive as idle
from bench.f103.external.audit import check_archive as speeds

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT/"docs"/"workbench"
OUT = ROOT/"build"/"lab"/"workbench.html"


def measurements():
    short = idle()
    long = endurance()[-1]
    cases = {}
    for r in short:
        item = {k:r[k] for k in ("baud", "case","frames","accepted","gaps","crc_errors","format_errors",
                                "peak","idle","noops","ht","tc","mask_ticks","wire_size","chunks")}
        item["seq"] = [e["a"] & 65535 for e in r["events"] if e["tag"]==3]
        item["faults"] = [e["a"] for e in r["events"] if e["tag"]==4]
        key = item["case"].split("-")[0]
        cases.setdefault(str(item["baud"]),{})[key]=item
    fast = [r for r in speeds() if r["baud"]==1000000 and r["bytes"]==1048576]
    clocks = dict(rate=median(r["bytes_per_s"] for r in fast))
    hold = reconstruct()
    rows = hold["archive"]
    return dict(cases=cases, long=long, clocks=clocks,
                cube=dict(rows=rows, summary=cube.summary(rows), image=cube.IMAGE,
                          hold_image=cube.HOLD, lineage=hold["lineage"]))


def render(data, diagnosis):
    template = (ASSETS/"template.html").read_text(encoding="utf8")
    css = (ASSETS/"style.css").read_text(encoding="utf8")
    js = (ASSETS/"app.js").read_text(encoding="utf8")
    payload = json.dumps(dict(data,diagnosis=diagnosis),ensure_ascii=False,
                         separators=(",",":"),allow_nan=False).replace("<",r"\u003c")
    return template.replace("@@CSS@@",css).replace("@@SCRIPT@@",js).replace("@@DATA@@",payload)


def build():
    data = measurements()
    data['incidents'] = render_incidents(cards(collect()))
    data['lifecycle'] = pipe_viewer.render(read_json(pipe_viewer.RESULT))
    sources = triage_sources.f407_traces() + triage_sources.idle_traces()
    reports = [triage.analyze(record) for record in sources]
    return render(data,triage_view.render(dict(schema=triage.REPORT,records=reports)))


if __name__=="__main__":
    html=build()
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_bytes(html.encode("utf8"))
    print(OUT)
