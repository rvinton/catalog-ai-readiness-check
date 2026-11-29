#!/usr/bin/env python3
"""Shop Checker, step 3: AI review via Claude Code (`claude -p`) on your subscription.

No API key. Each store needs about 5 small calls:
  attributes  - which product types / option names mean the same thing (dimension 1)
  categories  - are collection names in customer language (dimension 3)
  semantics   - rate titles and descriptions, 2 batches of 25 products (dimension 5)
  rewrite     - improve the 3 weakest products (before/after)

Answers are cached in results/<store>.ai.json. A task that already has an answer is
never sent again unless you pass --force.

Usage:
  python analyze_ai.py data/www.allbirds.com.json
  python analyze_ai.py data/www.allbirds.com.json --dry-run   (write prompts only, no calls)
  python analyze_ai.py data/www.allbirds.com.json --fake      (offline test answers)
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import analyze_rules as rules

HERE = Path(__file__).resolve().parent
RESULTS_DIR = HERE / "results"
LOG_DIR = RESULTS_DIR / "ai_log"

SYSTEM_PROMPT = (
    "You are a careful product data analyst. Reply with one JSON object only. "
    "No prose before or after it, no code fences. Use only facts that appear in the input."
)
INSTRUCTION = "Do the task described in the input. Reply with the JSON object only."
SEMANTIC_BATCH = 25
DESCRIPTION_WORDS = 150


# ---------------- calling Claude Code ----------------
def find_claude():
    path = shutil.which("claude")
    if not path:
        raise SystemExit("Could not find the 'claude' command. Is Claude Code installed and on PATH?")
    return path


def call_claude(prompt, model):
    cmd = [
        find_claude(), "-p", INSTRUCTION,
        "--model", model,
        "--safe-mode",
        "--tools", "",
        "--system-prompt", SYSTEM_PROMPT,
        "--no-session-persistence",
        "--output-format", "json",
    ]
    try:
        proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=300)
    except OSError:
        proc = subprocess.run(subprocess.list2cmdline(cmd), input=prompt, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=300, shell=True)
    if proc.returncode != 0:
        raise RuntimeError(f"claude exited with {proc.returncode}: {proc.stderr.strip()[:400]}")
    outer = json.loads(proc.stdout)
    if outer.get("is_error"):
        raise RuntimeError(f"claude reported an error: {str(outer)[:400]}")
    usage = outer.get("usage", {})
    return outer.get("result", ""), {
        "input_tokens": usage.get("input_tokens", 0) + usage.get("cache_creation_input_tokens", 0)
        + usage.get("cache_read_input_tokens", 0),
        "output_tokens": usage.get("output_tokens", 0),
        "model": next(iter(outer.get("modelUsage", {}) or {"?": 0})),
    }


def parse_json_reply(text):
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError(f"No JSON object in reply: {text[:200]}")
    return json.loads(text[start:end + 1])


# ---------------- prompts ----------------
def prompt_attributes(products, rule_dim):
    types = Counter((p.get("product_type") or "").strip() for p in products)
    options = Counter(o["name"] for p in products for o in p.get("options", []) if o["name"] != "Title")
    data = {
        "product_types_with_counts": {k: v for k, v in types.most_common() if k},
        "option_names_with_counts": dict(options),
        "candidate_pairs_found_by_rules": [c["pair"] for c in rule_dim.get("ai_candidates", [])],
    }
    return f"""TASK: Attribute standardization review of an online store's catalog.

A catalog is well standardized when one concept has exactly one value. Bad example: a style
field holding "Nordic", "Minimalist Nordic" and "Nordic Style" as separate values.

Look at the product types and option names below. Find groups of values that a shopper or a
shopping assistant would treat as the SAME concept and that should be merged into one value.
Rules:
- Only use values that appear in the DATA. Never mention a value that is not listed there.
- Do NOT group values that differ only in upper/lower case; those are already handled.
- Do NOT group a general type with a more specific subtype (for example "Brush" and "Face Brush",
  or "Shoe" and "Running Shoe"). That is a parent and a child, not a duplicate.
- Do NOT group sales formats such as bundle, set, sample, kit or duo; they are reviewed elsewhere.
- DO group true synonyms and spelling variants (for example "Jumper" and "Sweater", or
  "Eyeliner" and "Eye Liner"). If nothing qualifies, return an empty list.

DATA:
{json.dumps(data, ensure_ascii=False, indent=1)}

Reply with this JSON:
{{"groups": [{{"field": "product_type" or "option_name", "values": ["...", "..."],
  "suggested_value": "...", "reason": "one short sentence"}}],
 "comment": "one or two sentences on attribute consistency overall"}}"""


def prompt_categories(products, rule_dim):
    types = Counter((p.get("product_type") or "").strip() for p in products)
    data = {
        "collection_names": rule_dim.get("ai_candidates", []),
        "product_types_with_counts": {k: v for k, v in types.most_common() if k},
    }
    return f"""TASK: Category design review of an online store.

Good categories follow how customers search (by product kind, need, use, room, style).
Warning signs: names built on internal codes, warehouse or channel labels, price tiers,
campaign names, or product types that describe a sales format (bundle, set, sample) instead
of what the product is.

Normal merchandising collections are FINE and must not be flagged: best sellers, new
arrivals, award winners, gifts, gift guides, brand lines, product lines, "All Products".
Only flag names that look like internal codes or operational groupings, names a shopper
could not understand, obvious typos, or leftover campaign or promotion names.

Below are collection names (most campaign and promotion collections were already removed by
rules) and the product types used in the catalog.

DATA:
{json.dumps(data, ensure_ascii=False, indent=1)}

Reply with this JSON:
{{"internal_or_unclear": [{{"name": "...", "reason": "one short sentence"}}],
 "customer_language_examples": ["up to 5 collection names that are good examples"],
 "comment": "two sentences: how well the categories match how shoppers search"}}"""


def customer_tags(tags):
    return [t for t in tags if not rules.SYSTEM_TAG_RE.search(t)][:15]


def sample_products(products, n):
    step = max(1, len(products) // n)
    return products[::step][:n]


def prompt_semantics(batch):
    items = []
    for p in batch:
        desc = rules.text_of(p.get("body_html"))
        words = desc.split()
        items.append({
            "id": p["id"],
            "title": p["title"],
            "product_type": p.get("product_type") or "",
            "tags": customer_tags(p.get("tags", [])),
            "description": " ".join(words[:DESCRIPTION_WORDS]) + (" ..." if len(words) > DESCRIPTION_WORDS else "") or "(empty)",
        })
    return f"""TASK: Rate how well each product's text supports AI shopping assistants and AI search.

An AI assistant needs the language customers use: what the product is, material or
ingredients, key attributes (color, size, fit, finish), use cases, who it is for, and common
synonyms. Titles that are only model numbers, and empty or thin descriptions, score low.

Score each product from 1 to 5:
5 = an assistant could answer most shopper questions from this text alone
3 = basic identification only; important attributes or use cases missing
1 = almost no usable information

DATA (title, type, customer-facing tags, description from the product data):
{json.dumps(items, ensure_ascii=False, indent=1)}

Reply with this JSON:
{{"products": [{{"id": 123, "score": 1-5, "missing": ["material", "use case", ...],
  "note": "one short sentence"}}]}}"""


def prompt_rewrite(chosen):
    items = [{
        "id": p["id"],
        "title": p["title"],
        "product_type": p.get("product_type") or "",
        "tags": customer_tags(p.get("tags", [])),
        "options": [{"name": o["name"], "value_count": len(o.get("values", [])), "values": o.get("values", [])[:60]}
                    for o in p.get("options", []) if o["name"] != "Title"],
        "description": rules.text_of(p.get("body_html")) or "(empty)",
    } for p in chosen]
    return f"""TASK: Improve three product records so AI shopping assistants can understand them.

For each product write:
- a clear title (product name plus the key distinguishing attribute)
- a description of 60 to 90 words in plain customer language
- structured attributes as key/value pairs (only keys that the data supports)
- a list of what you changed

STRICT RULE: use only facts present in the data below. Do not invent materials, ingredients,
measurements or claims. The new description is customer-facing: write it only from known
facts, never mention missing information in it. Put missing facts only in "attributes" as
"[to confirm]" and in "needs_from_brand". The title is the product name plus at most one
distinguishing attribute, not a list of claims.

DATA:
{json.dumps(items, ensure_ascii=False, indent=1)}

Reply with this JSON:
{{"products": [{{"id": 123, "new_title": "...", "new_description": "...",
  "attributes": {{"key": "value"}},
  "changes": ["..."], "needs_from_brand": ["..."]}}]}}"""


# ---------------- offline test answers ----------------
def fake_answer(task, prompt):
    if task == "attributes":
        return {"groups": [{"field": "product_type", "values": ["Eyeliner", "Eyeliner Pencil"],
                            "suggested_value": "Eyeliner", "reason": "test answer"}],
                "comment": "Test answer."}
    if task == "categories":
        return {"internal_or_unclear": [{"name": "Test collection", "reason": "test answer"}],
                "customer_language_examples": ["Lips"], "comment": "Test answer."}
    if task.startswith("semantics"):
        ids = [int(x) for x in re.findall(r'"id": (\d+)', prompt)]
        return {"products": [{"id": i, "score": 2 + (i % 3), "missing": ["use case"], "note": "test"} for i in ids]}
    if task == "rewrite":
        ids = [int(x) for x in re.findall(r'"id": (\d+)', prompt)]
        return {"products": [{"id": i, "new_title": "Test title", "new_description": "Test description.",
                              "attributes": {"color": "[to confirm]"},
                              "changes": ["test"], "needs_from_brand": ["material"]} for i in ids]}
    return {}


# ---------------- run ----------------
def run_task(state, task, prompt, args, host):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = LOG_DIR / f"{host}_{task}.txt"
    if task in state["tasks"] and not args.force:
        print(f"    {task:<12} cached")
        return state["tasks"][task]["answer"]
    if args.dry_run:
        log.write_text(prompt, encoding="utf-8")
        print(f"    {task:<12} prompt written ({len(prompt)} chars): {log.name}")
        return None
    if args.fake:
        answer, usage = fake_answer(task, prompt), {"input_tokens": 0, "output_tokens": 0, "model": "fake"}
    else:
        print(f"    {task:<12} asking Claude ...", end="", flush=True)
        reply, usage = call_claude(prompt, args.model)
        log.write_text(prompt + "\n\n===== REPLY =====\n" + reply, encoding="utf-8")
        answer = parse_json_reply(reply)
        print(f" done ({usage['input_tokens']} in / {usage['output_tokens']} out tokens)")
    state["tasks"][task] = {"answer": answer, "usage": usage,
                            "at": datetime.now(timezone.utc).isoformat()}
    return answer


def analyze_store(data_path, args):
    d = json.loads(Path(data_path).read_text(encoding="utf-8"))
    products = d.get("products", [])
    if not products:
        raise SystemExit(f"{data_path}: no products")
    host = Path(data_path).stem
    rules_path = RESULTS_DIR / f"{host}.rules.json"
    if not rules_path.exists():
        raise SystemExit(f"Run analyze_rules.py first ({rules_path.name} missing)")
    rule_dims = {x["dimension"]: x for x in json.loads(rules_path.read_text(encoding="utf-8"))["dimensions"]}
    out_path = RESULTS_DIR / f"{host}.ai.json"
    state = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {"store": d["store"], "tasks": {}}
    if args.fake:
        state = {"store": d["store"], "tasks": {}, "fake": True}
    elif state.get("fake"):
        state = {"store": d["store"], "tasks": {}}  # never reuse offline test answers in a real run

    print(f"\n== {d['store']}")
    run_task(state, "attributes", prompt_attributes(products, rule_dims["Attribute Standardization"]), args, host)
    run_task(state, "categories", prompt_categories(products, rule_dims["Category Tree Design"]), args, host)

    sample = sample_products(products, args.sample)
    for i in range(0, len(sample), SEMANTIC_BATCH):
        run_task(state, f"semantics_{i // SEMANTIC_BATCH + 1}", prompt_semantics(sample[i:i + SEMANTIC_BATCH]), args, host)

    scores = {}
    for name, t in state["tasks"].items():
        if name.startswith("semantics_"):
            for item in t["answer"].get("products", []):
                scores[int(item["id"])] = item
    if scores:
        by_id = {p["id"]: p for p in products}
        has_text = [i for i in scores if i in by_id and len(rules.text_of(by_id[i].get("body_html")).split()) >= 20]
        pool = has_text if len(has_text) >= 3 else [i for i in scores if i in by_id]
        weakest, seen = [], set()
        for i in sorted(pool, key=lambda i: (scores[i]["score"], i)):
            base = rules.base_title(by_id[i]["title"])
            if base not in seen:  # three different products, not one product in three colors
                seen.add(base)
                weakest.append(i)
            if len(weakest) == 3:
                break
        run_task(state, "rewrite", prompt_rewrite([by_id[i] for i in weakest]), args, host)

    if not args.dry_run:
        out_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"    saved: results/{out_path.name}")


def main():
    ap = argparse.ArgumentParser(description="AI review via claude -p")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--sample", type=int, default=50, help="products to rate for dimension 5")
    ap.add_argument("--force", action="store_true", help="ask again even if an answer is cached")
    ap.add_argument("--dry-run", action="store_true", help="write prompts to results/ai_log, no calls")
    ap.add_argument("--fake", action="store_true", help="offline test answers, no calls")
    args = ap.parse_args()
    RESULTS_DIR.mkdir(exist_ok=True)
    for f in args.files:
        analyze_store(f, args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
