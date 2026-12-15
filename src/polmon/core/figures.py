"""Self-contained, printable SVG figures shared by reports and the desktop."""

from html import escape


def bars(rows: list[tuple[str, int]], title: str) -> str:
    if not rows:
        return ""
    height = 52 + 27 * len(rows)
    maximum = max(1, max(value for _, value in rows))
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="{height}" '
        f'viewBox="0 0 1000 {height}"><rect width="100%" height="100%" fill="white"/>',
        '<g font-family="sans-serif" font-size="15" fill="#162536">',
        f'<text x="12" y="24">{escape(title)}</text>',
    ]
    for i, (name, value) in enumerate(rows):
        y = 44 + i * 27
        width = 342 * value / maximum
        lines += [
            f'<text x="12" y="{y + 10}">{escape(name)}</text>',
            f'<rect x="540" y="{y - 4}" width="{width:.2f}" height="16" fill="#126bb0"/>',
            f'<text x="990" y="{y + 10}" text-anchor="end">{value}</text>',
        ]
    return "".join(lines) + "</g></svg>"


def topology_svg(topology: dict, title: str) -> str:
    """Incidence diagram: one explicit node-to-segment attachment per row."""
    links = [
        (node, interface) for node in topology.get("nodes", [])
        for interface in node.get("interfaces", [])
    ]
    if not links:
        return ""
    height = 54 + 29 * len(links)
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="980" height="{height}" '
        f'viewBox="0 0 980 {height}"><rect width="100%" height="100%" fill="white"/>',
        '<g font-family="sans-serif" font-size="15" fill="#162536">',
        f'<text x="12" y="22">{escape(title)}</text>',
    ]
    for i, (node, interface) in enumerate(links):
        y = 46 + i * 29
        label = f"{node['class'].upper()} · {node['id']}"
        lines += [
            f'<text x="12" y="{y}">{escape(label)}</text>',
            f'<path d="M365 {y-5} h260" stroke="#126bb0" stroke-width="2"/>',
            f'<rect x="425" y="{y-19}" width="145" height="23" fill="white"/>',
            f'<text x="497" y="{y}" text-anchor="middle">{escape(interface["ipv4"])}</text>',
            f'<text x="640" y="{y}">{escape(interface["network"])}</text>',
        ]
    return "".join(lines) + "</g></svg>"


def interval_svg(result: dict, metric: str, *, unit: str | None = None,
                 caption: str = "Mean across runs · bars: 95% bootstrap CI when available") -> str:
    """Horizontal mean and bootstrap CI plot; the axis always includes zero."""
    groups = result["groups"]
    samples = [g["metrics"][metric]["statistics"] for g in groups]
    bounds = [0]
    for sample in samples:
        if sample:
            bounds.extend(sample["bootstrap_mean_ci95"] or [])
            bounds.append(sample["mean"])
    low, high = min(bounds), max(bounds)
    span = high - low or 1

    def x(value: float) -> float:
        return 185 + 420 * ((value - low) / span)

    kind = result["manifest"]["benchmark"]
    status = "complete" if result["complete"] else "INCOMPLETE"
    title = f"{kind} · {escape(metric)} · {status}"
    if unit:
        title = f"{escape(kind)}, {escape(unit)}"
        if not result["complete"]:
            title += " · неполная серия"
    height = 145 + 40 * len(groups)
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 840 {height}" '
        'width="840" font-family="sans-serif" font-size="14" fill="#162536">',
        f"<title>{title}</title>",
        '<rect width="100%" height="100%" fill="white"/>',
        f'<text x="20" y="26" font-size="18">{title}</text>',
        f'<text x="20" y="51">{escape(caption)}</text>',
    ]
    for i in range(5):
        tick = low + span * i / 4
        pos = x(tick)
        lines += [
            f'<path d="M{pos} 68 V{height - 65}" stroke="#cbd5df"/>',
            f'<text x="{pos}" y="{height - 44}" text-anchor="middle">{tick:.4g}</text>',
        ]
    for i, (group, sample) in enumerate(zip(groups, samples, strict=True)):
        y = 90 + i * 40
        size = group.get("size", {})
        label = {
            "endpoint_count": "L0", "namespace_count": "L1", "l0_count": "L0", "l1_count": "L1",
            "guest_count": "L2",
        }
        name = escape(group.get("label") or " + ".join(f"{n} {label[k]}" for k, n in size.items()))
        lines.append(f'<text x="20" y="{y + 5}">{name}</text>')
        value = "нет данных" if unit else "unavailable"
        if sample:
            value = f"{sample['mean']:.6g} (n={sample['n']})"
            if interval := sample["bootstrap_mean_ci95"]:
                a, b = map(x, interval)
                lines.append(f'<path d="M{a} {y} H{b}" stroke="#162536" stroke-width="3"/>')
            lines.append(f'<circle cx="{x(sample["mean"])}" cy="{y}" r="5" fill="#006d77"/>')
        lines.append(f'<text x="630" y="{y + 5}">{value}</text>')
    lines.append(f'<text x="20" y="{height - 12}">SHA-256: {result["sha256"]}</text></svg>')
    return "\n".join(lines) + "\n"
