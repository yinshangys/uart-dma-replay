"""Regenerate the README illustrations from validated board archives, offline."""
from argparse import ArgumentParser
from html import escape
import json
from pathlib import Path
from statistics import median
from subprocess import run
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bench.f103.external.audit import check_archive
from triage_sources import f407_traces
from triage import analyze

OUT = ROOT / "docs/media"
INK, DEEP, GRAY = "#112e3b", "#0a2431", "#476473"
TEAL, MINT, SKY = "#007966", "#71e6bd", "#95dbf2"
RUST, ORANGE = "#a3441d", "#ffbb78"
PAPER, RULE = "#f5f9f8", "#cbdedb"


def start(w, h, title, detail, bg=PAPER):
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" role="img" aria-labelledby="title desc">',
            f'<title id="title">{escape(title)}</title>',
            f'<desc id="desc">{escape(detail)}</desc>',
            '<style>text{font-family:Arial,"Microsoft YaHei","PingFang SC",'
            '"Noto Sans CJK SC",sans-serif}.mono{font-family:Consolas,"Liberation Mono",'
            'monospace}</style>', box(0, 0, w, h, bg)]


def finish(parts):
    return "\n".join([*parts, "</svg>", ""])


def label(x, y, value, size=18, color=INK, bold=False, anchor="start", mono=False, space=0):
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
            f'font-weight="{700 if bold else 400}" text-anchor="{anchor}" '
            f'letter-spacing="{space}" class="{"mono" if mono else "text"}">'
            f'{escape(str(value))}</text>')


def box(x, y, w, h, color, r=0):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{color}"/>'


def path(points, color, weight=2, *, dash=False):
    style = ' stroke-dasharray="5 6"' if dash else ""
    return (f'<path d="{points}" stroke="{color}" stroke-width="{weight}" fill="none"'
            f' stroke-linejoin="round" stroke-linecap="round"{style}/>')


def dot(x, y, r, color):
    return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{color}"/>'


def triangle(x, y, color, k=1):
    return f'<path d="M{x} {y}l{-9*k} -5v10z" fill="{color}"/>'


def need(ok, reason):
    if not ok:
        raise ValueError(f"Unexpected board fixture: {reason}")


def pair():
    """Distinguish receive IRQ order from the IRQ/task merge index."""
    raw = f407_traces()[:2]
    need(len(raw) == 2 and raw[0]["tx"] == raw[1]["tx"], "different senders")
    small, large = map(analyze, raw)
    groups = []
    for record, size in zip((small, large), (512, 1024)):
        need(record["sizing"]["fifo"] == size and record["sizing"]["baud"] == 1000000,
             "queue configuration")
        entries = [e for e in record["events"] if "accepted" in e]
        need([e["event"] for e in entries] == ["HT", "TC"]*8 + ["IDLE"], "IRQ order")
        need([e["accepted"]+e["rejected"] for e in entries] == [64]*16+[3], "IRQ sizes")
        need([e["at"] for e in entries] == list(range(64, 1025, 64))+[1027], "IRQ offsets")
        need(sum(e["accepted"] for e in entries) == record["comparison"]["rx_len"],
             "accepted versus delivered")
        groups.append(entries)
    need([i for i, e in enumerate(groups[0], 1) if e["rejected"]] == list(range(9, 14)),
         "lost IRQ window")
    need([(e["index"], e["rejected"]) for e in groups[0] if e["rejected"]]
         == [(idx, 64) for idx in (10, 11, 12, 13, 15)]
         and not any(e["rejected"] for e in groups[1]), "admission map")
    need(small["first_fault"]["index"] == 10 and small["first_fault"]["code"] == "FIFO_DROP",
         "first rejected event")
    need([f["index"] for f in small["findings"] if f["code"] == "DIFF"] == [18]
         and small["comparison"]["first_diff"] == 512, "first different delivered byte")
    need(small["events"][17]["event"] == "TASK" and groups[0][13]["index"] == 17,
         "comparison after 14th receive IRQ")
    need(small["comparison"]["tx_len"] == large["comparison"]["tx_len"] == 1027
         and small["comparison"]["rx_len"] == 707 and large["status"] == "match"
         and large["sizing"]["peak_queue"] == 896, "final delivery")
    need(bytes.fromhex(small["tx"])[512] == 0x2D and bytes.fromhex(small["rx"])[512] == 0x7A,
         "different first mismatch values")
    return groups


def mark():
    return [
        path("M46 133a46 46 0 1 0 0 -46", MINT, 7),
        '<path d="M38 97l22 -5 -14 -17z" fill="#71e6bd"/>',
        path("M36 121h21V99h17v22h15V99h15v22h13", "#eefbfa", 5),
    ]


def logo():
    return finish(start(128, 128, "UART DMA Replay", "Pulse train with replay arrow.", DEEP)
                  + ['<g transform="translate(-20 -46)">', *mark(), '</g>'])


def brand(groups):
    parts = start(1120, 244, "UART DMA Replay",
                  "STM32 circular DMA capture and replay. Seventeen IRQ admissions on the F407 "
                  "are compared in order. Five batches were rejected by the smaller queue.", DEEP)
    parts.extend([
        '<defs><pattern id="mesh" width="16" height="16" patternUnits="userSpaceOnUse">'
        '<circle cx="1" cy="1" r="1" fill="#214351"/></pattern></defs>',
        box(590, 0, 530, 244, 'url(#mesh)'),
        path("M463 29H607L645 67H693", "#22515e", 1),
        dot(693, 67, 3, "#2c7073"),
        path("M546 211H661L695 177H746", "#22515e", 1),
        dot(746, 177, 3, "#2c7073"),
        *mark(),
        label(159, 62, "STM32F103  /  STM32F407", 17, SKY, True, mono=True, space=1.5),
        label(156, 129, "UART DMA", 59, "#ffffff", True, space=-2.1),
        label(479, 129, "Replay", 59, MINT, True, space=-2.1),
        label(159, 177, "Trace a missing byte back to its interrupt.", 24, "#c9dfe5"),
        label(794, 63, "FIFO", 15, SKY, True, "end", True, 1.2),
        label(816, 63, "17 RX INTERRUPTS", 15, SKY, True, mono=True, space=1.1),
    ])
    for i, entries in enumerate(groups):
        y = 85 + i*47
        parts.append(label(794, y+20, f"{512 << i}", 18, "#e7f6f6", True, "end", True))
        for j, e in enumerate(entries):
            parts.append(box(816+15*j, y, 10, 30, ORANGE if e["rejected"] else MINT, 2))
    parts.extend([box(753, 191, 9, 9, MINT, 1),
                  label(770, 201, "ADMITTED", 15, MINT, True, mono=True, space=.5),
                  box(883, 191, 9, 9, ORANGE, 1),
                  label(900, 201, "REJECTED  /  320 B", 15, ORANGE, True, mono=True, space=.5)])
    return finish(parts)


def throughput():
    rows = [r for r in check_archive() if r["bytes"] == 1048576]
    settings = (115200, 250000, 500000, 1000000)
    batches = [[r for r in rows if r["baud"] == b] for b in settings]
    need(list(map(len, batches)) == [1, 1, 1, 3] and len(rows) == 6, "rate matrix")
    for row in rows:
        need(row["timed_bytes"] == 1048576-64 and row["frames"] == 32768,
             "64 B head exclusion")
    rates = [median(r["bytes_per_s"] for r in batch)/1000 for batch in batches]
    parts = start(1040, 378, "STM32F103 receive throughput · 串口接收速率",
                  "CH340 to USART1, 8N1, 1 MiB per run. Median kB/s in baud order: "
                  + ", ".join(f"{r:.3f}" for r in rates))
    parts.extend([
        label(35, 48, "Receive throughput", 30, INK, True),
        label(338, 47, "串口接收速率", 22, TEAL, True),
        label(1005, 45, "CH340  →  STM32F103   /   8N1", 17, GRAY, True, "end", True),
        path("M36 70h968", RULE, 1),
        label(37, 101, "Baud  /  Bd", 17, GRAY, True),
        label(897, 101, "kB/s", 17, GRAY, True, "end"),
        label(987, 101, "Runs", 17, GRAY, True, "end"),
    ])
    for n in (0, 25, 50, 75, 100):
        x = 193 + 6*n
        parts.extend([path(f"M{x} 113V302", RULE, 1),
                      label(x, 101, n, 16, GRAY, False, "middle", True)])
    for i, (baud, value, group) in enumerate(zip(settings, rates, batches)):
        y = 136+48*i
        parts.extend([label(37, y+6, f"{baud:,}", 19, INK, True, mono=True),
                      box(193, y-10, 600, 20, "#e0ebe9", 2),
                      box(193, y-10, f"{6*value:.3f}", 20, TEAL, 2),
                      path(f"M{193+6*(baud/10000):.2f} {y-14}v28", RUST, 3),
                      label(897, y+6, f"{value:.3f}", 19, INK, True, "end", True),
                      label(987, y+6, len(group), 19, INK, False, "end", True)])
    parts.extend([
        path("M36 316h968", RULE, 1),
        box(38, 340, 21, 13, TEAL, 1),
        label(69, 353, "Median  /  实测中位数", 17, INK),
        path("M293 337v18", RUST, 3),
        label(308, 353, "Baud ÷ 10  /  无间隙参考", 17, INK),
        label(1003, 353, "1 MiB × 6   ·   1 kB = 1000 B", 17, GRAY, False, "end", True)
    ])
    return finish(parts)


def architecture():
    parts = start(1040, 398, "STM32F103 IDLE experiment · 接收与复核",
                  "A DMA interrupt or USART IDLE wakes the producer. Accepted bytes enter "
                  "the FIFO, a single consumer decodes frames, and event records are saved "
                  "in SRAM. Python checks the capture and produces the offline timeline.")
    parts.extend([
        box(0, 0, 1040, 224, DEEP),
        label(34, 41, "01   STM32F103", 19, MINT, True, mono=True),
        label(210, 41, "接收路径", 18, "#d4e8e8", True),
        label(1005, 41, "USART1  /  CIRCULAR DMA  /  C11", 17, SKY, True, "end", True),
        path("M36 60h968", "#294c58", 1),
    ])
    for x, name, sub in [(104, "UART RX", "串口接收"), (305, "DMA ring", "128 B 环形区"),
                         (520, "ISR", "中断取数"), (732, "FIFO", "单生产者队列"),
                         (928, "Parser", "解帧与校验")]:
        parts.extend([label(x, 131, name, 23, "#f5faf9", True, "middle"),
                      label(x, 160, sub, 17, "#c2dadd", False, "middle")])
    for x in (177, 382, 597, 800):
        parts.extend([path(f"M{x} 124h39", MINT, 2.5), triangle(x+45, 124, MINT)])
    parts.extend([
        path("M57 94h14V76h19v18h15V76h37", MINT, 2.5),
        path("M293 93a14 14 0 1 1 23 1", MINT, 2),
        '<path d="M315 96l-1 -10 9 5z" fill="#71e6bd"/>',
        label(520, 93, "HT · TC · IDLE", 16, MINT, True, "middle", True),
        label(928, 93, "COBS + CRC", 16, MINT, True, "middle", True),
        *[box(685+12*i, 79, 9, 15, MINT if i < 6 else "#345b67", 2) for i in range(8)],
        dot(520, 177, 3.5, SKY), dot(928, 177, 3.5, SKY),
        path("M520 177v23h245M928 177v23H765v24", SKY, 2, dash=True),
        dot(765, 200, 4, SKY), path("M765 224v26", TEAL, 2, dash=True),
        '<path d="M759 249h12l-6 9z" fill="#007966"/>',
        label(34, 258, "02   HOST", 19, TEAL, True, mono=True),
        label(161, 258, "离线复核", 18, GRAY, True)
    ])
    for x, name, sub, extra in [
        (765, "SRAM capture", "事件轨迹与寄存器快照", "ST-Link  /  SWD"),
        (469, "Python checks", "核对日志与发送基准", "triage.py"),
        (169, "Event replay", "定位首次异常", "workbench.html")]:
        parts.extend([label(x, 294, name, 23, INK, True, "middle"),
                      label(x, 322, sub, 17, GRAY, False, "middle"),
                      label(x, 358, extra, 17, TEAL, True, "middle", True)])
    for x in (317, 612):
        parts.extend([path(f"M{x+23} 301h-41", TEAL, 2.5), triangle(x-24, 301, TEAL, -1)])
    return finish(parts)


def wiring():
    """Logical signal connections during the F103 external receive experiment."""
    parts = start(1040, 518, "STM32F103C8T6 bench wiring · 实板接线",
                  "Logical connections, independent of header locations. ST-Link V2 SWDIO to "
                  "PA13 and SWCLK to PA14. CH340 3.3 V logic TXD to PA10. All three share "
                  "ground. Leave CH340 RXD, its supply pins and PA9 open. Power off before "
                  "wiring and keep the board's original single power source.")
    parts.extend([
        box(0, 0, 1040, 76, DEEP),
        label(33, 49, "F103 bench wiring", 29, "#ffffff", True),
        label(319, 48, "实板接线", 22, MINT, True),
        label(1005, 47, "Signal names only   /   按信号名接线，图中不表示排针位置",
              16, "#d4e8e8", False, "end"),
        box(34, 101, 300, 143, "#e3eeef", 8),
        box(34, 269, 300, 143, "#ddf1ea", 8),
        box(706, 101, 300, 311, DEEP, 8),
        label(55, 143, "ST-Link V2", 23, INK, True),
        label(56, 180, "SWD → SRAM", 18, GRAY, True, mono=True),
        label(56, 214, "程序载入与回读", 16, GRAY),
        label(55, 311, "CH340", 23, INK, True),
        label(56, 348, "3.3 V TTL", 18, TEAL, True, mono=True),
        label(56, 382, "只接 TXD 和地线", 16, GRAY),
        label(985, 236, "STM32F103C8T6", 22, MINT, True, "end", True),
    ])
    # Ground is shown as one net. TXD crosses neither ground branch.
    for y, name in [(130, "SWDIO"), (172, "SWCLK"), (214, "GND"), (298, "GND"),
                    (340, "TXD"), (382, "RXD  VCC")]:
        parts.append(label(314, y+7, name, 19, INK, True, "end", True))
    for y, pin, function in [(130, "PA13", "SWDIO"), (172, "PA14", "SWCLK"),
                             (256, "GND", ""), (340, "PA10", "USART1 RX"),
                             (382, "PA9", "USART1 TX")]:
        parts.append(label(726, y+7, pin, 20, "#ffffff", True, mono=True))
        if function:
            parts.append(label(985, y+7, function, 17, SKY, True, "end", True))
    for y, color, caption, gap in [
        (130, "#276a89", "Data  /  数据", 66),
        (172, "#276a89", "Clock  /  时钟", 70),
        (340, TEAL, "3.3 V logic  /  3.3 V 逻辑", 111),
    ]:
        parts.extend([dot(334, y, 5, color), dot(706, y, 5, color),
                      path(f"M339 {y}H{520-gap} M{520+gap} {y}H696", color, 2.8),
                      triangle(700, y, color),
                      label(520, y+6, caption, 17, color, True, "middle")])
        if y == 130:
            parts.append(triangle(340, y, color, -1))
    parts.extend([
        path("M334 214H395V298H334 M395 256H464 M634 256H706", GRAY, 2.5),
        *[dot(x, y, 5, GRAY) for x, y in [(334, 214), (334, 298), (395, 256), (706, 256)]],
        label(549, 262, "Ground  /  共地", 17, GRAY, True, "middle"),
        label(352, 388, "×", 23, RUST, True, "middle"),
        label(688, 388, "×", 23, RUST, True, "middle"),
        label(520, 388, "Leave open  /  留空", 17, RUST, True, "middle"),
        path("M34 435H1006", RULE, 1),
        label(35, 466, "Power off before wiring. Keep the board’s existing supply. Leave all CH340 power pins open.",
              18, INK, True),
        label(35, 494, "断电后接线。开发板沿用原有单一供电，CH340 的所有电源引脚均留空。", 17, GRAY),
    ])
    return finish(parts)


def fifo(groups, n, phase="run"):
    """Show IRQ admissions in each run, synchronized by RX position only."""
    parts = start(980, 370, "Five rejected batches · 五次队列拒收",
                  "STM32F407, 1 MBd. Two separate runs aligned by RX interrupt. "
                  "The 512-slot queue rejects five 64 B pushes and delivers 707 B. "
                  "The 1024-slot queue delivers all 1027 B.")
    parts.extend([
        box(0, 0, 980, 80, DEEP),
        label(30, 51, "Where did 320 bytes go?", 29, "#ffffff", True),
        label(948, 49, "STM32F407  /  FreeRTOS  /  1 MBd", 17, MINT, True, "end", True),
        label(30, 119, "FIFO / IRQ", 16, GRAY, True, mono=True),
        label(947, 119, "Admitted · 入队", 16, GRAY, True, "end"),
    ])
    x0, dx = 157, 38
    for i in range(17):
        x = x0 + i*dx
        parts.append(label(x, 119, i+1, 16, INK if i < n else "#7b9097", True, "middle", True))
    for idx, entries in enumerate(groups):
        y = 150 + idx*53
        got = sum(e["accepted"] for e in entries[:n])
        shortfall = got < sum(e["accepted"]+e["rejected"] for e in entries[:n])
        parts.append(label(30, y+7, f"{512<<idx:,} 槽", 18, INK, True))
        parts.append(label(947, y+8, f"{got:,} B", 23, RUST if shortfall else TEAL, True,
                           "end", True))
        for i, entry in enumerate(entries):
            x = x0 + i*dx
            if i >= n:
                parts.append(box(x-15, y-17, 30, 34, "#e0eae8", 4))
            elif entry["rejected"]:
                parts.extend([box(x-15, y-17, 30, 34, RUST, 4),
                              path(f"M{x-5} {y-5}l10 10m0 -10l-10 10", "#fff8ed", 2.8)])
            else:
                parts.append(box(x-15, y-17, 30, 34, TEAL, 4))
                if i == 16:
                    parts.append(label(x, y+6, "3", 17, "#ffffff", True, "middle", True))
    parts.extend([
        path("M142 231v4h600v-4", "#8aaba8", 1.5),
        label(442, 257, "16 × 64 B   /   HT + TC", 16, GRAY, False, "middle", True),
        label(785, 257, "3 B  /  IDLE", 16, GRAY, False, "middle", True),
        path("M30 274h920", RULE, 1.5)
    ])
    if phase == "summary":
        en = "With 512 slots, event 10 rejects data. Event 18 reveals the gap."
        zh = "512 槽首次拒收在事件 10，应用在事件 18 才读到首差。1,024 槽交付的 1,027 B 全部一致。"
        tag = "RESULT"
    elif phase == "diff":
        en = "The 512-slot run delivers its first mismatch at byte offset 512."
        zh = "512 槽组的任务读到偏移 512 的字节。期望 0x2D，收到 0x7A。"
        tag = "#18"
    elif n >= 13:
        en = "Five batches rejected. The task still has no mismatched bytes."
        zh = "512 槽组已拒收 5 批，共 320 B。任务目前读出的前 512 B 仍与发送端一致。"
        tag = "320 B"
    elif n >= 9:
        en = "RX interrupt 9 is event 10. The 512-slot FIFO rejects 64 B."
        zh = "第 9 次接收中断对应事件 10。512 槽已满，1,024 槽仍能入队。"
        tag = "#10"
    else:
        en = "Same input, same task load. Each block is one receive interrupt."
        zh = "两轮发送相同的 1,027 B，任务负载相同。每格代表一次接收中断。"
        tag = "INPUT"
    parts.extend([
        label(30, 323, tag, 22, TEAL if n < 9 else RUST, True, mono=True),
        label(148, 312, en, 21, INK, True),
        label(148, 343, zh, 17, GRAY)
    ])
    return finish(parts)


def animated(groups):
    # Dwell longer on the two distinct observations. This is ordinal replay.
    cues = [(0, 160)] + [(i, 14) for i in range(1, 8)] + [(8, 50), (9, 225)]
    cues += [(i, 25) for i in range(10, 13)] + [(13, 160), (14, 28)]
    shots = [(fifo(groups, n), duration) for n, duration in cues]
    shots.append((fifo(groups, 14, "diff"), 215))
    shots.extend((fifo(groups, n, "diff"), 20) for n in (15, 16))
    shots.append((fifo(groups, 17, "summary"), 360))
    (ROOT/"build").mkdir(exist_ok=True)
    with TemporaryDirectory(dir=ROOT/"build", prefix="media-") as directory:
        tmp = Path(directory)
        for i, (svg, _) in enumerate(shots):
            (tmp/f"{i}.svg").write_bytes(svg.encode())
        (tmp/"timing.json").write_text(json.dumps([d for _, d in shots]), encoding="ascii")
        run(["node", str(Path(__file__).with_name("media-gif.cjs")), tmp], cwd=ROOT, check=True)
        data = (tmp/"fifo.gif").read_bytes()
        need(data[:6] == b"GIF89a" and data[-1:] == b";", "invalid GIF")
        (OUT/"fifo.gif").write_bytes(data)


def main():
    p = ArgumentParser(description=__doc__)
    ops = p.add_mutually_exclusive_group()
    ops.add_argument("--check", action="store_true", help="compare the generated SVG files")
    ops.add_argument("--gif", action="store_true", help="also render the animated comparison")
    args = p.parse_args()
    groups = pair()
    files = {"logo.svg": logo(), "banner.svg": brand(groups), "architecture.svg": architecture(),
             "wiring.svg": wiring(), "throughput.svg": throughput(), "fifo.svg": fifo(groups, 17, "summary")}
    if not args.check:
        OUT.mkdir(parents=True, exist_ok=True)
    for name, page in files.items():
        if args.check:
            if page.encode() != (OUT/name).read_bytes():
                raise SystemExit(f"{name} differs. Run python tools/media.py")
        else:
            (OUT/name).write_bytes(page.encode())
        print("OK", name)
    if args.gif:
        animated(groups)
        print("OK fifo.gif")


if __name__ == "__main__":
    main()
