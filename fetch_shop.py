#!/usr/bin/env python3
"""Shop Checker, step 1: fetch public product data from Shopify stores.

Python standard library only, nothing to install.
Usage:  python fetch_shop.py https://www.allbirds.com https://www.example.com

At most 12 requests per store, 1.5 seconds apart:
  - /products.json    (up to 250 products)
  - /collections.json
  - 10 product pages   (only to look for machine-readable product data)
Output: data/<store>.json
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

USER_AGENT = "ShopCheckerDemo/0.1 (student research prototype, low request rate)"
PAUSE_SECONDS = 1.5
MAX_PRODUCTS = 250
PRODUCT_PAGES = 10
DATA_DIR = Path(__file__).resolve().parent / "data"

JSONLD_RE = re.compile(
    r'<script[^>]*type\s*=\s*["\']?application/ld\+json["\']?[^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
OG_TYPE_RE = re.compile(
    r'<meta[^>]+property=["\']og:type["\'][^>]+content=["\']([^"\']+)', re.IGNORECASE
)


ACCEPT_JSON = "application/json"
ACCEPT_HTML = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"


def get(url, accept=ACCEPT_JSON):
    """Return (status, text). Status 0 means no connection."""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": accept, "Accept-Language": "en"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print(f"    no connection: {e}")
        return 0, ""


def base_url(raw):
    if "://" not in raw:
        raw = "https://" + raw
    p = urlparse(raw)
    return f"{p.scheme}://{p.netloc}"


def get_json(url):
    status, text = get(url)
    if status != 200:
        return status, None
    try:
        return status, json.loads(text)
    except json.JSONDecodeError:
        return status, None  # e.g. HTML instead of JSON: not Shopify, or blocked


def jsonld_types(blocks):
    """Collect @type values, including nested @graph lists."""
    types = []

    def walk(node):
        if isinstance(node, list):
            for n in node:
                walk(n)
        elif isinstance(node, dict):
            t = node.get("@type")
            if t:
                types.extend(t if isinstance(t, list) else [t])
            for key in ("@graph", "mainEntity", "itemListElement"):
                if key in node:
                    walk(node[key])

    for b in blocks:
        walk(b)
    return types


def inspect_page(html):
    """Describe what a product page contains, so a missing result can be explained."""
    blocks = []
    for raw in JSONLD_RE.findall(html):
        try:
            blocks.append(json.loads(raw.strip()))
        except json.JSONDecodeError:
            blocks.append({"_unparsed": raw.strip()[:500]})
    types = jsonld_types(blocks)
    title = TITLE_RE.search(html)
    og = OG_TYPE_RE.search(html)
    return {
        "html_bytes": len(html),
        "page_title": title.group(1).strip()[:120] if title else None,
        "og_type": og.group(1) if og else None,
        "mentions_ld_json": "ld+json" in html.lower(),
        "has_microdata_product": "schema.org/product" in html.lower(),
        "jsonld_types": types,
        "has_product_jsonld": "Product" in types or "ProductGroup" in types,
        "jsonld": blocks,
    }


def fetch_store(raw_url):
    base = base_url(raw_url)
    host = urlparse(base).netloc
    print(f"\n== {base}")
    result = {
        "store": base,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "requests": [],
        "products": [],
        "collections": [],
        "product_pages": [],
    }

    def log(url, status):
        result["requests"].append({"url": url, "status": status})

    url = f"{base}/products.json?limit={MAX_PRODUCTS}"
    status, data = get_json(url)
    log(url, status)
    if not data or "products" not in data:
        reason = {403: "access denied", 404: "not found", 429: "rate limited"}.get(status, "unavailable")
        print(f"    products.json {reason} (status {status}). Not Shopify, or blocked.")
        result["error"] = f"products.json status {status}"
        return host, result
    result["products"] = data["products"]
    print(f"    products: {len(result['products'])}")
    time.sleep(PAUSE_SECONDS)

    url = f"{base}/collections.json?limit=250"
    status, data = get_json(url)
    log(url, status)
    if data and "collections" in data:
        result["collections"] = data["collections"]
    print(f"    collections: {len(result['collections'])} (status {status})")

    products = result["products"]
    step = max(1, len(products) // PRODUCT_PAGES)
    for prod in products[::step][:PRODUCT_PAGES]:
        time.sleep(PAUSE_SECONDS)
        url = f"{base}/products/{prod.get('handle', '')}"
        status, html = get(url, accept=ACCEPT_HTML)
        log(url, status)
        page = {"handle": prod.get("handle"), "status": status, "starts_with": html[:200]}
        page.update(inspect_page(html))
        result["product_pages"].append(page)
    pages = result["product_pages"]
    if pages:
        hits = sum(p["has_product_jsonld"] for p in pages)
        mentions = sum(p["mentions_ld_json"] for p in pages)
        avg_kb = sum(p["html_bytes"] for p in pages) / len(pages) / 1024
        print(f"    product pages with Product JSON-LD: {hits}/{len(pages)}")
        print(f"    pages mentioning ld+json at all: {mentions}/{len(pages)}, average size {avg_kb:.0f} KB")
    return host, result


def main():
    ap = argparse.ArgumentParser(description="Fetch public Shopify product data")
    ap.add_argument("stores", nargs="+", help="store addresses, e.g. https://www.allbirds.com")
    args = ap.parse_args()
    DATA_DIR.mkdir(exist_ok=True)
    for i, store in enumerate(args.stores):
        if i:
            time.sleep(PAUSE_SECONDS)
        host, result = fetch_store(store)
        out = DATA_DIR / (host.replace(":", "_") + ".json")
        out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"    saved: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
