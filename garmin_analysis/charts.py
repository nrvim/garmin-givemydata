"""Minimal, dependency-free inline-SVG line charts for the HTML report.

Follows the project's data-viz conventions: 2px lines, hairline gridlines, ink
colors reserved for text (never the series color), a sparse direct end-label,
and no dual-axis charts — a second measure always gets its own chart. Hover
detail comes from native SVG <title> tooltips, so no JS is required. Every
chart is paired with a plain HTML table carrying the same values, so the data
never depends on color alone.
"""

from __future__ import annotations

# Categorical palette (light mode), validated fixed order — a report with
# several single-series charts always uses slot 1 rather than cycling hues.
SERIES_COLORS = {
    "blue": "#257de0",
    "orange": "#f47230",
    "aqua": "#00b894",
    "yellow": "#f2a600",
    "magenta": "#ee7fac",
    "green": "#008a17",
    "violet": "#6a4ce2",
    "red": "#ec4647",
}

INK_PRIMARY = "#191919"
INK_SECONDARY = "#666666"
GRIDLINE = "#e7e7e7"
BASELINE = "#c2c2c2"
SURFACE = "#ffffff"


def line_chart(
    labels: list[str],
    values: list[float | None],
    *,
    title: str,
    unit: str = "",
    color: str = "blue",
    width: int = 720,
    height: int = 220,
    value_fmt: str = "{:.0f}",
    lower_is_better: bool = False,
) -> str:
    """A single-series line chart as an inline SVG string, plus a collapsible
    HTML table with the same data."""
    pad_l, pad_r, pad_t, pad_b = 48, 56, 28, 28
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b

    points = [(lbl, v) for lbl, v in zip(labels, values) if v is not None]
    if not points:
        return f'<p class="chart-empty">{title}: sem dados suficientes.</p>'

    ys = [p[1] for p in points]
    y_min, y_max = min(ys), max(ys)
    if y_min == y_max:
        y_min, y_max = y_min - 1, y_max + 1
    pad_frac = (y_max - y_min) * 0.1
    y_min -= pad_frac
    y_max += pad_frac

    def x_px(i: int) -> float:
        if len(points) == 1:
            return pad_l + plot_w / 2
        return pad_l + (i / (len(points) - 1)) * plot_w

    def y_px(v: float) -> float:
        return pad_t + (1 - (v - y_min) / (y_max - y_min)) * plot_h

    path_d = " ".join(f"{'M' if i == 0 else 'L'} {x_px(i):.1f} {y_px(v):.1f}" for i, (_, v) in enumerate(points))
    svg_color = SERIES_COLORS.get(color, SERIES_COLORS["blue"])

    gridlines = []
    tick_count = 4
    for i in range(tick_count + 1):
        gy = pad_t + (i / tick_count) * plot_h
        gval = y_max - (i / tick_count) * (y_max - y_min)
        gridlines.append(
            f'<line x1="{pad_l}" y1="{gy:.1f}" x2="{width - pad_r}" y2="{gy:.1f}" '
            f'stroke="{GRIDLINE}" stroke-width="1"/>'
            f'<text x="{pad_l - 8}" y="{gy + 4:.1f}" text-anchor="end" '
            f'font-size="11" fill="{INK_SECONDARY}">{value_fmt.format(gval)}</text>'
        )

    hit_points = "".join(
        f'<circle cx="{x_px(i):.1f}" cy="{y_px(v):.1f}" r="7" fill="transparent">'
        f"<title>{lbl}: {value_fmt.format(v)}{unit}</title></circle>"
        for i, (lbl, v) in enumerate(points)
    )

    last_label, last_value = points[-1]
    end_label = f"{value_fmt.format(last_value)}{unit}"
    end_x = x_px(len(points) - 1) + 8

    tick_idx = sorted({0, len(points) // 2, len(points) - 1})
    x_ticks = "".join(
        f'<text x="{x_px(i):.1f}" y="{height - 6}" text-anchor="middle" '
        f'font-size="11" fill="{INK_SECONDARY}">{points[i][0]}</text>'
        for i in tick_idx
    )

    better_note = f' <tspan fill="{INK_SECONDARY}" font-size="10">(menor é melhor)</tspan>' if lower_is_better else ""

    svg = (
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" role="img" '
        f'aria-label="{title}" style="background:{SURFACE};overflow:visible;'
        f"font-family:system-ui,-apple-system,'Segoe UI',sans-serif;\">"
        f'<text x="{pad_l}" y="16" font-size="13" font-weight="600" fill="{INK_PRIMARY}">{title}{better_note}</text>'
        f"{''.join(gridlines)}"
        f'<line x1="{pad_l}" y1="{pad_t + plot_h:.1f}" x2="{width - pad_r}" y2="{pad_t + plot_h:.1f}" '
        f'stroke="{BASELINE}" stroke-width="1"/>'
        f'<path d="{path_d}" fill="none" stroke="{svg_color}" stroke-width="2" '
        f'stroke-linejoin="round" stroke-linecap="round"/>'
        f'<circle cx="{x_px(len(points) - 1):.1f}" cy="{y_px(last_value):.1f}" r="4" '
        f'fill="{svg_color}" stroke="{SURFACE}" stroke-width="2"/>'
        f'<text x="{end_x:.1f}" y="{y_px(last_value) + 4:.1f}" font-size="12" fill="{INK_PRIMARY}">{end_label}</text>'
        f"{x_ticks}"
        f"{hit_points}"
        f"</svg>"
    )

    table_rows = "".join(f"<tr><td>{lbl}</td><td>{value_fmt.format(v)}{unit}</td></tr>" for lbl, v in points)
    table = (
        f'<details class="chart-table"><summary>Ver dados em tabela — {title}</summary>'
        f"<table><thead><tr><th>Período</th><th>Valor</th></tr></thead><tbody>{table_rows}</tbody></table></details>"
    )

    return f'<div class="chart">{svg}{table}</div>'
