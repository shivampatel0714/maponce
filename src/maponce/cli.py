"""maponce CLI: map a page, run a flow, show token-economics stats."""
from __future__ import annotations

import argparse
import json

from playwright.sync_api import sync_playwright

from . import __version__
from .mapper import build_repo
from .metrics import Metrics, stats
from .repo import Repo
from .runner import run_flow


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="maponce",
                                 description="AI-built, self-healing page object repos for Playwright")
    ap.add_argument("--version", action="version", version=f"maponce {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    m = sub.add_parser("map", help="map a page into an object repository")
    m.add_argument("url")
    m.add_argument("-o", "--out", default="repo.yaml")
    m.add_argument("--ai", action="store_true", help="use Claude to curate the repo")

    r = sub.add_parser("run", help="run a flow YAML against a repo")
    r.add_argument("flow")
    r.add_argument("-r", "--repo", default="repo.yaml")
    r.add_argument("--base", default=None, help="override base url (e.g. point v1 repo at v2)")
    r.add_argument("--no-ai", action="store_true", help="disable the AI healing rung")
    r.add_argument("--headed", action="store_true")

    s = sub.add_parser("stats", help="summarize the metrics log")
    s.add_argument("-l", "--log", default="maponce_metrics.jsonl")

    args = ap.parse_args(argv)

    if args.cmd == "stats":
        print(json.dumps(stats(args.log), indent=2))
        return 0

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not getattr(args, "headed", False))
        page = browser.new_page()
        try:
            if args.cmd == "map":
                page.goto(args.url)
                metrics = Metrics()
                repo = build_repo(page, args.out, base_url=args.url,
                                  use_ai=args.ai, metrics=metrics)
                print(f"mapped {len(repo.objects)} objects -> {args.out}"
                      + (f"  (ai tokens: {metrics.tokens_used})" if args.ai else "  (heuristic, 0 tokens)"))
            elif args.cmd == "run":
                repo = Repo.load(args.repo)
                record = run_flow(page, repo, args.flow, base_url=args.base,
                                  allow_ai=not args.no_ai)
                print(json.dumps(record, indent=2))
        finally:
            browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
