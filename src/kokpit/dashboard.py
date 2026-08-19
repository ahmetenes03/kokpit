"""Self-contained HTML dashboard, rendered from the export document. No network, ever.

``render(document)`` turns one ``reports.export_document`` result into a single HTML
file: styles inline, charts as inline SVG built *here* (server-side, so geometry is
testable in pytest), data baked into the markup — no fetch, no CDN, no ``<script src>``.
The only JavaScript is a small inline tooltip layer reading ``data-tip`` attributes.

Design follows the dataviz method (single-hue marks — magnitude is every chart's job
here; thin bars with a rounded data-end; hairline solid grid; a hover layer that
enhances but never gates: every chart ships a table-view twin in a ``<details>``).
Palette values are the validated reference instance, declared once as CSS custom
properties with a dark redefinition under ``prefers-color-scheme``. Cost honesty
markers travel unchanged from the reports (``~`` estimated in the mix, ``+?`` partly
unpriceable) — the dashboard repeats them, it never re-derives money.

Every string that came from data (project names, model names, day labels) is
HTML-escaped on the way in: a session file is data, and data must not script the page.
"""
from __future__ import annotations

import math
from html import escape
from typing import Any

from .reports import _cost_display  # the one place cost markers are defined

# Chart geometry (viewBox units; SVG scales to the card).
_CHART_W, _CHART_H = 660, 220
_MARGIN_L, _MARGIN_R, _MARGIN_T, _MARGIN_B = 56, 12, 12, 28
_PLOT_W = _CHART_W - _MARGIN_L - _MARGIN_R
_PLOT_H = _CHART_H - _MARGIN_T - _MARGIN_B
_BAR_MAX_W = 24          # marks stay thin; the band's leftover is air
_HBAR_ROW_H = 30         # horizontal bar band: 18px mark + air
_HBAR_LABEL_W = 190
_MAX_HBARS = 10          # past this the table twin carries the tail


def render(document: dict[str, Any]) -> str:
    """Export document → full HTML page (doctype to ``</html>``)."""
    reports = document.get("reports", {})
    all_daily = reports.get("daily", [])
    daily = [r for r in all_daily if r.get("day") != "unknown-date"]
    unknown_days = len(all_daily) - len(daily)
    models = reports.get("models", [])
    projects = reports.get("projects", [])
    runs = (reports.get("runs") or [{}])[0]
    days = document.get("days", "?")

    body = [
        _header(document, days),
        _kpi_row(daily, runs, days),
        _section("Günlük maliyet", f"son {days} gün, UTC günleri",
                 _daily_cost_chart(daily), _daily_table(all_daily), unknown_days),
        _section("Cache payı", "istem tarafı token'ların cache'ten okunan oranı",
                 _cache_share_chart(daily), None, 0),
        _section("Model başına maliyet", f"son {days} gün",
                 _cost_bars(models, "model", _model_tip), _models_table(models), 0),
        _section("Proje başına maliyet", f"son {days} gün",
                 _cost_bars(projects, "project", _project_tip), _projects_table(projects), 0),
        _footer(document),
    ]
    return _PAGE_TOP + "\n".join(part for part in body if part) + _PAGE_BOTTOM


# --- page chrome --------------------------------------------------------------

def _header(document: dict[str, Any], days: Any) -> str:
    stamp = escape(str(document.get("generated_at", ""))[:16].replace("T", " "))
    version = escape(str(document.get("kokpit_version", "unknown")))
    return (
        '<header><h1>Kokpit</h1>'
        f'<p class="sub">son {escape(str(days))} gün &middot; '
        f'üretildi {stamp} UTC &middot; kokpit {version}</p></header>'
    )


def _footer(document: dict[str, Any]) -> str:
    return (
        '<footer><p>~ = tahmini maliyet içerir (pricing.py, yaklaşık) &middot; '
        '+? = fiyatlanamayan model, gerçek tutar daha yüksek &middot; '
        'veri: <code>kokpit export</code> belgesinin aynısı</p></footer>'
    )


def _section(title: str, sub: str, chart: str, table: str | None, unknown_days: int) -> str:
    note = (f'<p class="note">{unknown_days} satır tarihsiz (unknown-date): '
            "grafikte yok, tabloda var</p>" if unknown_days else "")
    twin = f'<details><summary>tablo</summary>{table}</details>' if table else ""
    return (f'<section class="card"><h2>{escape(title)}</h2>'
            f'<p class="sub">{escape(sub)}</p>{chart}{note}{twin}</section>')


def _empty(message: str = "veri yok — önce `kokpit ingest` çalıştır") -> str:
    return f'<p class="empty">{escape(message)}</p>'


# --- KPI row ------------------------------------------------------------------

def _kpi_row(daily: list[dict], runs: dict[str, Any], days: Any) -> str:
    tiles = []
    recorded = sum(r.get("recorded_cost", 0) or 0 for r in daily)
    estimated = sum(r.get("estimated_cost", 0) or 0 for r in daily)
    unknown = any(r.get("unknown_pricing") for r in daily)
    tiles.append(_tile("Maliyet", _cost_display(round(recorded + estimated, 6),
                                                estimated, unknown),
                       f"kayıtlı ${recorded:,.4f} + tahmini ${estimated:,.4f}"))
    events = sum(r.get("events", 0) or 0 for r in daily)
    tiles.append(_tile("Olay", _compact(events), f"{len(daily)} günde"))
    prompt_in = sum(r.get("input_tokens", 0) or 0 for r in daily)
    cache_read = sum(r.get("cache_read", 0) or 0 for r in daily)
    share = cache_read / (prompt_in + cache_read) if (prompt_in + cache_read) else None
    tiles.append(_tile("Cache payı", f"%{share * 100:.1f}" if share is not None else "—",
                       f"{_compact(cache_read)} cache / {_compact(prompt_in)} taze token"))
    run_count = runs.get("runs")
    rate = runs.get("success_rate")
    tiles.append(_tile("Koşu", _compact(run_count) if run_count is not None else "—",
                       ("başarı %{:.0f} · müdahale %{:.0f}".format(
                           (rate or 0) * 100, (runs.get("intervention_rate") or 0) * 100)
                        if run_count else "runlog boş")))
    return '<div class="kpis">' + "".join(tiles) + "</div>"


def _tile(label: str, value: str, sub: str) -> str:
    return (f'<div class="tile"><p class="label">{escape(label)}</p>'
            f'<p class="value">{escape(value)}</p>'
            f'<p class="sub">{escape(sub)}</p></div>')


def _compact(n: Any) -> str:
    """1,284 / 12.9K / 4.2M — the stat-tile contract's auto-compact figures."""
    if not isinstance(n, (int, float)):
        return "0"
    n = int(n)
    if abs(n) < 10_000:
        return f"{n:,}"
    for cut, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(n) >= cut:
            return f"{n / cut:.1f}{suffix}"
    return f"{n:,}"  # pragma: no cover - unreachable, the 1e3 cut catches the rest


# --- daily cost: columns ------------------------------------------------------

def _daily_cost_chart(daily: list[dict]) -> str:
    if not daily:
        return _empty()
    values = [max(r.get("total_cost", 0) or 0, 0.0) for r in daily]
    top, ticks = _nice_scale(max(values))
    band = _PLOT_W / len(daily)
    bar_w = min(_BAR_MAX_W, band - 2)
    parts = [_y_axis(ticks, top, _money_tick)]
    stride = max(1, math.ceil(len(daily) / max(1, _PLOT_W // 44)))
    for i, row in enumerate(daily):
        x = _MARGIN_L + i * band
        h = (values[i] / top) * _PLOT_H if top else 0
        bx = x + (band - bar_w) / 2
        tip = (f"{row.get('day', '?')}\n{row.get('events', 0)} olay\n"
               f"maliyet {row.get('total_cost_display', '$0')}\n"
               f"cache payı {_share_text(row.get('cache_share'))}")
        parts.append(
            f'<g data-tip="{escape(str(tip))}" tabindex="0">'
            f'<rect class="hit" x="{x:.1f}" y="{_MARGIN_T}" width="{band:.1f}" '
            f'height="{_PLOT_H}"/>'
            + _column(bx, _MARGIN_T + _PLOT_H - h, bar_w, h) + "</g>")
        if i % stride == 0:
            parts.append(_x_label(x + band / 2, str(row.get("day", ""))[5:]))
    return _svg(parts, len(daily))


def _column(x: float, y: float, w: float, h: float) -> str:
    """One column: 4px rounded data-end, square at the baseline."""
    if h <= 0:
        return ""
    r = min(4, w / 2, h)
    base = _MARGIN_T + _PLOT_H
    return (f'<path class="bar" d="M{x:.1f},{base:.1f} L{x:.1f},{y + r:.1f} '
            f'Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f} L{x + w - r:.1f},{y:.1f} '
            f'Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f} L{x + w:.1f},{base:.1f} Z"/>')


# --- cache share: line --------------------------------------------------------

def _cache_share_chart(daily: list[dict]) -> str:
    points = [(i, r.get("cache_share")) for i, r in enumerate(daily)]
    known = [(i, s) for i, s in points if isinstance(s, (int, float))]
    if not known:
        return _empty()
    band = _PLOT_W / len(daily)
    parts = [_y_axis([0.0, 0.5, 1.0], 1.0, lambda v: f"%{v * 100:.0f}")]
    segments: list[list[tuple[float, float]]] = [[]]
    for i, share in points:
        if not isinstance(share, (int, float)):
            if segments[-1]:
                segments.append([])  # a day without prompt tokens breaks the line
            continue
        segments[-1].append((_MARGIN_L + (i + 0.5) * band,
                             _MARGIN_T + (1 - share) * _PLOT_H))
    for seg in segments:
        if len(seg) > 1:
            joined = " ".join(f"{x:.1f},{y:.1f}" for x, y in seg)
            parts.append(f'<polyline class="line" points="{joined}"/>')
        elif len(seg) == 1:  # a lone day still deserves a visible mark
            parts.append(f'<circle class="dot" cx="{seg[0][0]:.1f}" cy="{seg[0][1]:.1f}" r="4"/>')
    end_x, end_y = (_MARGIN_L + (known[-1][0] + 0.5) * band,
                    _MARGIN_T + (1 - known[-1][1]) * _PLOT_H)
    parts.append(f'<circle class="dot" cx="{end_x:.1f}" cy="{end_y:.1f}" r="4"/>')
    stride = max(1, math.ceil(len(daily) / max(1, _PLOT_W // 44)))
    for i, row in enumerate(daily):
        x = _MARGIN_L + i * band
        tip = f"{row.get('day', '?')}\ncache payı {_share_text(row.get('cache_share'))}"
        parts.append(f'<g data-tip="{escape(tip)}" tabindex="0">'
                     f'<rect class="hit" x="{x:.1f}" y="{_MARGIN_T}" '
                     f'width="{band:.1f}" height="{_PLOT_H}"/></g>')
        if i % stride == 0:
            parts.append(_x_label(x + band / 2, str(row.get("day", ""))[5:]))
    return _svg(parts, len(daily))


def _share_text(share: Any) -> str:
    return f"%{share * 100:.1f}" if isinstance(share, (int, float)) else "—"


# --- models & projects: horizontal bars ---------------------------------------

def _cost_bars(rows: list[dict], label_key: str, tip_fn) -> str:
    if not rows:
        return _empty()
    shown = rows[:_MAX_HBARS]
    height = _MARGIN_T + len(shown) * _HBAR_ROW_H + 8
    top, _ticks = _nice_scale(max(max((r.get("total_cost", 0) or 0), 0) for r in shown))
    plot_w = _CHART_W - _HBAR_LABEL_W - 96  # label column + value label air
    parts = []
    for i, row in enumerate(shown):
        y = _MARGIN_T + i * _HBAR_ROW_H
        value = max(row.get("total_cost", 0) or 0, 0.0)
        w = (value / top) * plot_w if top else 0
        label = _truncate(str(row.get(label_key, "?")), 26)
        display = str(row.get("total_cost_display", ""))
        parts.append(
            f'<g data-tip="{escape(tip_fn(row))}" tabindex="0">'
            f'<rect class="hit" x="0" y="{y}" width="{_CHART_W}" height="{_HBAR_ROW_H}"/>'
            f'<text class="cat" x="{_HBAR_LABEL_W - 8}" y="{y + 19}">{escape(label)}</text>'
            + _hbar(_HBAR_LABEL_W, y + 6, w)
            + f'<text class="val" x="{_HBAR_LABEL_W + w + 6:.1f}" y="{y + 19}">'
            f'{escape(display)}</text></g>')
    note = (f'<p class="note">ilk {_MAX_HBARS} satır çizildi, {len(rows) - _MAX_HBARS} '
            "satır yalnız tabloda</p>" if len(rows) > _MAX_HBARS else "")
    return (f'<svg viewBox="0 0 {_CHART_W} {height}" role="img">' + "".join(parts)
            + "</svg>" + note)


def _hbar(x: float, y: float, w: float) -> str:
    """Horizontal bar, 18px thick: rounded data-end (right), square at the baseline."""
    if w <= 0:
        return ""
    h, r = 18, min(4, w / 2)
    return (f'<path class="bar" d="M{x:.1f},{y:.1f} L{x + w - r:.1f},{y:.1f} '
            f'Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f} L{x + w:.1f},{y + h - r:.1f} '
            f'Q{x + w:.1f},{y + h:.1f} {x + w - r:.1f},{y + h:.1f} L{x:.1f},{y + h:.1f} Z"/>')


def _model_tip(row: dict) -> str:
    return (f"{row.get('model', '?')}\n{row.get('events', 0)} olay\n"
            f"in {_compact(row.get('input_tokens'))} / out {_compact(row.get('output_tokens'))}\n"
            f"maliyet {row.get('total_cost_display', '')}")


def _project_tip(row: dict) -> str:
    return (f"{row.get('project', '?')}\n{row.get('sessions', 0)} oturum, "
            f"{row.get('events', 0)} olay\nmaliyet {row.get('total_cost_display', '')}")


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


# --- tables (the WCAG-clean twin) ---------------------------------------------

def _daily_table(daily: list[dict]) -> str:
    head = ("day", "events", "in", "out", "cache_r", "cache_w", "cache_share", "cost")
    keys = ("day", "events", "input_tokens", "output_tokens", "cache_read",
            "cache_write", "cache_share", "total_cost_display")
    return _table(head, keys, daily)


def _models_table(models: list[dict]) -> str:
    head = ("model", "events", "in", "out", "cache_r", "cache_w", "cost")
    keys = ("model", "events", "input_tokens", "output_tokens", "cache_read",
            "cache_write", "total_cost_display")
    return _table(head, keys, models)


def _projects_table(projects: list[dict]) -> str:
    head = ("project", "sessions", "events", "in", "out", "cost")
    keys = ("project", "sessions", "events", "input_tokens", "output_tokens",
            "total_cost_display")
    return _table(head, keys, projects)


def _table(head: tuple[str, ...], keys: tuple[str, ...], rows: list[dict]) -> str:
    header = "".join(f"<th>{escape(h)}</th>" for h in head)
    lines = []
    for row in rows:
        cells = "".join(f"<td>{escape(_cell(row.get(k)))}</td>" for k in keys)
        lines.append(f"<tr>{cells}</tr>")
    return (f'<table><thead><tr>{header}</tr></thead>'
            f'<tbody>{"".join(lines)}</tbody></table>')


def _cell(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


# --- SVG scaffolding ----------------------------------------------------------

def _svg(parts: list[str], _n: int) -> str:
    return (f'<svg viewBox="0 0 {_CHART_W} {_CHART_H}" role="img">'
            + "".join(parts)
            + f'<line class="axis" x1="{_MARGIN_L}" y1="{_MARGIN_T + _PLOT_H}" '
              f'x2="{_CHART_W - _MARGIN_R}" y2="{_MARGIN_T + _PLOT_H}"/></svg>')


def _y_axis(ticks: list[float], top: float, fmt) -> str:
    parts = []
    for tick in ticks:
        y = _MARGIN_T + _PLOT_H - (tick / top) * _PLOT_H if top else _MARGIN_T + _PLOT_H
        if tick:  # the baseline is drawn as the axis, not a gridline
            parts.append(f'<line class="grid" x1="{_MARGIN_L}" y1="{y:.1f}" '
                         f'x2="{_CHART_W - _MARGIN_R}" y2="{y:.1f}"/>')
        parts.append(f'<text class="tick" x="{_MARGIN_L - 6}" y="{y + 3:.1f}">'
                     f'{escape(fmt(tick))}</text>')
    return "".join(parts)


def _x_label(x: float, text: str) -> str:
    return (f'<text class="tick mid" x="{x:.1f}" y="{_MARGIN_T + _PLOT_H + 16}">'
            f'{escape(text)}</text>')


def _money_tick(value: float) -> str:
    return f"${value:g}"


def _nice_scale(max_value: float, count: int = 4) -> tuple[float, list[float]]:
    """A clean top-of-scale and its tick values; (1.0, [0..1]) when there is no data."""
    if max_value <= 0:
        return 1.0, [0.0]
    raw = max_value / count
    magnitude = 10 ** math.floor(math.log10(raw))
    step = next(m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude * count >= max_value)
    return step * count, [step * i for i in range(count + 1)]


# --- static chrome ------------------------------------------------------------

_STYLE = """
:root {
  color-scheme: light;
  --page: #f9f9f7; --surface: #fcfcfb;
  --ink: #0b0b0b; --ink-2: #52514e; --muted: #898781;
  --grid: #e1e0d9; --baseline: #c3c2b7; --border: rgba(11,11,11,0.10);
  --series: #2a78d6;
}
@media (prefers-color-scheme: dark) {
  :root {
    color-scheme: dark;
    --page: #0d0d0d; --surface: #1a1a19;
    --ink: #ffffff; --ink-2: #c3c2b7; --muted: #898781;
    --grid: #2c2c2a; --baseline: #383835; --border: rgba(255,255,255,0.10);
    --series: #3987e5;
  }
}
* { box-sizing: border-box; margin: 0; }
body {
  background: var(--page); color: var(--ink);
  font: 14px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif;
  padding: 24px; max-width: 980px; margin: 0 auto;
}
header h1 { font-size: 22px; font-weight: 650; }
.sub { color: var(--ink-2); font-size: 12px; margin-top: 2px; }
.note, footer p { color: var(--muted); font-size: 12px; margin-top: 8px; }
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
        gap: 12px; margin: 20px 0; }
.tile, .card { background: var(--surface); border: 1px solid var(--border);
               border-radius: 10px; padding: 16px; }
.tile .label { font-size: 12px; color: var(--ink-2); }
.tile .value { font-size: 28px; font-weight: 600; margin: 2px 0; }
.tile .sub { font-size: 11px; color: var(--muted); }
.card { margin-bottom: 16px; }
.card h2 { font-size: 15px; font-weight: 600; }
svg { width: 100%; height: auto; display: block; margin-top: 10px; }
.bar { fill: var(--series); }
.line { fill: none; stroke: var(--series); stroke-width: 2;
        stroke-linejoin: round; stroke-linecap: round; }
.dot { fill: var(--series); stroke: var(--surface); stroke-width: 2; }
.grid { stroke: var(--grid); stroke-width: 1; }
.axis { stroke: var(--baseline); stroke-width: 1; }
.tick { fill: var(--muted); font-size: 10px; text-anchor: end; }
.tick.mid { text-anchor: middle; }
.cat { fill: var(--ink-2); font-size: 12px; text-anchor: end; }
.val { fill: var(--ink-2); font-size: 11px; }
.hit { fill: transparent; }
g[data-tip] { outline: none; cursor: default; }
g[data-tip]:hover .bar, g[data-tip]:focus .bar { opacity: 0.85; }
g[data-tip]:focus .hit { stroke: var(--series); stroke-width: 1; }
details { margin-top: 10px; }
summary { color: var(--ink-2); font-size: 12px; cursor: pointer; }
table { border-collapse: collapse; width: 100%; margin-top: 8px; font-size: 12px; }
th, td { text-align: right; padding: 4px 8px; border-bottom: 1px solid var(--grid);
         font-variant-numeric: tabular-nums; }
th:first-child, td:first-child { text-align: left; }
th { color: var(--muted); font-weight: 500; }
.empty { color: var(--muted); padding: 24px 0; }
.tip { position: absolute; background: var(--surface); color: var(--ink);
       border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px;
       font-size: 12px; white-space: pre-line; pointer-events: none;
       box-shadow: 0 4px 14px rgba(0,0,0,0.12); max-width: 260px; z-index: 10; }
.tip::first-line { font-weight: 600; }
footer { margin-top: 8px; }
code { font-size: 12px; }
"""

_SCRIPT = """
(function () {
  var tip = document.createElement("div");
  tip.className = "tip"; tip.setAttribute("role", "status"); tip.hidden = true;
  document.body.appendChild(tip);
  function show(target, x, y) {
    var text = target.getAttribute("data-tip");
    if (!text) { tip.hidden = true; return; }
    tip.textContent = text; tip.hidden = false;
    var pad = 12, w = tip.offsetWidth, h = tip.offsetHeight;
    var left = Math.min(x + pad, window.innerWidth - w - pad);
    var top = y - h - pad; if (top < pad) { top = y + pad; }
    tip.style.left = Math.max(pad, left) + "px";
    tip.style.top = (top + window.scrollY) + "px";
  }
  document.addEventListener("pointermove", function (e) {
    var t = e.target.closest("[data-tip]");
    if (t) { show(t, e.clientX, e.clientY); } else { tip.hidden = true; }
  });
  document.addEventListener("focusin", function (e) {
    var t = e.target.closest("[data-tip]");
    if (t) { var r = t.getBoundingClientRect(); show(t, r.left + r.width / 2, r.top); }
    else { tip.hidden = true; }
  });
  document.addEventListener("pointerdown", function () { tip.hidden = true; });
})();
"""

_PAGE_TOP = ("<!doctype html>\n<html lang=\"tr\">\n<head>\n<meta charset=\"utf-8\">\n"
             "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
             "<title>Kokpit — pano</title>\n"
             f"<style>{_STYLE}</style>\n</head>\n<body>\n")
_PAGE_BOTTOM = f"\n<script>{_SCRIPT}</script>\n</body>\n</html>\n"
