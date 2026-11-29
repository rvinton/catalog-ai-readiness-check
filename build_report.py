#!/usr/bin/env python3
"""Shop Checker, step 4: final scores and the HTML report.

Usage:  python build_report.py www.allbirds.com
Reads:  data/<store>.json, results/<store>.rules.json, results/<store>.ai.json (optional)
Writes: reports/<store>.html  (open in a browser; print to PDF for an email attachment)
"""
import argparse
import html
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import analyze_rules as rules

HERE = Path(__file__).resolve().parent
ARTICLE_URL = "https://www.tmogroup.asia/insights/catalog-structure-ai-commerce/"
READY, NEEDS, CRITICAL, PENDING = rules.READY, rules.NEEDS, rules.CRITICAL, rules.PENDING
ORDER = ["Attribute Standardization", "Field Completeness", "Category Tree Design",
         "Variant & Configurable Logic", "Metadata & Semantic Layer"]


def e(x):
    return html.escape(str(x))


def pct(x):
    return f"{100 * x:.0f}%"


# ---------------- scoring ----------------
def final_scores(products, rule_dims, ai):
    tasks = (ai or {}).get("tasks", {})
    n = len(products)
    dims = {k: dict(v) for k, v in rule_dims.items()}

    # 1: rule spelling issues + AI-confirmed same-meaning groups
    d1 = dims["Attribute Standardization"]
    affected = d1["metrics"]["products_with_inconsistent_spelling"]
    groups = tasks.get("attributes", {}).get("answer", {}).get("groups", [])
    ai_findings = []
    for g in groups:
        field = g.get("field")
        if field == "product_type":
            counts = Counter((p.get("product_type") or "").strip() for p in products)
        else:
            counts = Counter(o["name"] for p in products for o in p.get("options", []))
        present = [(v, counts.get(v, 0)) for v in g.get("values", []) if counts.get(v, 0)]
        if len(present) < 2:
            continue  # a value the AI named does not exist in the data
        if len({rules.fold(v) for v, _ in present}) < 2:
            continue  # case-only difference, already counted by the rules
        if all(v.strip().lower() in rules.FORMAT_TYPES for v, _ in present):
            continue  # sales formats are scored under dimension 3
        present.sort(key=lambda x: -x[1])
        affected += sum(c for _, c in present[1:])
        ai_findings.append({
            "text": f"Same meaning, different values ({'product type' if field == 'product_type' else 'option name'}): merge into \"{g.get('suggested_value', present[0][0])}\"",
            "examples": [f'"{v}" ({c})' for v, c in present],  # count = products
            "note": g.get("reason", ""),
        })
    rate = affected / n
    d1["label"] = rules.label_by_rate(rate)
    d1["findings"] = d1["findings"] + ai_findings
    d1["summary_metric"] = f"{affected} of {n} products use a non-standard value ({pct(rate)})"
    d1["ai_comment"] = tasks.get("attributes", {}).get("answer", {}).get("comment")
    d1["rule"] = "Ready below 5%, critical gap above 15% of products using a non-standard value."

    # 2: rules only
    d2 = dims["Field Completeness"]
    d2["summary_metric"] = f"average fill rate {pct(d2['metrics']['average_fill_rate'])}, median description {d2['metrics']['median_description_words']} words"

    # 3: rule noise + AI-flagged collections
    d3 = dims["Category Tree Design"]
    m = d3["metrics"]
    cat = tasks.get("categories", {}).get("answer", {})
    flagged = cat.get("internal_or_unclear", [])
    noise = (m["promo_collections"] + m["internal_looking_collections"] + len(flagged)) / max(1, m["public_collections"])
    format_rate = m["products_typed_by_format"] / n
    worst = max(noise, format_rate)
    d3["label"] = READY if worst < 0.2 else CRITICAL if worst > 0.5 else NEEDS
    if flagged:
        d3["findings"] = d3["findings"] + [{
            "text": f"{len(flagged)} more collection names do not read like customer language",
            "examples": [f["name"] for f in flagged[:3]],
            "note": flagged[0].get("reason", ""),
        }]
    d3["summary_metric"] = f"{pct(noise)} of public collections are promotional or internal; {pct(format_rate)} of products typed by sales format"
    d3["ai_comment"] = cat.get("comment")
    d3["rule"] = "Ready if under 20% of collections are promotional or internal and under 20% of products are typed by sales format; critical gap above 50%."

    # 4: rules only
    d4 = dims["Variant & Configurable Logic"]
    d4["summary_metric"] = f"{d4['metrics']['products_split_into_separate_listings']} products listed separately although they are variants ({pct(d4['metrics']['share_split'])})"

    # 5: AI scores
    d5 = dims["Metadata & Semantic Layer"]
    scored = []
    for name, t in tasks.items():
        if name.startswith("semantics_"):
            scored += t["answer"].get("products", [])
    by_id = {p["id"]: p for p in products}
    scored = [s for s in scored if int(s["id"]) in by_id]
    if scored:
        avg = sum(s["score"] for s in scored) / len(scored)
        d5["label"] = READY if avg >= 4 else CRITICAL if avg < 3 else NEEDS
        missing = Counter(x for s in scored for x in s.get("missing", []))
        lowest = sorted(scored, key=lambda s: s["score"])[:3]
        d5["findings"] = [{
            "text": f"Average text quality {avg:.1f} of 5 across {len(scored)} rated products",
            "examples": [f"{k} ({v})" for k, v in missing.most_common(4)],
            "note": "Most often missing, by number of products.",
        }] + [{
            "text": f"Score {s['score']}: {by_id[int(s['id'])]['title']}",
            "examples": [s.get("note", "")],
        } for s in lowest] + d5["findings"]
        d5["summary_metric"] = f"average text score {avg:.1f} of 5 ({len(scored)} products rated by AI)"
        on_page = dims["Field Completeness"]["metrics"].get("descriptions_only_on_page", 0)
        if on_page:
            d5["findings"].insert(1, {
                "text": f"Rated on the product data. On {on_page} of 10 sampled product pages the website shows a description that the product data does not contain, so shoppers on the site see more text than a system reading the catalog.",
                "examples": [],
            })
        d5["score_distribution"] = dict(sorted(Counter(s["score"] for s in scored).items()))
    else:
        d5["summary_metric"] = "AI review not run yet"
    d5["rule"] = "AI rates each product's title and description from 1 to 5. Ready at an average of 4 or more, critical gap below 3."

    final = [dims[k] for k in ORDER]
    crit = sum(1 for d in final if d["label"] == CRITICAL)
    needs = sum(1 for d in final if d["label"] == NEEDS)
    if crit >= 2:
        verdict = "AI tools will likely underperform on this catalog until the critical gaps are fixed."
    elif crit == 1 and needs >= 3:
        verdict = "One critical gap to fix first. The rest is typical of a scaled catalog, where targeted fixes bring quick gains."
    elif needs >= 3:
        verdict = "Typical of a scaled catalog: targeted fixes can bring measurable gains quickly."
    elif crit == 1:
        verdict = "One critical gap stands between this catalog and good AI performance."
    else:
        verdict = "The catalog is in good shape for AI search and shopping assistants."
    return final, {"critical": crit, "needs": needs, "verdict": verdict}


# ---------------- HTML ----------------
CSS = """
:root{--ink:#16181d;--mid:#4b5160;--soft:#7a8090;--line:#e3e5ea;--bg:#fff;
--ready:#2e7d4f;--needs:#a8650a;--critical:#b3261e;--pending:#7a8090}
*{box-sizing:border-box}
body{margin:0;background:#f4f5f7;color:var(--ink);font:15px/1.55 "Segoe UI",system-ui,-apple-system,Helvetica,Arial,sans-serif}
.page{max-width:880px;margin:32px auto;background:var(--bg);padding:48px 56px;border-radius:6px}
h1{font-size:28px;line-height:1.2;margin:0 0 6px;font-weight:650}
h2{font-size:19px;margin:0;font-weight:650}
h3{font-size:15px;margin:18px 0 6px;font-weight:650}
.sub{color:var(--soft);font-size:13.5px}
.verdict{margin:28px 0 8px;padding:20px 24px;border-left:4px solid var(--ink);background:#f7f8fa}
.verdict p{margin:0;font-size:18px;font-weight:600}
.verdict .sub{margin-top:6px}
table.overview{width:100%;border-collapse:collapse;margin:18px 0 8px}
table.overview td{padding:10px 8px;border-bottom:1px solid var(--line);vertical-align:top}
table.overview td:first-child{width:34%;font-weight:600}
table.overview td:nth-child(2){width:24%;white-space:nowrap}
.label{font-weight:650}.label::before{content:"";display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:7px;background:currentColor;vertical-align:1px}
.Ready{color:var(--ready)}.Needs{color:var(--needs)}.Critical{color:var(--critical)}.Pending{color:var(--pending)}
section.dim{border-top:1px solid var(--line);padding-top:24px;margin-top:28px;break-inside:avoid-page}
.dimhead{display:flex;justify-content:space-between;align-items:baseline;gap:16px}
.rule{color:var(--soft);font-size:13px;margin:6px 0 10px}
ul.findings{padding-left:18px;margin:8px 0}
ul.findings li{margin:8px 0}
.ex{display:block;color:var(--mid);font-size:13px;margin-top:2px;word-break:break-word}
.note{display:block;color:var(--soft);font-size:13px;font-style:italic}
.ai{color:var(--mid);font-size:14px;margin:10px 0 0}
.caveat{color:var(--soft);font-size:12.5px}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:20px;margin:14px 0 6px}
.pair>div{border:1px solid var(--line);border-radius:5px;padding:14px 16px;font-size:14px}
.pair .tag{font-size:11.5px;text-transform:uppercase;letter-spacing:.06em;color:var(--soft);margin-bottom:6px}
.pair .t{font-weight:650;margin-bottom:6px}
.attrs{font-size:13px;color:var(--mid);margin-top:8px}
.product{break-inside:avoid-page;margin-bottom:22px}
footer{margin-top:40px;border-top:1px solid var(--line);padding-top:16px;color:var(--soft);font-size:12.5px}
a{color:#2f5fb3}
@media print{body{background:#fff;font-size:12.5px;line-height:1.45}.page{margin:0;padding:0 12mm;max-width:none;border-radius:0}
h1{font-size:24px}h2{font-size:16px}.verdict{margin:18px 0 6px;padding:14px 18px}.verdict p{font-size:15.5px}
table.overview td{padding:6px 6px}section.dim{padding-top:14px;margin-top:16px}ul.findings li{margin:5px 0}
.ex,.note,.rule,.caveat,.attrs{font-size:11.5px}.pair{gap:12px;margin:8px 0 4px}.pair>div{padding:10px 12px;font-size:12px}
.product{margin-bottom:12px}footer{margin-top:18px;padding-top:10px;font-size:11px;break-before:avoid}@page{size:A4;margin:12mm 0}}
"""


def label_html(label):
    cls = label.split()[0]
    return f'<span class="label {e(cls)}">{e(label)}</span>'


def findings_html(findings):
    out = []
    for f in findings:
        ex = " · ".join(str(x) for x in f.get("examples", []) if x)
        li = f"<li>{e(f['text'])}"
        if ex:
            li += f'<span class="ex">{e(ex[:300])}</span>'
        if f.get("note"):
            li += f'<span class="note">{e(f["note"])}</span>'
        out.append(li + "</li>")
    return '<ul class="findings">' + "".join(out) + "</ul>" if out else "<p class='sub'>No issues found.</p>"


def rewrite_html(products, ai):
    t = (ai or {}).get("tasks", {}).get("rewrite")
    if not t:
        return ""
    by_id = {p["id"]: p for p in products}
    blocks = []
    for r in t["answer"].get("products", []):
        p = by_id.get(int(r.get("id", -1)))
        if not p:
            continue
        old = rules.text_of(p.get("body_html"))
        old_short = (" ".join(old.split()[:70]) + (" ..." if len(old.split()) > 70 else "")) if old else "(empty in product data)"
        attrs = " · ".join(f"{k}: {v}" for k, v in (r.get("attributes") or {}).items())
        needs = ", ".join(r.get("needs_from_brand") or [])
        blocks.append(f"""
<div class="product">
 <div class="pair">
  <div><div class="tag">Before</div><div class="t">{e(p['title'])}</div><div>{e(old_short)}</div>
   <div class="attrs">Type: {e(p.get('product_type') or '(none)')}</div></div>
  <div><div class="tag">After (AI draft for review)</div><div class="t">{e(r.get('new_title',''))}</div><div>{e(r.get('new_description',''))}</div>
   <div class="attrs">{e(attrs)}</div></div>
 </div>
 {f'<div class="caveat">Facts to confirm with the brand: {e(needs)}</div>' if needs else ''}
</div>""")
    if not blocks:
        return ""
    return f"""<section class="dim"><div class="dimhead"><h2>Before and after: three rewritten products</h2></div>
<p class="rule">The AI rewrote three low-scoring products that have some text to work with, using only facts in the product data. Facts a shopper would need but the data does not contain are listed for the brand to confirm, never guessed.</p>
{''.join(blocks)}</section>"""


def build(host, use_ai=True, allow_fake=False):
    data = json.loads((HERE / "data" / f"{host}.json").read_text(encoding="utf-8"))
    rr = json.loads((HERE / "results" / f"{host}.rules.json").read_text(encoding="utf-8"))
    ai_path = HERE / "results" / f"{host}.ai.json"
    ai = json.loads(ai_path.read_text(encoding="utf-8")) if (use_ai and ai_path.exists()) else None
    if ai and ai.get("fake") and not allow_fake:
        ai = None  # offline test answers never end up in a real report
    products = data["products"]
    final, overall = final_scores(products, {d["dimension"]: d for d in rr["dimensions"]}, ai)

    model = ""
    if ai:
        models = {t.get("usage", {}).get("model") for t in ai["tasks"].values()} - {None}
        model = ", ".join(sorted(models))
    fetched = data["fetched_at"][:10]
    rows = "".join(
        f"<tr><td>{i}. {e(d['dimension'])}</td><td>{label_html(d['label'])}</td><td class='sub'>{e(d.get('summary_metric',''))}</td></tr>"
        for i, d in enumerate(final, 1))
    sections = "".join(f"""
<section class="dim">
 <div class="dimhead"><h2>{i}. {e(d['dimension'])}</h2>{label_html(d['label'])}</div>
 <p class="rule">{e(d.get('rule',''))}</p>
 {findings_html(d['findings'])}
 {f'<p class="caveat">{e(d["caveat"])}</p>' if d.get('caveat') else ''}
</section>""" for i, d in enumerate(final, 1))
    not_checkable = "".join(f"<li>{e(x)}</li>" for x in rr["not_checkable"])
    fake = " (OFFLINE TEST DATA, NOT A REAL AI REVIEW)" if ai and ai.get("fake") else ""

    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Catalog AI-Readiness Check: {e(host)}</title><style>{CSS}</style></head><body><div class="page">
<div class="sub">Catalog AI-Readiness Check{e(fake)}</div>
<h1>{e(host)}</h1>
<div class="sub">{rr['products_checked']} products checked · public data fetched {e(fetched)} · report generated {datetime.now(timezone.utc).strftime('%Y-%m-%d')}</div>
<div class="verdict"><p>{e(overall['verdict'])}</p>
<div class="sub">{overall['critical']} critical gap{'s' if overall['critical'] != 1 else ''} · {overall['needs']} dimension{'s' if overall['needs'] != 1 else ''} needing improvement</div></div>
<table class="overview">{rows}</table>
{sections}
{rewrite_html(products, ai)}
<section class="dim"><h2>Not checkable from outside</h2><ul class="findings">{not_checkable}</ul>
<p class="caveat">{e(rr.get('sample_note',''))}</p></section>
<footer>
Framework: the five dimensions and the labels Ready, Needs Improvement and Critical Gap come from TMO Group's article
on catalog structure for AI commerce (<a href="{ARTICLE_URL}">tmogroup.asia</a>). The thresholds are this tool's own proposal, since the article does not define them.<br>
Data: public product data (/products.json, /collections.json) and 10 product pages, about 12 requests in total.
{f'AI review: Claude ({e(model)}), via Claude Code.' if model else 'No AI review yet.'}<br>
Prototype by Roman Vintonyak.
</footer></div></body></html>"""
    out = HERE / "reports" / f"{host}.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out, final, overall


def main():
    ap = argparse.ArgumentParser(description="Build the HTML report")
    ap.add_argument("stores", nargs="+", help="store host, e.g. www.allbirds.com")
    ap.add_argument("--fake", action="store_true", help="allow offline test answers")
    args = ap.parse_args()
    for host in args.stores:
        out, final, overall = build(host, allow_fake=args.fake)
        print(f"\n== {host}: {overall['verdict']}")
        for d in final:
            print(f"   {d['dimension']:<30} {d['label']}")
        print(f"   report: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
