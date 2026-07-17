"""maponce CLI: map a page, run a flow, show token-economics stats."""
from __future__ import annotations

import argparse
import json

from playwright.sync_api import sync_playwright

from . import __version__
from .credentials import CredentialError, default_provider, mask, store_credential
from .mapper import build_repo
from .metrics import Metrics, stats, stats_html
from .repo import Repo
from .runner import run_flow


def _creds(args) -> int:
    if args.creds_cmd == "set":
        try:
            print(store_credential(args.name, args.backend, repo=args.repo))
        except CredentialError as e:
            print(f"error: {e}")
            return 1
        return 0
    if args.creds_cmd == "get":
        backends = [b.strip() for b in args.backends.split(",")] if getattr(args, "backends", None) else None
        provider = default_provider(backends)
        source = provider.source_of(args.name)
        if source:
            print(f"'{args.name}' resolves from backend '{source}' "
                  f"({mask(provider.get(args.name))})")
            return 0
        print(f"'{args.name}' not found (backends tried: {provider.describe()})")
        return 1
    if args.creds_cmd == "backends":
        provider = default_provider()
        print(f"active resolution chain: {provider.describe()}")
        print("  env      - os.environ (also GitHub Actions secrets at runtime)")
        print("  windows  - Windows Credential Manager via keyring (service 'maponce')")
        print("store a secret: maponce creds set NAME [--backend windows|github]")
        return 0
    return 1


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

    rec = sub.add_parser("record",
                         help="use Claude to author a flow by driving the browser once")
    rec.add_argument("goal", help="what the automation should accomplish")
    rec.add_argument("url")
    rec.add_argument("-r", "--repo", default="repo.yaml")
    rec.add_argument("-f", "--flow", default="flow.yaml")
    rec.add_argument("--model", default=None, help="override MAPONCE_MODEL")
    rec.add_argument("--headless", action="store_true", help="hide the browser window")
    rec.add_argument("--no-verify", action="store_true",
                     help="skip the post-record deterministic replay check")
    rec.add_argument("--backends", default=None,
                     help="credential backends for secret fields, e.g. env,windows")

    cr = sub.add_parser("creds", help="store/inspect credentials (secrets stay out of flows)")
    crsub = cr.add_subparsers(dest="creds_cmd", required=True)
    crset = crsub.add_parser("set", help="store a secret in a backend")
    crset.add_argument("name")
    crset.add_argument("--backend", choices=["windows", "github"], default="windows")
    crset.add_argument("--repo", default=None, help="owner/name for --backend github")
    crget = crsub.add_parser("get", help="check whether a credential resolves (value is never printed)")
    crget.add_argument("name")
    crget.add_argument("--backends", default=None)
    crsub.add_parser("backends", help="show the active resolution chain")

    s = sub.add_parser("stats", help="summarize the metrics log")
    s.add_argument("-l", "--log", default="maponce_metrics.jsonl")
    s.add_argument("--html", nargs="?", const="maponce_stats.html", default=None,
                   help="write a self-contained HTML dashboard (optional path)")

    args = ap.parse_args(argv)

    if args.cmd == "stats":
        if args.html:
            print("wrote", stats_html(args.log, args.html))
        else:
            print(json.dumps(stats(args.log), indent=2))
        return 0

    if args.cmd == "creds":
        return _creds(args)

    if args.cmd == "record":
        from .record import record_flow
        backends = [b.strip() for b in args.backends.split(",")] if args.backends else None
        summary = record_flow(args.goal, args.url, args.repo, args.flow,
                              model=args.model, headed=not args.headless,
                              backends=backends, verify=not args.no_verify)
        print(json.dumps(summary, indent=2))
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
