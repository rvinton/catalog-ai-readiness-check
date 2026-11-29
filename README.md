# Catalog AI-Readiness Check

A small tool that checks how well an online store's product catalog works for AI search and
AI shopping assistants. It scores a Shopify store against the five dimensions from TMO Group's
article on catalog structure for AI commerce
(https://www.tmogroup.asia/insights/catalog-structure-ai-commerce/):

1. Attribute Standardization
2. Field Completeness
3. Category Tree Design
4. Variant & Configurable Logic
5. Metadata & Semantic Layer

Each dimension gets one of the article's labels, **Ready**, **Needs Improvement** or
**Critical Gap**, with real examples from the store and a concrete fix. The three weakest
products are rewritten as a before/after example.

> **Demo video:** [examples/demo_video.mp4](examples/demo_video.mp4) (about 70 seconds, captions only)
>
> **Sample reports (PDF):** [Kylie Cosmetics](examples/report_kyliecosmetics.pdf) ·
> [Allbirds](examples/report_allbirds.pdf), public data from November 2026

## Why this exists

AI search and shopping assistants only work as well as the product data behind them. TMO Group
published a clear framework for checking whether a catalog is ready for that, but applying it
still means going through a catalog by hand. This prototype shows how the check could run in
minutes, on any Shopify store, from public data only.

## How it was built

The idea, the plan and the decisions are mine (Roman Vintonyak): which problem to pick, how to
turn the article's five dimensions into checks, where the thresholds sit, what the report must
and must not claim. Most of the code was written with Claude, over a few evenings, as
AI-assisted ("vibe-coded") development. Commits are co-authored accordingly.

That is part of the point: this demo shows an idea and how I use AI to get from an idea to
something working quickly. It is a prototype, not a product. A real version for clients would
need more work, see "What a real version would need" below.

## Run it

Needs Python 3 (standard library only, nothing to install). The AI review step additionally
needs [Claude Code](https://claude.com/claude-code) logged in; without it, the tool still runs
all rule checks.

```
python run.py https://www.kyliecosmetics.com
```

The report opens in your browser (`reports/<store>.html`). Print it to PDF with Ctrl+P.

| Option | What it does |
|---|---|
| `--no-ai` | rule checks only, no Claude Code needed |
| `--refresh` | fetch fresh store data first |
| `--force-ai` | ask Claude again instead of using saved answers |
| `--fake` | offline test with placeholder AI answers (report is marked as test data) |

## Making the demo video

The video is built from a real run, not recorded by hand:

```
python -u run.py https://www.kyliecosmetics.com --no-open > run_output.txt
python tools/make_video.py reports/www.kyliecosmetics.com.html run_output.txt demo_video.mp4
```

`tools/make_video.py` replays the terminal output line by line, walks through the report with
captions, and adds a title and an end card. It needs `pip install playwright pillow`,
`playwright install chromium` and ffmpeg.

## How it works

```
store URL -> fetch_shop.py -> analyze_rules.py -> analyze_ai.py -> build_report.py -> report
```

`run.py` runs all four steps.

1. **Fetch** (`fetch_shop.py`): the store's public product data (`/products.json`, up to 250
   products), its public collections, and 10 product pages to check for structured data
   (schema.org JSON-LD). About 12 requests per store, 1.5 seconds apart.
2. **Rule checks** (`analyze_rules.py`): spelling variants of the same attribute, fill rates of
   key fields, promotional or internal collections, products typed by sales format, colors
   listed as separate products, system codes mixed into tags, structured data coverage.
3. **AI review** (`analyze_ai.py`): Claude, called through `claude -p`, decides which values
   mean the same thing, which collection names are not customer language, and rates each
   product's title and description from 1 to 5. It then rewrites the three weakest products
   using only facts from the data and marks anything missing as `[to confirm]`. About 5 calls
   per store. Every prompt and answer is saved in `results/ai_log/`.
4. **Report** (`build_report.py`): final labels, an overall verdict based on the article's
   rule of thumb (two or more critical gaps mean AI tools will likely underperform), findings
   with examples, before/after rewrites, and what cannot be checked from outside.

## Limits

- Thresholds are this tool's own proposal. The article defines the five dimensions and the
  labels, not where the lines are.
- Public data only: no metafields, no internal attribute sets, no image alt text, no search logs.
- The sample is the first 250 products in the public list, not the top-revenue SKUs the
  article suggests.
- Shopify only. Some stores block `/products.json`.
- AI judgments vary between runs. The report shows the reasoning so a person can check it.

## What a real version would need

- **Adobe Commerce / Magento support** through GraphQL and attribute sets, since many larger
  catalogs run there.
- **Client-side data** through the Shopify Admin API and Magento admin: full catalog,
  metafields, and search logs for the zero-result rate the article names as a key warning sign.
- **A fix loop:** AI proposes corrections, a person approves them, the tool writes them back
  and tracks the article's metrics (zero-result rate, search refinement, recommendation
  click-through) before and after.
- **Scheduled runs**, for example monthly in CI, so a catalog is re-scored as it changes.
- **Agent tests:** let real AI shopping agents try to find and buy products and record where
  they fail.
- **A free public version** as a first step for store owners: check your store, then get help
  fixing it.

## License

MIT
