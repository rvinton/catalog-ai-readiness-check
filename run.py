#!/usr/bin/env python3
"""Shop Checker: the whole pipeline in one command.

Usage:
  python run.py https://www.allbirds.com              fetch (if needed), check, AI review, report
  python run.py https://www.allbirds.com --refresh    fetch fresh data first
  python run.py https://www.allbirds.com --force-ai   ask Claude again instead of using saved answers
  python run.py https://www.allbirds.com --fake       offline test, no Claude calls
  python run.py https://www.allbirds.com --no-ai      rule checks only (no Claude Code needed)
"""
import argparse
import json
import sys
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

import analyze_ai
import analyze_rules
import build_report
import fetch_shop

HERE = Path(__file__).resolve().parent


def step(n, text):
    print(f"\n[{n}/4] {text}")


def main():
    ap = argparse.ArgumentParser(description="Catalog AI-readiness check for a Shopify store")
    ap.add_argument("store")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--force-ai", action="store_true")
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--no-ai", action="store_true", help="rule checks only, no Claude calls")
    args = ap.parse_args()

    base = fetch_shop.base_url(args.store)
    host = urlparse(base).netloc.replace(":", "_")
    data_path = HERE / "data" / f"{host}.json"
    start = time.time()

    step(1, "Fetching public product data")
    if args.refresh or not data_path.exists():
        (HERE / "data").mkdir(exist_ok=True)
        _, result = fetch_shop.fetch_store(base)
        data_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        if not result.get("products"):
            print("    No product data available for this store. Stopping.")
            return 1
    else:
        d = json.loads(data_path.read_text(encoding="utf-8"))
        print(f"    using saved data from {d['fetched_at'][:10]} ({len(d['products'])} products). Use --refresh for new data.")

    step(2, "Rule checks on five dimensions")
    r = analyze_rules.analyze(data_path)
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / f"{host}.rules.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    for dim in r["dimensions"]:
        print(f"    {dim['dimension']:<30} {dim['label']}")

    step(3, "AI review with Claude")
    use_ai = True
    if args.no_ai:
        use_ai = False
        print("    skipped (--no-ai). The report covers the rule checks only.")
    elif not args.fake and not analyze_ai.shutil.which("claude"):
        use_ai = False
        print("    skipped: Claude Code ('claude') is not installed. The report covers the rule checks only.")
    else:
        ai_args = argparse.Namespace(model=args.model, sample=50, force=args.force_ai, dry_run=False, fake=args.fake)
        analyze_ai.analyze_store(data_path, ai_args)

    step(4, "Building the report")
    out, final, overall = build_report.build(host, use_ai=use_ai, allow_fake=args.fake)
    print(f"\n    {overall['verdict']}")
    for d in final:
        print(f"    {d['dimension']:<30} {d['label']}")
    print(f"\n    report: {out}")
    print(f"    done in {time.time() - start:.0f} s")
    if not args.no_open:
        webbrowser.open(out.as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())
