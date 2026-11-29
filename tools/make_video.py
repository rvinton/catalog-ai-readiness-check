#!/usr/bin/env python3
"""Build the demo video: title card, terminal replay of a real run, report walkthrough, end card.

Usage:  python tools/make_video.py reports/www.kyliecosmetics.com.html run_output.txt demo.mp4

run_output.txt is the terminal output of a real `python run.py ...` run, copied as text.
The video replays that output line by line; nothing in it is made up.
Needs: pip install playwright pillow, `playwright install chromium`, and ffmpeg on PATH.
Set CHROME_PATH to use an installed Chrome instead of Playwright's Chromium.
Set VIDEO_VARIANT=application to add application lines to the title and end cards.
"""
import html, os, re, subprocess, sys, math
from pathlib import Path
from PIL import Image
from playwright.sync_api import sync_playwright

W, H, FPS = 1280, 720, 30
WORK = Path("work"); WORK.mkdir(exist_ok=True)
FONT = "Inter, 'Segoe UI', system-ui, sans-serif"
MONO = "'DejaVu Sans Mono', Consolas, monospace"
REPO = "github.com/rvinton/catalog-ai-readiness-check"
# VIDEO_VARIANT=application adds the application lines (title card and end card)
APPLICATION = os.environ.get("VIDEO_VARIANT") == "application"

def ease(t): return 0.5 - 0.5 * math.cos(math.pi * max(0, min(1, t)))

# ---------- HTML pieces ----------
def card_html(inner):
    return f"""<html><body style="margin:0;width:{W}px;height:{H}px;background:#f4f5f7;font-family:{FONT};
display:flex;align-items:center;justify-content:center;color:#16181d">{inner}</body></html>"""

TITLE = card_html(f"""<div style="width:980px">
<div style="font-size:20px;color:#7a8090;margin-bottom:14px">{"A demo for TMO Group" if APPLICATION else "A prototype"}</div>
<div style="font-size:54px;font-weight:700;line-height:1.1;margin-bottom:28px">Catalog AI-Readiness Check</div>
<div style="font-size:22px;color:#4b5160;margin-bottom:26px">{"Your article's five dimensions" if APPLICATION else "TMO Group's five dimensions"} for an AI-ready catalog, checked automatically:</div>
<div style="font-size:24px;line-height:1.75;font-weight:550">
1&nbsp; Attribute Standardization<br>2&nbsp; Field Completeness<br>3&nbsp; Category Tree Design<br>
4&nbsp; Variant &amp; Configurable Logic<br>5&nbsp; Metadata &amp; Semantic Layer</div></div>""")

END = card_html(f"""<div style="width:980px">
<div style="font-size:44px;font-weight:700;margin-bottom:22px">Roman Vintonyak</div>
<div style="font-size:24px;color:#4b5160;line-height:1.6">M.Sc. Software Engineering, University of Stuttgart
{"<br>Applying for an internship in Shanghai, March to September 2027" if APPLICATION else ""}</div>
<div style="font-size:22px;color:#7a8090;margin-top:34px">Code and how to run it: {REPO}</div></div>""")

def terminal_html(lines, cursor=True):
    body = "".join(f"<div>{html.escape(l) or '&nbsp;'}</div>" for l in lines)
    cur = '<span style="background:#cfd3da;color:#cfd3da">_</span>' if cursor else ""
    return f"""<html><body style="margin:0;width:{W}px;height:{H}px;background:#f4f5f7;font-family:{FONT}">
<div style="position:absolute;left:60px;top:40px;width:1160px;height:600px;background:#14161b;border-radius:10px;overflow:hidden;box-shadow:0 8px 30px rgba(0,0,0,.18)">
<div style="height:34px;background:#23262d;display:flex;align-items:center;padding-left:14px;gap:8px">
<span style="width:12px;height:12px;border-radius:6px;background:#4a4e57"></span><span style="width:12px;height:12px;border-radius:6px;background:#4a4e57"></span><span style="width:12px;height:12px;border-radius:6px;background:#4a4e57"></span>
<span style="color:#8a8f99;font-size:14px;margin-left:12px">Command Prompt</span></div>
<div style="padding:16px 22px;font-family:{MONO};font-size:16.5px;line-height:1.5;color:#d7dae0;white-space:pre">{body}{cur}</div></div></body></html>"""

def caption_html(text):
    return f"""<html><body style="margin:0;width:{W}px;height:{H}px;background:transparent;font-family:{FONT}">
<div style="position:absolute;left:0;right:0;bottom:22px;display:flex;justify-content:center">
<div style="background:rgba(20,22,27,.86);color:#fff;font-size:25px;font-weight:550;padding:12px 26px;border-radius:8px;max-width:1100px;text-align:center">{html.escape(text)}</div></div></body></html>"""

# ---------- rendering helpers ----------
class Shooter:
    def __init__(self, pw):
        self.b = pw.chromium.launch(executable_path=os.environ.get("CHROME_PATH") or None)
        self.p = self.b.new_page(viewport={"width": W, "height": H})
    def shot(self, content, path, transparent=False):
        self.p.set_content(content); self.p.wait_for_timeout(60)
        self.p.screenshot(path=str(path), omit_background=transparent)
        return Image.open(path).convert("RGBA")

class Scene:
    def __init__(self, name):
        self.tmp = WORK / f"{name}.tmp.mp4"; self.out = WORK / f"{name}.mp4"
        self.proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-pix_fmt", "yuv420p", "-r", str(FPS), str(self.tmp)], stdin=subprocess.PIPE)
        self.frames = 0
    def add(self, img, seconds=None, frames=None):
        n = frames if frames is not None else round(seconds * FPS)
        data = img.convert("RGB").tobytes()
        for _ in range(n): self.proc.stdin.write(data)
        self.frames += n
    def close(self):
        self.proc.stdin.close()
        if self.proc.wait() != 0: raise SystemExit("ffmpeg failed")
        os.replace(self.tmp, self.out); return self.out

def with_caption(img, cap):
    return Image.alpha_composite(img.convert("RGBA"), cap) if cap is not None else img

def fade(scene, img, seconds, fade_in=0.5, fade_out=0.5, cap=None):
    base = with_caption(img, cap).convert("RGB"); black = Image.new("RGB", (W, H), (244, 245, 247))
    n = round(seconds * FPS)
    for i in range(n):
        t = i / FPS; a = 1.0
        if t < fade_in: a = t / fade_in
        if seconds - t < fade_out: a = min(a, (seconds - t) / fade_out)
        scene.add(Image.blend(black, base, a) if a < 1 else base, frames=1)

# ---------- terminal replay ----------
def terminal_states(text):
    """Yield (lines, seconds) states that replay a real run."""
    shorten = lambda l: re.sub(r"[A-Za-z]:\\[^>\s]*?\\(shop-checker|TMO-demo-tool)", r"C:\\...\\\1", l)
    raw = [shorten(l.rstrip()) for l in text.splitlines() if l.strip() or True]
    while raw and not raw[0].strip(): raw.pop(0)
    prompt, cmd = raw[0].split(">", 1)
    prompt = "C:\\...\\TMO\\shop-checker>"  # short prompt; the real path is long
    shown = []
    for i in range(0, len(cmd) + 1, 2):  # typing the command
        yield [prompt + cmd[:i]], 0.05
    yield [prompt + cmd], 0.5
    shown = [prompt + cmd]
    for l in raw[1:]:
        if "asking Claude ... done" in l:
            head = l.split("done")[0]
            yield shown + [head], 0.9
            shown = shown + [l]; yield shown, 0.25
        elif l.strip().startswith("[") or l.strip().startswith("=="):
            shown = shown + [l]; yield shown, 0.45
        else:
            shown = shown + [l]; yield shown, 0.12
    yield shown, 2.5

def tail(lines, n=21): return lines[-n:]

# ---------- main ----------
def main(report, term_txt, out):
    with sync_playwright() as pw:
        sh = Shooter(pw)
        caps = {}
        def cap(text):
            if text not in caps: caps[text] = sh.shot(caption_html(text), WORK / f"cap{len(caps)}.png", transparent=True)
            return caps[text]

        # 1 title
        s = Scene("s1"); fade(s, sh.shot(TITLE, WORK / "title.png"), 7.0, 0.6, 0.4); s.close()

        # 2 terminal
        s = Scene("s2")
        states = list(terminal_states(Path(term_txt).read_text(encoding="utf-8")))
        cache = {}
        elapsed = 0.0
        for lines, secs in states:
            key = "\n".join(tail(lines))
            if key not in cache: cache[key] = sh.shot(terminal_html(tail(lines)), WORK / f"t{len(cache)}.png")
            joined = "\n".join(lines)
            if "[3/4]" not in joined: c = cap("One command. Public product data only, about 12 requests.")
            elif "[4/4]" not in joined: c = cap("Claude reviews attributes, categories and product texts")
            else: c = cap("Final labels, based on the article's rule of thumb")
            s.add(with_caption(cache[key], c), seconds=secs); elapsed += secs
        s.close()

        # 3 report walkthrough
        VW = 940
        page = sh.b.new_page(viewport={"width": VW, "height": 600}, device_scale_factor=W / VW)
        page.goto(Path(report).resolve().as_uri()); page.wait_for_timeout(300)
        marks = page.evaluate("""() => {
          const y = el => el ? el.getBoundingClientRect().top + window.scrollY : null;
          const dims = [...document.querySelectorAll('section.dim')];
          const find = t => dims.find(d => d.textContent.includes(t));
          return {top: 0, d1: y(dims[0]), d3: y(find('3. Category')), d5: y(find('5. Metadata')),
                  rw: y(find('Before and after')), nc: y(find('Not checkable')), h: document.body.scrollHeight};}""")
        page.screenshot(path=str(WORK / "report.jpg"), full_page=True, type="jpeg", quality=92)
        full = Image.open(WORK / "report.jpg").convert("RGBA"); scale = W / VW
        BAND = 96; VH = H - BAND  # report area above, caption band below
        maxy = full.height - VH
        def y(v): return max(0, min(maxy, int((v or 0) * scale) - 30))
        stops = [(0, 6.0, "Overall verdict and the five labels"),
                 (y(marks["d1"]), 4.5, "Every finding comes with real examples from the store"),
                 (y(marks["d3"]), 4.5, "Category design: what shoppers search for vs. how the store is organized"),
                 (y(marks["d5"]), 4.5, "Claude rates each product's text from 1 to 5"),
                 (y(marks["rw"]), 7.0, "Before and after: rewritten only from facts in the data"),
                 (y(marks["rw"]) + 560, 4.0, "Missing facts are listed for the brand, never guessed"),
                 (y(marks["nc"]), 4.0, "And what cannot be checked from outside")]
        def frame(yy, c=None):
            img = Image.new("RGBA", (W, H), (244, 245, 247, 255))
            img.paste(full.crop((0, yy, W, yy + VH)), (0, 0))
            return with_caption(img, c)
        s = Scene("s3"); prev = None; prev_c = None
        for target, hold, text in stops:
            target = min(target, maxy); c = cap(text)
            if prev is not None:
                n = round(1.1 * FPS)
                for i in range(n):
                    yy = int(prev + (target - prev) * ease(i / (n - 1)))
                    s.add(frame(yy), frames=1)
            s.add(frame(target, c), seconds=hold); prev = target
        s.close()

        # 4 end card
        s = Scene("s4"); fade(s, sh.shot(END, WORK / "end.png"), 6.0, 0.5, 0.8); s.close()
        sh.b.close()

    lst = WORK / "list.txt"; lst.write_text("".join(f"file '{n}.mp4'\n" for n in ["s1", "s2", "s3", "s4"]))
    tmp = Path(out).with_suffix(".tmp.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
                    "-movflags", "+faststart", str(tmp)], check=True)
    os.replace(tmp, out)

if __name__ == "__main__":
    main(*sys.argv[1:4])
