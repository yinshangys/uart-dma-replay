"""Paired host observations. Keep shipped callback order and altered order separate."""
import ast
from collections import Counter
import hashlib
import itertools

from engine import (BUILD, ROOT, SCHEMA, Case, capture, execute,
                    pattern, require, validate, verdict)
from ports.events import NATIVE, paired
from ports.loader import PORTS, Receiver, port_spec
from run import PINS
from search_cases import variants

# Hash original source bytes after LF normalization, including the final newline.
FROZEN = {
    "engine.py": "ed24ee9d941a2d45580a293fb898bc0aa8c69a49814065bd92ae3e4746bba339",
    "search_cases.py": "023077229ed695446f86029d19fec3fa3b4b2a2178c95f339fa771d1024cd410",
    "run.py": "2e58cfa2ee009f2c2c448d23193f6b0ff32d4130af5074487bf9e8aac7ac7a14",
    "receiver.c": "fe2d1bc7f8cc2d062d8008eb9573a826b50e52f2dc1af9d2c6cd2135498108e6",
    "rx.h": "5b4c753c2158278e399dd902a073e9a4d8325c3170a73a124c76718825d2fad7",
}
SOURCES = ("paired", "idle-first", "live-counter", "before", "after")
LABELS = {"paired": "DMA 先处理", "idle-first": "假设 IDLE 先处理",
          "live-counter": "IDLE 优先 · 按实时计数取位置",
          "before": "跨系列 L4 修复前", "after": "跨系列 L4 修复后"}


def _model(source):
    # The event generator, receiver calls and byte verdict form the experiment.
    # JSON parsing, CSV provenance and host replay are deliberately outside it.
    core = {"require", "integer", "check_ring", "Case", "schedule", "hal", "capture",
            "pattern", "load_receiver", "verdict", "execute", "make_trace", "hex_bytes"}
    nodes = []
    for node in ast.parse(source).body:
        if (isinstance(node, (ast.ClassDef, ast.FunctionDef)) and node.name in core or
                isinstance(node, ast.ImportFrom) and node.module == "run" or
                isinstance(node, ast.Assign) and any(getattr(t, "id", None) in
                    {"SCHEMA", "BY_NAME", "LIMIT", "MAX_EVENTS", "DEFAULT"} for t in node.targets)):
            nodes.append(ast.dump(node))
    return nodes


def check_baseline():
    for file, expected in FROZEN.items():
        # Preserve the full v0.5 source and its original digest after the trace IO split.
        path = ROOT / ("ports/reference/engine-v0.5.txt" if file == "engine.py" else file)
        data = path.read_bytes().replace(b"\r\n", b"\n")
        require(hashlib.sha256(data).hexdigest() == expected, f"v0.5 baseline changed: {file}")
        if file == "engine.py":
            require(_model(data) == _model((ROOT / file).read_bytes()), "v0.5 experiment logic changed")


def event_list(name, case, policy, offline=False):
    require(case.ring == port_spec(name).RING, "native ring size required")
    require(policy in SOURCES, "unrecognized policy")
    if policy in PINS:
        require(name != "majerle", "LL does not use the HAL Size callback")
        if offline:
            require((BUILD / policy / "stm32l4xx_hal_uart.c").is_file(), "no cached L4 HAL")
        return capture(case, policy)
    raw = paired(case, name, offline, idle_first=policy != "paired")
    if policy == "live-counter":
        # Counterfactual only: read one stable counter snapshot when serving each IRQ.
        return [(at, irq, (at % case.ring) or case.ring) for at, irq, _ in raw]
    return raw


def measure(name, case, policy, offline, tx, full=False):
    rows = event_list(name, case, policy, offline)
    sink = Receiver(name, rows, offline)
    result, logs = execute(sink, case.ring, tx, rows, record=full)
    require(sink.i == len(rows), "event count mismatch")
    if full:
        require(verdict(tx, bytes.fromhex("".join(row["out"] for row in logs))) == result,
                "trace output mismatch")
    return result, rows, logs


def make_record(name, case, policy="paired", offline=False, title=None):
    tx = pattern(sum(case.bursts), case.ring)
    result, rows, logs = measure(name, case, policy, offline, tx, True)
    source = LABELS[policy] + " · " + (NATIVE[name].upper() if policy not in PINS else PINS[policy][0][:7])
    obj = dict(schema=SCHEMA, name=title or f"{name} · {source}", ring=case.ring, tx=tx.hex(),
               events=logs, source=source, adapter=name, bursts=list(case.bursts), delay=case.delay,
               ht_delay=case.ht_delay, result=result, port_policy=policy)
    validate(obj)
    return obj


def primary(n):
    # Identical v0.5 search specification, scaled to the real ring size.
    yield from dict.fromkeys(variants(n, 3*n, 2, 256, 407))


def split_holdout(n):
    # Independently enumerate every two-burst partition of a 2..2N byte message.
    for length in range(2, 2*n + 1):
        for first in range(1, length):
            for tc, ht in itertools.product(range(3), repeat=2):
                yield Case(n, (first, length-first), tc, ht)


def pending(n):
    # Two pending interrupts. Both see the same stable ring. d=0 is a same-cursor control.
    for k in range(1, 6):
        for d in range(3):
            yield Case(n, (k * (n//2) + d,), d if k % 2 == 0 else 0, d if k % 2 else 0)


def scan(name, policies, cases, offline, sequence=False, effective=None):
    n = port_spec(name).RING
    data = bytes(range(2*n)) if sequence else pattern(3*n, n)
    stats = {p: Counter(total=0, failed=0, offset_disagrees=0) for p in policies}
    shortest = {}
    for case in cases:
        length = sum(case.bursts)
        tx = data[:length]
        require(len(tx) == length, "input too long for campaign")
        for p in policies:
            result, rows, _ = measure(name, case, p, offline, tx)
            if effective is not None and p == "paired":
                # Clamping to the next pause can make different requested delays identical.
                effective.add((tx, tuple(rows)))
            s = stats[p]
            s["total"] += 1
            s["offset_disagrees"] += any((at - pos) % n for at, _, pos in rows)
            if result["kind"] != "pass":
                s["failed"] += 1
                if p not in shortest or length < shortest[p]["sent"]:
                    shortest[p] = dict(sent=length, bursts=list(case.bursts), tc=case.delay,
                                       ht=case.ht_delay, **result)
    return {p: dict(s, first=shortest.get(p)) for p, s in stats.items()}


def campaign(offline=False):
    check_baseline()
    output = {}
    for name in PORTS:
        n = port_spec(name).RING
        print(f"[{name}] Preparing pinned C sources and building host libraries. "
              "The first compiler run may take several minutes.", flush=True)
        policies = ["paired"] if name == "majerle" else ["paired", "before", "after"]
        cases = list(primary(n))
        effective = set()
        main = scan(name, policies, cases, offline, effective=effective)
        print(f"[{name}] Primary grid complete. Running {n*(2*n-1)*9:,} two-burst cases.",
              flush=True)
        extra = scan(name, ["paired"], split_holdout(n), offline, sequence=True,
                     effective=effective)["paired"]
        order = scan(name, ["paired", "idle-first", "live-counter"], pending(n), offline)
        output[name] = dict(ring=n, version=port_spec(name).URL.split("/")[5], primary=main,
                            split=extra, pending=order, unique_paired=len(effective))
        print(f"[{name}] Completed {len(effective):,} distinct paired inputs. "
              f"IDLE-first differences: {order['idle-first']['failed']}/15.", flush=True)
    return output
