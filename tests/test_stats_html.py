"""The observability dashboard: `stats --html` renders a self-contained,
theme-aware HTML file from the metrics log."""
import json
from pathlib import Path

from maponce.metrics import stats_html


def _run(**kw):
    base = {"ts": "2026-07-17T00:00:00+00:00", "flow": "f", "target": "u", "ok": True,
            "steps": 8, "deterministic_steps": 8, "heals": [], "ai_calls": 0,
            "tokens_used": 0, "cache_read_tokens": 0, "est_tokens_avoided": 0,
            "baseline_tokens_per_ai_step": 12000}
    base.update(kw)
    return json.dumps(base)


def test_dashboard_renders(tmp_path):
    log = tmp_path / "m.jsonl"
    log.write_text(
        _run(est_tokens_avoided=96000) + "\n"
        + _run(ok=False, deterministic_steps=3, est_tokens_avoided=36000) + "\n",
        encoding="utf-8")
    out = stats_html(str(log), str(tmp_path / "s.html"))

    html = Path(out).read_text(encoding="utf-8")
    assert "<!doctype html>" in html.lower()
    assert "132,000" in html            # 96k + 36k tokens avoided, comma-formatted
    assert "prefers-color-scheme" in html  # theme-aware
    assert "fail" in html               # the failed run is shown
    assert "://" not in html            # self-contained: no external URLs


def test_dashboard_handles_empty_log(tmp_path):
    out = stats_html(str(tmp_path / "missing.jsonl"), str(tmp_path / "s.html"))
    html = Path(out).read_text(encoding="utf-8")
    assert "no runs logged yet" in html
