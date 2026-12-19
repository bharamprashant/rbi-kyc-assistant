#!/usr/bin/env python3
"""Check the official RBI pages for changes; write new snapshots; never publish anything itself.

Run by the scheduled GitHub Action, which opens a pull request. A human reviews and merges the PR
(that merge is the only thing that redeploys the site). Exit codes: 0 no change, 10 changed, 2 fetch failure.
Safety: a response is only accepted if it looks like the real RBI page (size and markers); block pages,
captchas or HTML error pages are rejected so a bad fetch can never overwrite good data.
Two further guards (added after 30 Nov 2026, when RBI briefly served a title-and-PDF-link stub page
that passed the size check): the visible text must not shrink by more than half, and after parsing,
no document may lose more than a quarter of its paragraphs. Either case is treated as a failed fetch:
old files are restored and nothing is proposed.
Stdlib only.
"""
import hashlib, html, json, re, subprocess, sys, urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UA = "rbi-kyc-assistant-refresh/0.1 (+https://github.com/bharamprashant/rbi-kyc-assistant)"
MARKERS = ("Official Website of Reserve Bank of India", "Reserve Bank of India")


def fingerprint(page):
    """Hash of the visible content only, so dynamic page furniture does not cause false changes."""
    start = page.find("In order to prevent")
    end = page.rfind("lblGetLastUpdateDate")
    body = page[start if start > 0 else 0: end if end > 0 else len(page)]
    body = re.sub(r"<script.*?</script>|<style.*?</style>", "", body, flags=re.S)
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", body)))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def visible_text(page):
    page = re.sub(r"<script.*?</script>|<style.*?</style>|<input[^>]*>", "", page, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page))).strip()


MIN_TEXT_RATIO = 0.5    # new visible text must be at least half the old
MIN_CHUNK_RATIO = 0.75  # each document must keep at least 3/4 of its paragraphs


def chunk_counts():
    f = ROOT / "data" / "chunks.jsonl"
    counts = {}
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                k = json.loads(line)["doc_key"]
                counts[k] = counts.get(k, 0) + 1
    return counts


def shrunk(before, after):
    """Documents whose paragraph count fell below MIN_CHUNK_RATIO of what it was."""
    return [f"{k}: {n} -> {after.get(k, 0)} paragraphs" for k, n in before.items()
            if n >= 4 and after.get(k, 0) < n * MIN_CHUNK_RATIO]


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", errors="replace")


def tracked_outputs():
    return [str(p.relative_to(ROOT)) for p in (ROOT / "data").glob("*") if p.is_file()]


def main():
    pages = json.loads((ROOT / "sources_pages.json").read_text())
    changed, failed = [], []
    for p in pages:
        dest = ROOT / "raw_html" / p["file"]
        try:
            new = fetch(p["url"])
        except Exception as e:
            failed.append((p["file"], str(e)[:100])); continue
        if len(new) < 50_000 or not any(m in new for m in MARKERS) or "captcha" in new.lower()[:5000]:
            failed.append((p["file"], "response does not look like the RBI page")); continue
        old = dest.read_text(encoding="utf-8") if dest.exists() else ""
        if old and fingerprint(old) == fingerprint(new):
            continue
        if old and len(visible_text(new)) < MIN_TEXT_RATIO * len(visible_text(old)):
            failed.append((p["file"], f"page text shrank from {len(visible_text(old))} to {len(visible_text(new))} characters; "
                                      "probably a stub or partial page, kept the old snapshot")); continue
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        dest.write_text(f"<!-- source: {p['url'].rsplit('/', 1)[-1]} saved {stamp} -->\n{new}", encoding="utf-8")
        changed.append(p["file"])
    print(f"checked {len(pages)} pages: {len(changed)} changed, {len(failed)} failed, {len(pages) - len(changed) - len(failed)} unchanged")
    for f, why in failed:
        print(f"FAILED {f}: {why}", file=sys.stderr)
    if changed:
        before = chunk_counts()
        backup = {f: (ROOT / f).read_bytes() for f in tracked_outputs()}
        for s in ("parse_directions.py", "build_changelog.py", "build_faqs.py", "eval_report.py"):
            subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / s)], check=True)
        lost = shrunk(before, chunk_counts())
        if lost:
            for f, data in backup.items():
                (ROOT / f).write_bytes(data)
            subprocess.run(["git", "-C", str(ROOT), "checkout", "--", "raw_html"], check=False)
            for why in lost:
                print(f"FAILED parse guard: {why}; restored previous data", file=sys.stderr)
            return 2
        print("CHANGED: " + ", ".join(changed))
    if failed and not changed:
        return 2
    return 10 if changed else 0


if __name__ == "__main__":
    sys.exit(main())
