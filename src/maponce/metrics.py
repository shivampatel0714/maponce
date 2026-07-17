"""Run metrics: JSONL event log + token-economics summary.

'Tokens avoided' is an ESTIMATE: steps resolved without AI multiplied by a
baseline cost of one AI-driven browser step (accessibility tree + reasoning).
The baseline is configurable (MAPONCE_BASELINE_TOKENS, default 12000) and the
README documents the assumption - the point is order-of-magnitude honesty,
not false precision.
"""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

BASELINE_TOKENS_PER_AI_STEP = int(os.environ.get("MAPONCE_BASELINE_TOKENS", "12000"))


class Metrics:
    def __init__(self, log_path: str | Path = "maponce_metrics.jsonl"):
        self.log_path = Path(log_path)
        self.reset()

    def reset(self) -> None:
        self.steps = 0
        self.deterministic_steps = 0
        self.heals: list[dict] = []
        self.ai_calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cache_read = 0
        self.cache_write = 0

    def add_step(self, rung: str) -> None:
        self.steps += 1
        if rung != "ai":
            self.deterministic_steps += 1

    def add_heal(self, key: str, rung: str, selector: str | None) -> None:
        self.heals.append({"object": key, "rung": rung, "selector": selector})

    def add_ai_call(self, input_tokens: int, output_tokens: int,
                    cache_read: int = 0, cache_write: int = 0) -> None:
        self.ai_calls += 1
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.cache_read += cache_read
        self.cache_write += cache_write

    @property
    def tokens_used(self) -> int:
        return self.input_tokens + self.output_tokens

    @property
    def est_tokens_avoided(self) -> int:
        return self.deterministic_steps * BASELINE_TOKENS_PER_AI_STEP

    def flush(self, flow: str, target: str, ok: bool) -> dict:
        record = {
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "flow": flow,
            "target": target,
            "ok": ok,
            "steps": self.steps,
            "deterministic_steps": self.deterministic_steps,
            "heals": self.heals,
            "ai_calls": self.ai_calls,
            "tokens_used": self.tokens_used,
            "cache_read_tokens": self.cache_read,
            "est_tokens_avoided": self.est_tokens_avoided,
            "baseline_tokens_per_ai_step": BASELINE_TOKENS_PER_AI_STEP,
        }
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
        return record


def _load_runs(log_path: str | Path) -> list[dict]:
    p = Path(log_path)
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def stats(log_path: str | Path = "maponce_metrics.jsonl") -> dict:
    runs = _load_runs(log_path)
    if not runs:
        return {"runs": 0}
    return {
        "runs": len(runs),
        "steps": sum(r["steps"] for r in runs),
        "deterministic_steps": sum(r["deterministic_steps"] for r in runs),
        "heals": sum(len(r["heals"]) for r in runs),
        "ai_calls": sum(r["ai_calls"] for r in runs),
        "tokens_used": sum(r["tokens_used"] for r in runs),
        "est_tokens_avoided": sum(r["est_tokens_avoided"] for r in runs),
    }


_STATS_CSS = """
<style>
  :root { color-scheme: light dark;
    --bg:#ffffff; --fg:#111418; --muted:#6b7280; --card:#f6f7f9; --border:#e5e7eb;
    --used:#d97706; --avoided:#059669; --accent:#2563eb; }
  @media (prefers-color-scheme: dark) { :root {
    --bg:#0d1117; --fg:#e6edf3; --muted:#9198a1; --card:#161b22; --border:#30363d;
    --used:#f59e0b; --avoided:#3fb950; --accent:#58a6ff; } }
  * { box-sizing: border-box; }
  body { margin:0; padding:2rem; background:var(--bg); color:var(--fg);
    font:15px/1.5 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif; }
  h1 { font-size:1.4rem; margin:0 0 .25rem; }
  .sub { color:var(--muted); margin:0 0 1.5rem; }
  .tiles { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
    gap:.75rem; margin-bottom:1.5rem; }
  .tile { background:var(--card); border:1px solid var(--border); border-radius:10px;
    padding:1rem; }
  .tile .n { font-size:1.6rem; font-weight:650; }
  .tile .l { color:var(--muted); font-size:.8rem; text-transform:uppercase;
    letter-spacing:.03em; }
  .bars { background:var(--card); border:1px solid var(--border); border-radius:10px;
    padding:1.25rem; margin-bottom:1.5rem; }
  .bar { display:flex; align-items:center; gap:.75rem; margin:.4rem 0; }
  .bar .lab { width:150px; color:var(--muted); font-size:.85rem; }
  .bar .track { flex:1; background:var(--border); border-radius:6px; overflow:hidden; }
  .bar .fill { height:20px; border-radius:6px; }
  .bar .val { width:120px; text-align:right; font-variant-numeric:tabular-nums; }
  table { width:100%; border-collapse:collapse; font-size:.85rem; }
  th,td { text-align:right; padding:.4rem .6rem; border-bottom:1px solid var(--border);
    font-variant-numeric:tabular-nums; }
  th:first-child,td:first-child { text-align:left; }
  .ok { color:var(--avoided); } .bad { color:var(--used); }
  .foot { color:var(--muted); font-size:.8rem; margin-top:1.5rem; }
</style>
"""


def stats_html(log_path: str | Path = "maponce_metrics.jsonl",
               out_path: str | Path = "maponce_stats.html") -> str:
    """Render the metrics log as a self-contained, theme-aware HTML dashboard.
    Returns the output path."""
    runs = _load_runs(log_path)
    agg = stats(log_path)
    used = agg.get("tokens_used", 0)
    avoided = agg.get("est_tokens_avoided", 0)
    leverage = (avoided / used) if used else float(avoided > 0) * avoided
    scale = max(used, avoided, 1)

    def tile(n, label):
        return f'<div class="tile"><div class="n">{n:,}</div><div class="l">{label}</div></div>'

    lev_txt = (f"{leverage:,.0f}×" if used else ("∞" if avoided else "0"))
    tiles = "".join([
        tile(agg.get("runs", 0), "runs"),
        tile(agg.get("deterministic_steps", 0), "deterministic steps"),
        tile(agg.get("heals", 0), "heals"),
        tile(agg.get("ai_calls", 0), "ai calls"),
        f'<div class="tile"><div class="n">{lev_txt}</div><div class="l">token leverage</div></div>',
    ])

    def bar(label, value, color):
        pct = value / scale * 100
        return (f'<div class="bar"><div class="lab">{label}</div>'
                f'<div class="track"><div class="fill" style="width:{pct:.1f}%;'
                f'background:{color}"></div></div>'
                f'<div class="val">{value:,}</div></div>')

    bars = ('<div class="bars">'
            + bar("tokens used", used, "var(--used)")
            + bar("tokens avoided (est.)", avoided, "var(--avoided)")
            + '</div>')

    rows = ""
    for r in reversed(runs[-15:]):
        cls = "ok" if r.get("ok") else "bad"
        rows += (f"<tr><td>{r.get('flow','')}</td>"
                 f"<td class='{cls}'>{'ok' if r.get('ok') else 'fail'}</td>"
                 f"<td>{r.get('steps',0)}</td><td>{r.get('deterministic_steps',0)}</td>"
                 f"<td>{len(r.get('heals',[]))}</td><td>{r.get('ai_calls',0)}</td>"
                 f"<td>{r.get('tokens_used',0):,}</td>"
                 f"<td>{r.get('est_tokens_avoided',0):,}</td></tr>")
    table = (
        "<table><thead><tr><th>flow</th><th>result</th><th>steps</th>"
        "<th>determ.</th><th>heals</th><th>ai calls</th><th>tokens used</th>"
        "<th>tokens avoided</th></tr></thead><tbody>"
        + (rows or "<tr><td colspan='8'>no runs logged yet</td></tr>")
        + "</tbody></table>")

    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>maponce - token economics</title>" + _STATS_CSS + "</head><body>"
        "<h1>maponce &middot; token economics</h1>"
        "<p class='sub'>AI pays tokens once at build time; deterministic replay is free. "
        "“Tokens avoided” is deterministic steps × a documented per-step baseline.</p>"
        + f'<div class="tiles">{tiles}</div>' + bars + table
        + "<p class='foot'>Generated by <code>maponce stats --html</code>.</p>"
        "</body></html>")
    Path(out_path).write_text(html, encoding="utf-8")
    return str(out_path)
