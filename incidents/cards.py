"""Translate checked source observations into the offline case viewer."""
from incidents import betaflight, c5, zephyrpipe, idle, rtthread, zephyr


def h7_case(data):
    rows = {(r["uart"], r["dma"], r["route"]): r
            for r in data["cases"] if r["capacity"] == 2048}
    cases = [
        ("new", "preempt", "1.11.7 · DMA 抢占"),
        ("new", "defer", "1.11.7 · 延后处理"),
        ("base", "preempt", "1.11.5 · 先关中断"),
    ]
    runs = []
    for revision, route, label in cases:
        row = rows[revision, revision, route]
        s = row["sample"]
        n, k = row["capacity"], row["arrived"]
        if s["nested"]:
            action = "进入 DMA 完成回调"
            reason = "此时 UART 已从等待空闲切回标准接收。完成回调清零共享计数，还调用了一次普通接收完成函数。"
        elif s["enabled"]:
            action = "推迟 DMA 中断"
            reason = "先让 UART 走完停止流程。DMA 中断得到处理时，完成标志已经清除。"
        else:
            action = "跳过 DMA 回调"
            reason = "停止前已屏蔽完成中断。即使此时出现完成标志，也不会进入嵌套回调。"
        steps = [
            ["发现线路空闲", f"已收 {k} B", "开始处理 IDLE。此处是普通 DMA 模式，每次接收最多 2,048 字节。"],
            ["保存剩余量", f"RxXferCount = {s['before']}", f"从 DMA 计数器取出剩余量。{n} − {k} = {s['before']}。"],
            ["停止 DMA", "TC 中断仍开" if s["enabled"] else "TC 中断已关",
             "测试桩在关闭数据流的瞬间模拟传输完成标志。能否进入完成中断取决于中断开关和调度。"],
            [action, f"RxXferCount = {s['after']}", reason],
            ["上报空闲事件", f"Size = {s['size']} B", f"回到 UART 路径，读取此刻的共享计数。{n} − {s['after']} = {s['size']}。"],
        ]
        count = row["wrong_size"]
        note = (f"扫描 1 至 {n - 1:,} 字节，在同一调度条件下有 {count:,} 个长度被误报。"
                f"本例还触发了 {s['complete']} 次普通接收完成回调。")
        runs.append(dict(label=label, value=s["size"], expected=k, note=note, steps=steps))
    return dict(id="h7", project="STM32H7 · #120", url=data["issue"],
                title="收到 500 字节，为什么回调却报 2,048？",
                summary="原帖给出了嵌套中断的调用栈。沿着它逐步回放，找出谁改写了 UART 保存的剩余字节数。",
                metric="IDLE 上报长度", unit="B", runs=runs,
                setup="将原帖的约 500 字节固定为 500，容量设为 2,048。运行两个版本的 HAL 代码，在停止 DMA 时注入完成标志，切换中断处理顺序。",
                conclusion="另做交叉编译，固定 UART，只替换 DMA 文件，结果随停止顺序改变。抢占时回调多报了 1,548 字节。应用最终读了多少还取决于接收代码。")


def f4_case(data):
    row = next(r for r in data["cases"] if r["bursts"] == [128, 128])
    runs = []
    for tag, label in (("before", "修复前"), ("after", "修复后")):
        trace = row[tag]["trace"]
        report = idle.inspect(trace, row["bursts"])
        steps = []
        for event in trace["events"]:
            irq = event["irq"]
            delta = len(event["out"]) // 2
            reason = {"HT": "前半环写满，接收程序取走第一批数据。",
                      "TC": "后半环写满，接收程序取走第二批数据。此时所有字节都已交付。",
                      "IDLE": "这一批已经交给应用。空闲通知保留了分段信息，无需再复制字节。"}[irq]
            steps.append([f"{irq} · 到达 {event['at']} B", f"新交付 {delta} B", reason])
        if report["missing"]:
            steps.append(["第二次线路空闲", "缺少 IDLE", "DMA 计数器已经重载。UART 空闲分支没有通知应用，依赖 IDLE 分段的程序会少一个边界。"])
        missing = data["sweep_1_to_512"][tag]["missing_idle"]
        note = "两段数据共 256 字节，全都正确。单段长度从 1 扫到 512 字节，" + (
            "只在 " + " 和 ".join(map(str, missing)) + " 字节时漏报。" if missing else "没有漏报。")
        runs.append(dict(label=label + " · " + data["revisions"][tag]["commit"][:7],
                         value=report["observed"], expected=report["expected"], steps=steps, note=note))
    return dict(id="f4", project="STM32F4 · #34", url=data["issue"],
                title="256 字节全部收到，为什么只通知了一次空闲？",
                summary="原帖分两次发送，每次 128 字节。第二次刚好填满一圈，触发了传输完成中断，却等不到第二个空闲回调。",
                metric="IDLE 通知次数", unit="次", runs=runs,
                setup="使用 256 字节循环缓冲区。两批之间和末尾各留一次空闲，同一进度先处理 DMA，再处理 UART。载荷由测试程序生成。",
                conclusion="修复后，末尾的 TC 和 IDLE 位置相同。前者交付 128 字节，后者补齐通知，应用没有重复接收数据。")


def majerle_case(data):
    row = next(r for r in data["cases"] if r["name"] == "wrap")
    runs = []
    for tag, label in (("before", "修复前"), ("after", "修复后")):
        steps, empty = [], 0
        for event, group in zip(row["events"], row[tag]["calls"]):
            lengths = [n for _, n in group]
            empty += lengths.count(0)
            reason = {"HT": "半环写满，消费函数处理前 32 字节。",
                       "TC": ("读完后半环，再从起点处理 0 字节。空调用发生在这里。" if 0 in lengths else
                              "读完后半环，写指针正好回到起点。跳过长度为零的第二段。"),
                       "IDLE": "位置没有继续移动，这次检查没有调用消费函数。"}[event["irq"]]
            detail = "、".join(f"{n} B" for n in lengths) or "未调用"
            steps.append([f"{event['irq']} · NDTR = {event['ndtr']}", detail, reason])
        events = [n for group in row[tag]["calls"] for _, n in group]
        runs.append(dict(label=label + " · " + data["revisions"][tag]["commit"][:7],
                         value=empty, expected=0, steps=steps,
                         note=f"共调用 {len(events)} 次，处理长度依次为 " +
                         "、".join(map(str, events)) + " 字节。最终 64 字节逐字节一致。"))
    return dict(id="majerle", project="MaJerle · #2", url=data["issue"],
                title="64 字节收对了，为什么还会多一次零长度调用？",
                summary="原帖发现数据处理函数偶尔会收到长度为零的调用。只检查最终的字节流，两版代码都会通过。",
                metric="零长度调用", unit="次", runs=runs,
                setup="测试程序构造 64 字节输入，在半满、整圈重载和空闲时依次读取 DMA 计数 32、64、64。原帖没有提供逐次计数。",
                conclusion="这条路径的空调用发生在指针回到起点时。延迟到下一字节再处理，第二段已有 1 字节，两版都会正常处理。")


def cards(reports):
    build = {"h7": h7_case, "f4": f4_case, "majerle": majerle_case,
             "rtthread": rtthread.card, "zephyr": zephyr.card, "betaflight": betaflight.card,
             "c5": c5.card, "zephyrpipe": zephyrpipe.card}
    return [build[key](data) for key, data in reports.items()]
