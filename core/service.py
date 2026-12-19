"""Shared, testable request logic for the serverless endpoints (moved from api/ so the runtime can always import it) (no framework, stdlib only).

Security properties implemented here (see SECURITY.md):
  * strict input validation: method, content type, body size, length, control chars, whitelists
  * per-client and global rate limits (in-memory, best effort per serverless instance)
  * no secrets here; the optional LLM key is read from the environment inside core/llm.py only
  * no query text or client IP is logged
  * responses never echo raw user input; clients must render with textContent
"""
import json, os, re, time
from collections import defaultdict, deque

from core.search import Index
from core import changes as changes_mod
from core import llm

MAX_BODY = 2048
MAX_QUERY = 400
ENTITIES = {"nbfc": "NBFC", "commercial_banks": "Commercial Banks"}
PER_MIN = int(os.environ.get("KYC_RATE_PER_MIN", "12"))
PER_DAY = int(os.environ.get("KYC_RATE_PER_DAY", "150"))
GLOBAL_DAY = int(os.environ.get("KYC_RATE_GLOBAL_DAY", "3000"))
DISCLAIMER = ("Information from RBI's published Directions, not legal advice. Always check the linked RBI source "
              "and your regulated entity's compliance team before acting.")

_INDEX = None
_hits = defaultdict(deque)
_global = {"day": None, "n": 0}


def index():
    global _INDEX
    if _INDEX is None:
        _INDEX = Index.load()
    return _INDEX


def reset_limits():
    _hits.clear(); _global.update(day=None, n=0)


def rate_limited(client, now=None):
    """True if the request must be rejected. Sliding minute window + daily caps."""
    now = now or time.time()
    day = int(now // 86400)
    if _global["day"] != day:
        _global.update(day=day, n=0)
    if _global["n"] >= GLOBAL_DAY:
        return True
    q = _hits[client]
    while q and now - q[0] > 86400:
        q.popleft()
    if len(q) >= PER_DAY or sum(1 for t in q if now - t <= 60) >= PER_MIN:
        return True
    q.append(now); _global["n"] += 1
    if len(_hits) > 5000:                       # bound memory
        for k in list(_hits)[:1000]:
            _hits.pop(k, None)
    return False


def client_id(headers):
    xff = headers.get("x-forwarded-for", "")
    return (xff.split(",")[-1].strip() or headers.get("x-real-ip", "") or "unknown")[:64]


def _resp(status, payload, extra=None):
    h = {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    h.update(extra or {})
    return status, h, json.dumps(payload, ensure_ascii=False).encode("utf-8")


def handle_ask(method, headers, body, now=None):
    headers = {k.lower(): v for k, v in headers.items()}
    if method != "POST":
        return _resp(405, {"error": "Use POST."}, {"Allow": "POST"})
    if "application/json" not in headers.get("content-type", ""):
        return _resp(415, {"error": "Content-Type must be application/json."})
    if len(body) > MAX_BODY:
        return _resp(413, {"error": "Request too large."})
    if rate_limited(client_id(headers), now):
        return _resp(429, {"error": "Too many requests. Please try again later."}, {"Retry-After": "60"})
    try:
        data = json.loads(body.decode("utf-8"))
        q = data["question"]; ent = data.get("entity") or None; hist = data.get("include_historical", False)
    except (ValueError, KeyError, TypeError, UnicodeDecodeError, AttributeError):
        return _resp(400, {"error": "Body must be JSON with a 'question' string."})
    if not isinstance(q, str) or not isinstance(hist, bool) or (ent is not None and ent not in ENTITIES):
        return _resp(400, {"error": "Invalid field types or entity."})
    q = re.sub(r"[\x00-\x1f\x7f]", " ", q).strip()
    if not q or len(q) > MAX_QUERY:
        return _resp(400, {"error": f"Question must be 1-{MAX_QUERY} characters."})
    res = index().search(q, entity=ENTITIES.get(ent), include_historical=hist)
    res["disclaimer"] = DISCLAIMER
    res["answer"] = summarise(res, q)
    if res["status"] == "answered":
        res["detail"] = build_detail(res, q, ENTITIES.get(ent))
        res["clarify"] = clarification(q)
    elif res["status"] == "refused":
        res["suggestions"] = suggest(q)
    if res["status"] == "answered":
        gen = llm.summarise(q, res["results"])
        if gen:
            res["summary"] = gen; res["summary_is_ai_generated"] = True
    return _resp(200, res)


def summarise(res, query=None):
    """Extractive answer: the part of the top RBI passage that best matches the question (verbatim, trimmed at a
    sentence boundary). No generated text. Long definition paragraphs no longer show their opening lines instead."""
    if res["status"] != "answered":
        return res.get("reason", "")
    top = res["results"][0]
    text = re.sub(r"\s+", " ", top["text"]).strip()
    if query and len(text) > 700:
        return f"RBI says ({top['doc_title']}, paragraph {top['para_no']}): {index().focus(text, query, 700)}"
    if len(text) > 700:
        cut = text[:700]; cut = cut[: max(cut.rfind(". "), 400) + 1]; text = cut + " …"
    return f"RBI says ({top['doc_title']}, paragraph {top['para_no']}): {text}"


INTENTS = [  # what the user is trying to find out (rule based, deterministic)
    ("change", r"what\s+(has\s+)?changed|amend|new(est)?|latest|updated?\b.*(rule|direction)|inserted|substituted|repeal"),
    ("figure", r"how\s+(much|many|long|often|old)|threshold|limit|percent|percentage|timeline|within\s+(how|what)|frequency|period|deadline|years?\b|days?\b|lakh|amount|cap\b"),
    ("documents", r"documents?|proof|\bovd\b|certificate|papers"),
    ("definition", r"what\s+is|what\s+are|who\s+is|meaning|define|definition|explain"),
    ("procedure", r"how\s+(to|do|can|should)|process|steps?|procedure|carried\s+out|onboard"),
    ("applicability", r"\b(can|may|must|should|allowed|permitted|mandatory|required|need)\b"),
]
CUSTOMER_TYPES = r"individual|person|proprietor|sole|company|compan|partnership|firm|llp|trust|association|society|body\s+of|legal\s+entit|ngo|huf|minor|nri|non-?resident|foreign"
CLARIFY = [  # (trigger, skip-if, prompt, options)
    (r"documents?\s+(are\s+)?(required|needed|necessary)|which\s+documents|what\s+documents|kyc\s+documents", CUSTOMER_TYPES,
     "The documents depend on who the customer is. Which one do you mean?",
     [("Individual", "What documents are required for an individual customer?"), ("Sole proprietorship", "What documents are needed for a sole proprietorship?"),
      ("Company", "What documents are needed for a company customer?"), ("Partnership firm", "What KYC applies to a partnership firm?"),
      ("Trust / association", "What documents are needed for a trust or association?")]),
    (r"beneficial\s+owner|\bubo\b|ultimate\s+owner", CUSTOMER_TYPES,
     "The test differs by type of customer. Which one do you mean?",
     [("Company", "Who is the beneficial owner of a company?"), ("Partnership firm", "What is the beneficial ownership threshold for a partnership firm?"),
      ("Trust", "How is the beneficial owner of a trust identified?")]),
]


def classify_intent(q):
    ql = q.lower()
    for name, pat in INTENTS:
        if re.search(pat, ql):
            return name
    return "general"


def clarification(q):
    ql = q.lower()
    for trig, skip, prompt, opts in CLARIFY:
        if re.search(trig, ql) and not re.search(skip, ql):
            return {"prompt": prompt, "options": [{"label": l, "question": qq} for l, qq in opts]}
    return None


_FAQQ = None


def suggest(q, n=3):
    """'Did you mean' help when nothing answers the question: nearest verified FAQ questions."""
    global _FAQQ
    from pathlib import Path
    from core.search import tokens as tok, expand, stem
    if _FAQQ is None:
        d = json.loads((Path(__file__).resolve().parent.parent / "data" / "faqs.json").read_text(encoding="utf-8"))
        _FAQQ = [(it["q"], set(tok(it["q"]))) for t in d["topics"] for it in t["items"]]
    ix = index()
    qt = set(expand(ix.correct(tok(q))))
    scored = sorted(((sum(ix.idf.get(t, 0) for t in qt & ts) / (1 + 0.1 * len(ts)), fq) for fq, ts in _FAQQ), reverse=True)
    return [fq for sc, fq in scored[:n] if sc >= 2.5]


def _trim(text, n):
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= n:
        return text
    cut = text[:n]
    return cut[: max(cut.rfind(". "), int(n * 0.6)) + 1] + " …"


def build_detail(res, query, entity_name):
    """Structured, fully extractive detail: key passages with references + what changed. No generated text."""
    seen, points = set(), []
    for r in res["results"]:
        if r["status"] == "historical":
            continue
        key = (r["doc_key"], r["para_no"])
        if key in seen:
            continue
        seen.add(key)
        points.append({"reference": f"{r['doc_title']}, paragraph {r['para_no']}" + (f" ({r['section']})" if r.get("section") else ""),
                       "entity": r["entity"], "text": index().focus(r["text"], query, 650), "last_amended": r.get("last_amended"),
                       "version": r.get("version"), "source_url": r["source_url"], "id": r["id"]})
        if len(points) == 3:
            break
    cited = {(r["doc_key"], r["para_no"]) for r in res["results"][:5] if r["status"] != "historical"}
    changed, seen_a = [], set()
    for r in res["results"][:5]:
        for a in r.get("amendments", []):
            k = (r["doc_key"], r["para_no"], a["date"], a["kind"])
            if k not in seen_a:
                seen_a.add(k)
                changed.append({"paragraph": r["para_no"], "kind": a["kind"], "date": a["date"], "instrument": a["instrument"], "url": a["url"]})
        am_date = r.get("last_amended") or (re.search(r"\d{4}-\d{2}-\d{2}", r["doc_key"]) or [None])[0]
        if r["status"] == "amendment" and am_date:
            k = (r["doc_key"], r["para_no"], am_date, "circular")
            if k not in seen_a:
                seen_a.add(k)
                changed.append({"paragraph": r["para_no"], "kind": "Amendment circular", "date": am_date,
                                "instrument": r["doc_title"], "url": r["source_url"]})
    changed.sort(key=lambda x: x["date"] or "", reverse=True)
    versions = sorted({r["version"] for r in res["results"][:5] if r.get("version") and r["status"] != "historical"})
    hist = index().history(query, entity_name)
    earlier = None
    if hist:
        earlier = {"note": "Earlier position (2016 Master Direction, repealed on 28 Nov 2025 – historical context only; the 2025 Directions control).",
                   "reference": f"{hist['doc_title']}, paragraph {hist['para_no']}",
                   "amended_on": hist["change_dates"], "text": index().focus(hist["text"], query, 450), "source_url": hist["source_url"]}
    return {"intent": classify_intent(query), "key_points": points, "what_changed": changed,
            "what_changed_note": ("Amendments recorded by RBI on the cited paragraphs." if changed else
                                  "No amendment is recorded by RBI on the cited paragraphs in the version checked" + (f" ({'; '.join(versions)})." if versions else ".")),
            "earlier_position": earlier}


def handle_changes(method, headers, query_string):
    if method != "GET":
        return _resp(405, {"error": "Use GET."}, {"Allow": "GET"})
    headers = {k.lower(): v for k, v in headers.items()}
    if rate_limited(client_id(headers)):
        return _resp(429, {"error": "Too many requests. Please try again later."}, {"Retry-After": "60"})
    from urllib.parse import parse_qs
    qs = parse_qs(query_string or "", max_num_fields=5)
    ent = (qs.get("entity") or [None])[0]; since = (qs.get("since") or [None])[0]
    hist = (qs.get("include_historical") or ["false"])[0] == "true"
    if ent is not None and ent not in ENTITIES:
        return _resp(400, {"error": "Invalid entity."})
    if since is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", since):
        return _resp(400, {"error": "since must be YYYY-MM-DD."})
    return _resp(200, {"changes": changes_mod.timeline(ENTITIES.get(ent), since, hist), "disclaimer": DISCLAIMER})


_FAQS = None


def handle_faqs(method, headers):
    """Read-only list of verified quick questions (built by scripts/build_faqs.py)."""
    global _FAQS
    if method != "GET":
        return _resp(405, {"error": "Use GET."}, {"Allow": "GET"})
    headers = {k.lower(): v for k, v in headers.items()}
    if rate_limited(client_id(headers)):
        return _resp(429, {"error": "Too many requests. Please try again later."}, {"Retry-After": "60"})
    if _FAQS is None:
        from pathlib import Path
        _FAQS = json.loads((Path(__file__).resolve().parent.parent / "data" / "faqs.json").read_text(encoding="utf-8"))
    return _resp(200, _FAQS)


_STATS = None


def handle_stats(method, headers):
    """Read-only evaluation numbers and corpus versions for the 'How it works' page (data/eval_report.json)."""
    global _STATS
    if method != "GET":
        return _resp(405, {"error": "Use GET."}, {"Allow": "GET"})
    headers = {k.lower(): v for k, v in headers.items()}
    if rate_limited(client_id(headers)):
        return _resp(429, {"error": "Too many requests. Please try again later."}, {"Retry-After": "60"})
    if _STATS is None:
        from pathlib import Path
        d = Path(__file__).resolve().parent.parent / "data"
        rep = json.loads((d / "eval_report.json").read_text(encoding="utf-8"))
        vers = json.loads((d / "versions.json").read_text(encoding="utf-8"))
        rep["documents"] = [{"title": v["title"], "status": v["status"], "version": v.get("version"),
                             "snapshot_saved_at": v.get("snapshot_saved_at"), "source_url": v.get("source_url"),
                             "chunks": v.get("chunks")} for v in vers]
        rep["llm_summary_enabled"] = llm.enabled()
        _STATS = rep
    return _resp(200, _STATS)


def handle_feedback(method, headers, body, opener=None):
    """POST /api/feedback. Same-origin only; nothing about the user is stored except what they typed."""
    from core import feedback
    headers = {k.lower(): v for k, v in headers.items()}
    if method != "POST":
        return _resp(405, {"error": "Use POST."}, {"Allow": "POST"})
    if "application/json" not in headers.get("content-type", ""):
        return _resp(415, {"error": "Content-Type must be application/json."})
    origin, host = headers.get("origin", ""), headers.get("host", "")
    if not origin or re.sub(r"^https?://", "", origin) != host:
        return _resp(403, {"error": "Cross-site requests are not allowed."})
    if len(body) > feedback.MAX_BODY:
        return _resp(413, {"error": "Request too large."})
    if feedback.limited(client_id(headers)):
        return _resp(429, {"error": "Too many feedback messages. Please try again later."}, {"Retry-After": "600"})
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return _resp(400, {"error": "Body must be JSON."})
    payload, err = feedback.validate(data)
    if err:
        return _resp(400, {"error": err})
    status, out = feedback.submit(payload, **({"opener": opener} if opener else {}))
    return _resp(status, out)
