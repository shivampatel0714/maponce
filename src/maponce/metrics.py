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


def stats(log_path: str | Path = "maponce_metrics.jsonl") -> dict:
    p = Path(log_path)
    if not p.exists():
        return {"runs": 0}
    runs = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {
        "runs": len(runs),
        "steps": sum(r["steps"] for r in runs),
        "deterministic_steps": sum(r["deterministic_steps"] for r in runs),
        "heals": sum(len(r["heals"]) for r in runs),
        "ai_calls": sum(r["ai_calls"] for r in runs),
        "tokens_used": sum(r["tokens_used"] for r in runs),
        "est_tokens_avoided": sum(r["est_tokens_avoided"] for r in runs),
    }
