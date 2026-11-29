#!/usr/bin/env python3
"""Shop Checker, step 2: rule-based checks on fetched store data.

Python standard library only.
Usage:  python analyze_rules.py data/www.allbirds.com.json data/www.kyliecosmetics.com.json
Output: results/<store>.rules.json

Labels here are provisional. Dimensions 1, 3 and 5 get a second opinion from
the AI step (analyze_ai.py), which reviews the candidates found here.
Thresholds are this tool's own proposal: TMO's article defines the five
dimensions but not when a dimension counts as a critical gap.
"""
import argparse
import html as htmllib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

RESULTS_DIR = Path(__file__).resolve().parent / "results"

READY, NEEDS, CRITICAL, PENDING = "Ready", "Needs Improvement", "Critical Gap", "Pending AI review"

MIN_DESCRIPTION_WORDS = 50
FORMAT_TYPES = {"bundle", "set", "sample", "look", "multi", "pr kit", "value", "duo", "gift set", "kit"}
PROMO_RE = re.compile(
    r"(% off|\bsale\b|\bgwp\b|\bpwp\b|bfcm|black friday|cyber monday|discount|\bcode\b|\$\d|"
    r"\bpromo|\bbogo\b|\bday \d|\bv\d\b|excluded|secret|early access|outlet|\b20\d\d\b|\b\d{4} -)",
    re.IGNORECASE,
)
INTERNAL_RE = re.compile(
    r"(^\d+$|_|\bloop\b|\bsearch\b|\btest\b|\bhidden\b|\btier\b|\bmsrp\b|\bwave\b|\bexclud|\bdo not\b|\bdns\b)",
    re.IGNORECASE,
)
SYSTEM_TAG_RE = re.compile(
    r"(\||::|=>|^_|^#|\d{6,}|nosto|algolia|klaviyo|yotpo|\bloop\b|shoprunner|exclude|ineligible|"
    r"\bwave\b|\btruck\b|\boos\b|\bdns\b|\btier-?\d|bfcm|promo)",
    re.IGNORECASE,
)
KV_TAG_RE = re.compile(r"^\s*([\w\- ]+?)\s*(?:::|=>|:)\s*([\w\- ]+?)\s*(?:=>\s*(.+))?$")


def text_of(html):
    return htmllib.unescape(re.sub(r"<[^>]+>", " ", html or "")).strip()


def words(s):
    return len(s.split())


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (s or "").lower())).strip()


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def label_by_rate(bad_rate, ready_below=0.05, critical_above=0.15):
    if bad_rate < ready_below:
        return READY
    if bad_rate > critical_above:
        return CRITICAL
    return NEEDS


def pct(x):
    return f"{100 * x:.0f}%"


def fold(s):
    return re.sub(r"[\s\-_]+", " ", (s or "").lower()).strip()


def spelling_clusters(counter):
    """Group values that differ only by case, spacing, hyphens or underscores."""
    groups = defaultdict(list)
    for value, n in counter.items():
        if value:
            groups[fold(value)].append((value, n))
    return [sorted(g, key=lambda x: -x[1]) for g in groups.values() if len(g) > 1]


def near_matches(values):
    """Distinct values that might mean the same thing. Candidates for the AI step."""
    vals = sorted({norm(v) for v in values if v})
    pairs = []
    for i, a in enumerate(vals):
        for b in vals[i + 1:]:
            wa, wb = set(a.split()), set(b.split())
            contained = (wa < wb or wb < wa) and min(len(wa), len(wb)) >= 1
            similar = SequenceMatcher(None, a, b).ratio() >= 0.88
            if contained or similar:
                pairs.append((a, b))
    return pairs


# ---------- Dimension 1: attribute standardization ----------
def check_attributes(products):
    types = Counter(p.get("product_type", "") for p in products)
    opt_names = Counter(o["name"] for p in products for o in p.get("options", []) if o["name"] != "Title")
    opt_values = defaultdict(Counter)
    for p in products:
        for o in p.get("options", []):
            if o["name"] != "Title":
                for v in o.get("values", []):
                    opt_values[norm(o["name"])][v] += 1

    findings, affected = [], set()

    grouped = defaultdict(list)

    def flag(field, clusters, getter):
        for cluster in clusters:
            minority = {v for v, _ in cluster[1:]}
            for p in products:
                if getter(p) & minority:
                    affected.add(p["id"])
            grouped[field].append(" vs ".join(f'"{v}" ({plural(n, "product")})' for v, n in cluster))

    flag("Product types", spelling_clusters(types), lambda p: {p.get("product_type", "")})
    flag("Option names", spelling_clusters(opt_names), lambda p: {o["name"] for o in p.get("options", [])})
    for name, counter in opt_values.items():
        flag("Option values", spelling_clusters(counter),
             lambda p, name=name: {v for o in p.get("options", []) if norm(o["name"]) == name for v in o.get("values", [])})
    for field, cases in grouped.items():
        findings.append({
            "text": f"{field} spelled in more than one way: {plural(len(cases), 'case')}",
            "examples": cases[:4],
        })

    candidates = near_matches(types.keys())
    rate = len(affected) / len(products) if products else 0
    return {
        "dimension": "Attribute Standardization",
        "label": label_by_rate(rate),
        "provisional": True,
        "metrics": {
            "products_with_inconsistent_spelling": len(affected),
            "share_affected": round(rate, 3),
            "distinct_product_types": len([t for t in types if t]),
            "option_names": dict(opt_names),
        },
        "findings": findings,
        "ai_candidates": [{"field": "product_type", "pair": list(pr)} for pr in candidates],
        "rule": f"Ready below 5%, critical above 15% of products using a non-dominant spelling. Now {pct(rate)}.",
    }


# ---------- Dimension 2: field completeness ----------
def check_completeness(products, pages):
    checks = {
        f"description of {MIN_DESCRIPTION_WORDS}+ words": lambda p: words(text_of(p.get("body_html"))) >= MIN_DESCRIPTION_WORDS,
        "product type set": lambda p: bool((p.get("product_type") or "").strip()),
        "at least one image": lambda p: bool(p.get("images")),
        "SKU on every variant": lambda p: bool(p.get("variants")) and all((v.get("sku") or "").strip() for v in p["variants"]),
    }
    rates, findings = {}, []
    for name, fn in checks.items():
        missing = [p for p in products if not fn(p)]
        rate = 1 - len(missing) / len(products)
        rates[name] = round(rate, 3)
        if missing:
            findings.append({
                "text": f"{name}: filled on {pct(rate)} of products ({len(missing)} missing)",
                "examples": [p["title"] for p in missing[:3]],
            })
    empty_desc = sum(1 for p in products if words(text_of(p.get("body_html"))) == 0)
    by_handle = {p.get("handle"): p for p in products}
    hidden = []
    for pg in pages:
        prod = by_handle.get(pg.get("handle"))
        nodes = list(iter_products(pg.get("jsonld", [])))
        if prod and nodes and words(text_of(prod.get("body_html"))) == 0 and words(str(nodes[0].get("description", ""))) > 0:
            hidden.append(prod["title"])
    if empty_desc:
        findings.append({
            "text": f"{empty_desc} products have an empty description field in the product data",
            "examples": [p["title"] for p in products if words(text_of(p.get("body_html"))) == 0][:3],
        })
    if hidden:
        findings.append({
            "text": f"On {len(hidden)} of {len(pages)} sampled product pages, the page shows a description that the product data does not contain. Systems reading the catalog see no text.",
            "examples": hidden[:3],
        })
    median_words = sorted(words(text_of(p.get("body_html"))) for p in products)[len(products) // 2]
    overall = sum(rates.values()) / len(rates)
    label = READY if overall >= 0.9 else CRITICAL if overall < 0.7 else NEEDS
    return {
        "dimension": "Field Completeness",
        "label": label,
        "provisional": False,
        "metrics": {"fill_rates": rates, "average_fill_rate": round(overall, 3), "empty_descriptions": empty_desc,
                    "median_description_words": median_words, "descriptions_only_on_page": len(hidden)},
        "findings": findings,
        "rule": f"Ready at 90%+ average fill rate, critical below 70%. Now {pct(overall)}.",
    }


# ---------- Dimension 3: category tree ----------
def check_categories(products, collections):
    types = Counter((p.get("product_type") or "").strip().lower() for p in products)
    format_typed = sum(n for t, n in types.items() if t in FORMAT_TYPES)
    promo = [c["title"] for c in collections if PROMO_RE.search(c["title"])]
    internal = [c["title"] for c in collections if INTERNAL_RE.search(c["title"]) and c["title"] not in promo]
    customer = [c["title"] for c in collections if c["title"] not in promo and c["title"] not in internal]

    findings = []
    if format_typed:
        examples = [f'"{t}" ({n})' for t, n in types.most_common() if t in FORMAT_TYPES][:3]
        findings.append({
            "text": f"{pct(format_typed / len(products))} of products are typed by sales format, not by what the product is",
            "examples": examples,
        })
    if promo:
        findings.append({"text": f"{len(promo)} of {len(collections)} public collections are campaigns or promotions", "examples": promo[:3]})
    if internal:
        findings.append({"text": f"{len(internal)} public collections look like internal or operational groupings", "examples": internal[:3]})

    noise = (len(promo) + len(internal)) / len(collections) if collections else 0
    format_rate = format_typed / len(products) if products else 0
    worst = max(noise, format_rate)
    label = READY if worst < 0.2 else CRITICAL if worst > 0.5 else NEEDS
    return {
        "dimension": "Category Tree Design",
        "label": label,
        "provisional": True,
        "metrics": {
            "public_collections": len(collections),
            "promo_collections": len(promo),
            "internal_looking_collections": len(internal),
            "products_typed_by_format": format_typed,
        },
        "findings": findings,
        "ai_candidates": customer[:60],
        "rule": f"Ready if under 20% of collections are promo/internal and under 20% of products are typed by format; critical above 50%. Now {pct(noise)} and {pct(format_rate)}.",
        "caveat": "Based on the public collection list, which can include collections that are not in the store menu.",
    }


# ---------- Dimension 4: variant logic ----------
COLOR_OPTIONS = {"color", "colour", "shade", "finish", "material", "style", "scent", "flavor", "flavour"}


def base_title(title):
    t = re.sub(r"\(.*?\)", "", title)
    t = re.split(r"\s[-–—|]\s", t)[0]
    return norm(t)


def check_variants(products, pages):
    groups = defaultdict(list)
    for p in products:
        groups[base_title(p["title"])].append(p)
    split = []
    for base, members in groups.items():
        if len(members) < 2:
            continue
        has_color_option = any(norm(o["name"]) in COLOR_OPTIONS for m in members for o in m.get("options", []))
        if not has_color_option:
            split.append((base, members))
    split_products = sum(len(m) for _, m in split)
    rate = split_products / len(products) if products else 0

    findings = []
    for base, members in sorted(split, key=lambda x: -len(x[1]))[:3]:
        shared = set.intersection(*(set(m.get("tags", [])) for m in members))
        link = [t for t in shared if re.search(r"master|group|family|parent", t, re.I)]
        findings.append({
            "text": f'{len(members)} separate products for one item: "{members[0]["title"].split(" - ")[0]}"',
            "examples": [m["title"] for m in members[:3]],
            "linked_by_tag": link[:1],
        })
    varies = Counter()
    for pg in pages:
        for node in iter_products(pg.get("jsonld", [])):
            for v in (node.get("variesBy") or []):
                varies[str(v).rsplit("/", 1)[-1]] += 1
    page_groups_color = any(k in ("color", "colour") for k in varies)
    if split and page_groups_color:
        findings.append({
            "text": "The product pages' structured data does describe these as one product varying by color. Only the catalog splits them, so agents reading pages see the grouping and agents reading the catalog do not.",
            "examples": [f"variesBy: {', '.join(sorted(varies))}"],
        })
    label = label_by_rate(rate)
    if label == CRITICAL and page_groups_color:
        label = NEEDS  # half solved: pages group the colors, only the catalog splits them
    return {
        "dimension": "Variant & Configurable Logic",
        "label": label,
        "provisional": False,
        "metrics": {
            "products_split_into_separate_listings": split_products,
            "share_split": round(rate, 3),
            "item_groups_split": len(split),
            "structured_data_varies_by": dict(varies),
        },
        "findings": findings,
        "rule": f"Ready below 5%, critical above 15% of products that are really variants of another product. Now {pct(rate)}. One level better when the product pages' structured data already groups the colors.",
    }


# ---------- Dimension 5: metadata & semantic layer (rule signals) ----------
def iter_products(node):
    if isinstance(node, list):
        for n in node:
            yield from iter_products(n)
    elif isinstance(node, dict):
        t = node.get("@type")
        if t in ("Product", "ProductGroup") or (isinstance(t, list) and ("Product" in t or "ProductGroup" in t)):
            yield node
        for k in ("@graph", "mainEntity"):
            if k in node:
                yield from iter_products(node[k])


JSONLD_FIELDS = ["name", "description", "image", "brand", "sku", "gtin", "offers", "color", "material", "aggregateRating"]


def jsonld_field_presence(pages):
    present, total = Counter(), 0
    for pg in pages:
        nodes = list(iter_products(pg.get("jsonld", [])))
        if not nodes:
            continue
        total += 1
        node = nodes[0]
        variant = (node.get("hasVariant") or [{}])[0] if isinstance(node.get("hasVariant"), list) else {}
        for f in JSONLD_FIELDS:
            keys = [k for k in list(node) + list(variant) if k == f or (f == "gtin" and k.startswith("gtin"))]
            if keys:
                present[f] += 1
    return {f: f"{present[f]}/{total}" for f in JSONLD_FIELDS}, total


def check_semantics(products, pages):
    code_like = [p["title"] for p in products if re.fullmatch(r"[A-Z0-9][A-Z0-9\-_/ .]{2,}", p["title"]) and re.search(r"\d", p["title"])]
    all_tags = Counter(t for p in products for t in p.get("tags", []))
    kv = {t for t in all_tags if ("::" in t or "=>" in t or re.match(r"^[A-Za-z_ ]+:[^/]", t)) and KV_TAG_RE.match(t)}
    system = {t for t in all_tags if SYSTEM_TAG_RE.search(t)} - kv
    plain = set(all_tags) - system - kv
    meaningful = re.compile(r"material|hue|colou?r|gender|silhouette|principle|finish|skin|scent|benefit", re.I)
    no_plain = [p for p in products if not (set(p.get("tags", [])) & plain)]
    presence, pages_with = jsonld_field_presence(pages)

    findings = []
    if system:
        findings.append({
            "text": f"{len(system)} of {len(all_tags)} distinct tags are system or operations codes, mixed in with customer-facing tags",
            "examples": [t for t, _ in all_tags.most_common() if t in system][:3],
        })
    if kv:
        findings.append({
            "text": f"{len(kv)} tags hold structured attributes (key and value) instead of real product fields",
            "examples": ([t for t, _ in all_tags.most_common() if t in kv and meaningful.search(t)] or
                         [t for t, _ in all_tags.most_common() if t in kv])[:3],
        })
    if no_plain:
        findings.append({
            "text": f"{pct(len(no_plain) / len(products))} of products have no customer-facing tag at all",
            "examples": [p["title"] for p in no_plain[:3]],
        })
    if code_like:
        findings.append({"text": f"{len(code_like)} titles look like codes, not names", "examples": code_like[:3]})
    missing_ld = [f for f, v in presence.items() if v.startswith("0/")]
    if pages_with and missing_ld:
        findings.append({
            "text": f"Structured data on product pages lacks: {', '.join(missing_ld)}",
            "examples": [f"checked {pages_with} product pages"],
        })
    return {
        "dimension": "Metadata & Semantic Layer",
        "label": PENDING,
        "provisional": True,
        "metrics": {
            "distinct_tags": len(all_tags),
            "system_tags": len(system),
            "key_value_tags": len(kv),
            "customer_tags": len(plain),
            "products_without_customer_tag": len(no_plain),
            "code_like_titles": len(code_like),
            "structured_data_pages": pages_with,
            "structured_data_fields": presence,
        },
        "findings": findings,
        "rule": "Label set by the AI review of titles and descriptions (average score 4+ ready, below 3 critical).",
    }


NOT_CHECKABLE = [
    "Image alt text. Not included in the public product data.",
    "Zero-result search rate (TMO's article: above 5% is a warning). Needs the store's own search logs.",
    "Metafields and internal attribute sets. Not exposed in public product data.",
    "The store menu itself. The public collection list is used as a stand-in.",
]


def analyze(path):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    products = d.get("products", [])
    if not products:
        raise SystemExit(f"{path}: no products in file ({d.get('error', 'unknown reason')})")
    pages = d.get("product_pages", [])
    dims = [
        check_attributes(products),
        check_completeness(products, pages),
        check_categories(products, d.get("collections", [])),
        check_variants(products, pages),
        check_semantics(products, pages),
    ]
    return {
        "store": d["store"],
        "data_fetched_at": d["fetched_at"],
        "analyzed_at": datetime.now(timezone.utc).isoformat(),
        "products_checked": len(products),
        "sample_note": "The first products in the store's public product list (up to 250). TMO's article suggests 100 SKUs from top-revenue categories; revenue is not public, so this sample is not revenue-ranked.",
        "dimensions": dims,
        "not_checkable": NOT_CHECKABLE,
    }


def main():
    ap = argparse.ArgumentParser(description="Rule-based catalog checks")
    ap.add_argument("files", nargs="+")
    args = ap.parse_args()
    RESULTS_DIR.mkdir(exist_ok=True)
    for f in args.files:
        r = analyze(f)
        name = Path(f).stem + ".rules.json"
        (RESULTS_DIR / name).write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n== {r['store']}  ({r['products_checked']} products)")
        for dim in r["dimensions"]:
            tag = " (provisional)" if dim["provisional"] and dim["label"] != PENDING else ""
            print(f"  {dim['dimension']:<30} {dim['label']}{tag}")
            for fnd in dim["findings"][:4]:
                print(f"      - {fnd['text']}")
                print(f"          e.g. {' | '.join(map(str, fnd['examples']))[:150]}")
        print(f"  saved: results/{name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
