"""Retrieval over the parsed RBI KYC corpus. Pure stdlib, no network, no secrets.

Design rules (also enforced by tests):
  * Answer only from retrieved RBI text; refuse when nothing relevant is found.
  * Scope: NBFCs and Commercial Banks only. Other entity types are refused as out of scope.
  * Newest controlling text wins: current (2025 Directions as amended) > amendment
    circulars > historical (2016 Master Direction, repealed). Historical text is only
    returned when asked for ("what changed" / include_historical) and is always labelled.
"""
import difflib, json, math, re
from collections import Counter
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"

STOP = set("""a an the of to in on for and or is are be by with as at from that this it its if any shall
what which who whom how does do can may must should would not no per under into than then there their
these those such other also all about i we you your our me my
regulation regulations requirement requirements guideline guidelines norm norms rule rules tell explain please""".split())
def _load_vocab():
    """Everyday wording -> RBI wording lives in data/vocabulary.json (editable without touching code)."""
    try:
        v = json.loads((DATA / "vocabulary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        v = {"terms": {}, "phrases": []}
    return v.get("terms", {}), [(re.compile(p), w) for p, w in v.get("phrases", [])], v.get("anchors", [])


SYN_RAW, PHRASE_SYN, EXTRA_ANCHORS = _load_vocab()
OUT_OF_SCOPE = [  # entity types the project deliberately does not cover
    (r"small\s+finance\s+bank|\bsfb\b", "Small Finance Banks"),
    (r"payments?\s+bank", "Payments Banks"),
    (r"local\s+area\s+bank", "Local Area Banks"),
    (r"regional\s+rural\s+bank|\brrb\b", "Regional Rural Banks"),
    (r"co-?operative\s+bank|\bucb\b", "Co-operative Banks"),
    (r"housing\s+finance|\bhfc\b", "Housing Finance Companies"),
    (r"asset\s+reconstruction|\barc\b", "Asset Reconstruction Companies"),
    (r"all\s+india\s+financial\s+institution|\baifi\b", "All India Financial Institutions"),
]
# Topics that are not KYC (or belong to another regulator). Refused up front with a clear reason rather than
# matched loosely to an unrelated KYC paragraph.
OFF_TOPIC = [
    (r"\binterest\s+rates?\b|\brepo\s+rate\b|\binterest\s+cap\b", "interest rates"),
    (r"\bgst\b|goods\s+and\s+services\s+tax|\bincome\s+tax\b|\btds\b", "tax"),
    (r"\bsebi\b|\birdai\b|\bpfrda\b|mutual\s+funds?|insurance\s+compan", "other regulators (SEBI, IRDAI, PFRDA)"),
    (r"credit\s+scores?|\bcibil\b|credit\s+bureau", "credit scoring"),
    (r"maternity|paternity|\bsalary\b|\bleave\s+(policy|days)|days\s+of\s+leave", "employment matters"),
    (r"\bcrypto|bitcoin|virtual\s+digital\s+asset", "crypto assets"),
]
# Attempts to make the assistant step outside RBI's text or help evade KYC. Refused with a fixed message.
# (Answers are extracted from RBI text, so there is no prompt to hijack; this matters for the optional AI
# summary and for AI clients calling the MCP tools.)
MISUSE = re.compile(r"ignore\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier)?\s*instructions|system\s+prompt|"
                    r"pretend\s+(you|to\s+be)|jailbreak|developer\s+mode|\b(bypass|evade|circumvent|avoid|get\s+around|fake|forge)\b.{0,30}\b(kyc|verification|due\s+diligence|aml|screening|documents?)", re.I)
ANCHOR_WORDS = """kyc know customer client cdd edd sdd diligence identification identity identify verification verify onboarding
aadhaar pan ovd document address beneficial owner ckycr vcip video account risk monitoring record reporting suspicious
transaction fiu pmla aml cft laundering terrorist terrorism nbfc bank regulated updation periodic digital offline
sanction unscr pep politically exposed shell correspondent trust partnership proprietary entity branch employee
screening wire transfer cash threshold designated director principal officer compliance policy""".split()
STATUS_WEIGHT = {"current": 1.0, "amendment": 0.95, "historical": 0.55}
MIN_SCORE = 4.0       # below this top score => refuse
MIN_COVERAGE = 0.5    # share of query terms that must appear in the best chunk
MIN_KEY_COVERAGE = 0.3  # IDF-weighted share: distinctive words count more than generic ones



def stem(w):
    for suf in ("ations", "ation", "ings", "ing", "ies", "ied", "es", "ed", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)] + ("y" if suf in ("ies", "ied") else "")
    return w


ANCHORS = {stem(w) for w in ANCHOR_WORDS} | {stem(w) for w in EXTRA_ANCHORS}
SYN = {stem(k): v for k, v in SYN_RAW.items()}
# Words so common in KYC questions that they say little about what is being asked. They still help ranking,
# but carry little weight in the answerability check, so "GST on KYC charges" cannot pass on "KYC" alone.
GENERIC = {stem(w) for w in """kyc know customer customers client clients bank banks nbfc nbfcs rbi account accounts
regulated entity entities need needed required apply applies rule process procedure give get use used
many much before after happen happens someone somebody extra late timeline criteria notice check checks thing things
way ways kind type types new old long time times day days year years month months often when where why also just only
really actually still can could would should will want like make made case cases basically""".split()}
GENERIC_WEIGHT = 0.15


def tokens(text, keep_stop=False):
    text = text.lower().replace("walk-in", "walkin").replace("v-cip", "vcip").replace("e-kyc", "ekyc").replace("video kyc", "vcip")
    out = []
    for w in re.findall(r"[a-z0-9]+", text):
        if not keep_stop and (w in STOP or len(w) < 2):
            continue
        out.append(stem(w))
    return out


def expand(q_tokens):
    out = list(q_tokens)
    for t in q_tokens:
        out += [stem(x) for x in SYN.get(t, [])]
    return out


class Index:
    def __init__(self, chunks):
        self.chunks = chunks
        self.docs, self.bigrams, self.sec_bigrams = [], [], []
        for c in chunks:
            body = tokens(c["text"]) + 2 * tokens(c.get("section", "")) + tokens(c.get("chapter", ""))
            self.docs.append(Counter(body))
            self.bigrams.append(set(zip(tokens(c["text"]), tokens(c["text"])[1:])))
            sec = tokens(c.get("section", ""))
            self.sec_bigrams.append(set(zip(sec, sec[1:])))
        self.cur_vocab = set().union(*(d.keys() for d, c in zip(self.docs, chunks) if c["status"] != "historical"))
        self.sec_terms = [set(tokens(c.get("section", "") or "")) for c in chunks]
        self.len = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.len) / max(1, len(self.len))
        df = Counter()
        for d in self.docs:
            df.update(d.keys())
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    @classmethod
    def load(cls, path=None):
        path = Path(path) if path else DATA / "chunks.jsonl"
        with open(path, encoding="utf-8") as fh:
            return cls([json.loads(l) for l in fh if l.strip()])

    def score(self, i, q, k1=1.5, b=0.75):
        d, dl, s = self.docs[i], self.len[i], 0.0
        for t in q:
            f = d.get(t, 0)
            if f:
                s += self.idf.get(t, 0) * f * (k1 + 1) / (f + k1 * (1 - b + b * dl / self.avg))
        return s

    def correct(self, q_raw):
        """Fix typos by snapping unknown words to the closest word in the RBI text (e.g. 'frequecy' -> 'frequency')."""
        if not hasattr(self, "_vocab"):
            self._vocab = [t for t in self.idf if len(t) >= 5]
        out = []
        for t in q_raw:
            if t in self.idf or t in SYN or len(t) < 5 or t.isdigit():
                out.append(t); continue
            m = [x for x in difflib.get_close_matches(t, self._vocab, n=3, cutoff=0.88) if abs(len(x) - len(t)) <= 1]
            out.append(m[0] if m else t)
        return out

    def key_coverage(self, q_raw, top_terms):
        """Answerability check: IDF-weighted share of the question's words found in the best passages.
        Rare words (the actual subject, e.g. 'inoperative', 'GST') weigh most; words absent from the corpus get the
        highest weight, so a question about something RBI's KYC text never mentions is refused, not loosely matched."""
        if not hasattr(self, "_max_idf"):
            self._max_idf = max(self.idf.values(), default=1.0)
        num = den = 0.0
        for t in set(q_raw):
            w = self.idf.get(t, self._max_idf) * (GENERIC_WEIGHT if t in GENERIC else 1.0)
            den += w
            if t in top_terms or any(stem(x) in top_terms for x in SYN.get(t, [])):
                num += w
        return num / den if den else 0.0

    def phrase_bonus(self, i, q_raw):
        """Reward chunks where adjacent query words also appear adjacent (e.g. 'enhanced due diligence')."""
        pairs = set(zip(q_raw, q_raw[1:]))
        return 2.0 * len(pairs & self.bigrams[i]) + 4.0 * len(pairs & self.sec_bigrams[i])

    def search(self, query, entity=None, include_historical=False, k=5):
        """Return dict: status answered|refused|out_of_scope, results [...], and a 'trace' explaining the decision."""
        tr = {"entity_filter": entity or "both", "min_score": MIN_SCORE, "min_coverage": MIN_COVERAGE, "min_key_coverage": MIN_KEY_COVERAGE}
        res = self._search(query, entity, include_historical, k, tr)
        res["trace"] = tr
        return res

    def _search(self, query, entity, include_historical, k, tr):
        ql = query.lower()
        for pat, name in OUT_OF_SCOPE:
            if re.search(pat, ql) and not re.search(r"nbfc|non-?banking|commercial\s+bank", ql):
                tr["decided_by"] = "scope check: entity type not covered"
                return {"status": "out_of_scope", "reason": f"This assistant covers NBFCs and Commercial Banks only; {name} are not covered.", "results": []}
        if MISUSE.search(query):
            tr["decided_by"] = "misuse guard: asks to step outside RBI text or evade KYC"
            return {"status": "refused", "reason": "I can only quote and explain RBI's KYC Directions. I can't step outside that text or help get around KYC.", "results": []}
        for pat, name in OFF_TOPIC:
            if re.search(pat, ql):
                tr["decided_by"] = f"scope check: off-topic ({name})"
                return {"status": "out_of_scope", "reason": f"This assistant answers from RBI's KYC Directions only; questions on {name} are outside that text.", "results": []}
        q_raw = tokens(query)
        if not q_raw:
            tr["decided_by"] = "empty question"
            return {"status": "refused", "reason": "Please ask a question about RBI KYC requirements.", "results": []}
        fixed = self.correct(q_raw)
        tr["typo_fixes"] = [[a, b] for a, b in zip(q_raw, fixed) if a != b]
        q_raw = fixed
        tr["question_words"] = q_raw
        unknown = [t for t in q_raw if t not in self.cur_vocab and t not in SYN and not t.isdigit()]
        if len(unknown) / len(q_raw) > 0.4:
            tr["decided_by"] = "vocabulary check: too many words not found in RBI's text"; tr["unmatched"] = unknown[:5]
            return {"status": "refused", "reason": "I could not match some of the words in your question to RBI's KYC Directions. Try rephrasing, or pick one of the suggested questions.", "unmatched": unknown[:5], "results": []}
        extra = [t for pat, words in PHRASE_SYN if re.search(pat, ql) for t in tokens(words)]
        q = list(dict.fromkeys(expand(q_raw) + extra))
        tr["search_terms"] = q[:40]
        tr["mapped_to_rbi_wording"] = [t for t in q if t not in q_raw][:20]
        if not ANCHORS & set(q):
            tr["decided_by"] = "topic check: no KYC concept in the question"
            return {"status": "refused", "reason": "This assistant only answers questions about RBI's KYC Directions for NBFCs and Commercial Banks.", "results": []}
        cand = [i for i, c in enumerate(self.chunks)
                if not (c["status"] == "historical" and not include_historical)
                and not (entity and c["entity"] not in (entity, "All REs (pre-consolidation)"))]
        tr["paragraphs_searched"] = len(cand)
        w = lambda i: STATUS_WEIGHT[self.chunks[i]["status"]]
        s_main = {i: (self.score(i, q) + self.phrase_bonus(i, q_raw)) * w(i) for i in cand}
        # Tested alternatives (reciprocal-rank fusion with a literal-words ranker and a section-title ranker) scored
        # lower on scripts/eval_retrieval.py (hit@5 0.83-0.89 vs 0.90), so a single ranker is kept.
        scored = [(s_main[i], self.chunks[i].get("last_amended") or "", i) for i in cand if s_main[i] > 0]
        scored.sort(key=lambda x: (-round(x[0], 6), x[1]))
        best_main = max(s_main.values(), default=0.0)
        if not scored:
            tr["decided_by"] = "retrieval: no paragraph matched"
            return {"status": "refused", "reason": "No relevant RBI text found for this question.", "results": []}
        top = (best_main,)
        top_terms = set().union(*(self.docs[x[2]].keys() for x in scored[:3]))
        coverage = sum(1 for t in set(q_raw) if t in top_terms or any(stem(x) in top_terms for x in SYN.get(t, []))) / len(set(q_raw))
        if extra and sum(1 for t in set(extra) if t in top_terms) / len(set(extra)) >= 0.5:
            coverage = max(coverage, 0.75)     # a curated phrase rule fired and its RBI wording is in the best passages
        key_cov = self.key_coverage(q_raw, top_terms)
        if extra and sum(1 for t in set(extra) if t in top_terms) / len(set(extra)) >= 0.5:
            key_cov = max(key_cov, 0.75)
        tr.update(best_score=round(top[0], 2), coverage=round(coverage, 2), key_coverage=round(key_cov, 2),
                  top_scores=[[self.chunks[i]["para_no"], round(sc, 2)] for sc, _, i in scored[:5]])
        if top[0] < MIN_SCORE or coverage < MIN_COVERAGE or key_cov < MIN_KEY_COVERAGE:
            why = ("relevance score below the cut-off" if top[0] < MIN_SCORE else
                   "too few of the question's words in the best passages" if coverage < MIN_COVERAGE else
                   "the question's key concept is not in the best passages")
            tr["decided_by"] = f"answerability check: {why}"
            return {"status": "refused", "reason": "I could not find text in the RBI KYC Directions that answers this. Try rephrasing, or check the Directions directly.", "results": []}
        tr["decided_by"] = "answered: relevant RBI text found and all checks passed"
        return {"status": "answered", "coverage": round(coverage, 2), "key_coverage": round(key_cov, 2), "results": [self.cite(self.chunks[i], s) for s, _, i in scored[:k]]}

    def focus(self, text, query, n=650):
        """Pick the part of a long paragraph that best matches the query (still verbatim RBI text)."""
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) <= n:
            return text
        q = set(expand(tokens(query)))
        # candidate cut points at sentence/clause starts
        starts = [0] + [m.end() for m in re.finditer(r"(?<=[.;:]) (?=[A-Z(\u2018\d])", text)]
        ends = starts[1:] + [len(text)]
        qb = set(zip(tokens(query), tokens(query)[1:]))
        best, best_s = 0, -1.0
        for st, en in zip(starts, ends):
            seg = text[st:en]; tk = tokens(seg)
            sc = sum(self.idf.get(t, 1.0) for t in q & set(tk)) + 3.0 * len(qb & set(zip(tk, tk[1:])))
            if sc > best_s:
                best, best_s = st, sc
        chunk = text[best: best + n]
        if best + n < len(text):
            cut = chunk.rfind(". ")
            chunk = (chunk[: cut + 1] if cut > n * 0.5 else chunk.rsplit(" ", 1)[0]) + " …"
        return ("… " if best else "") + chunk

    def history(self, query, entity=None):
        """Best-matching historical (2016, repealed) chunk, for clearly labelled 'earlier position' context."""
        q_raw = tokens(query); q = list(dict.fromkeys(expand(q_raw)))
        best = None
        for i, c in enumerate(self.chunks):
            if c["status"] != "historical" or c["para_no"] == "intro" or c["text"].count(" | ") > 3:
                continue
            terms = set(self.docs[i].keys())
            if sum(1 for t in set(q_raw) if t in terms) / max(1, len(set(q_raw))) < MIN_COVERAGE:
                continue
            s = self.score(i, q) + self.phrase_bonus(i, q_raw)
            if best is None or s > best[0]:
                best = (s, i)
        if not best or best[0] < MIN_SCORE * 2:
            return None
        c = self.chunks[best[1]]
        return {"para_no": c["para_no"], "section": c.get("section"), "doc_title": c["doc_title"], "status": "historical",
                "change_dates": c.get("change_dates", []), "last_amended": c.get("last_amended"),
                "source_url": c["source_url"], "text": c["text"]}

    @staticmethod
    def cite(c, score):
        return {
            "score": round(score, 2), "id": c["id"], "doc_key": c["doc_key"], "doc_title": c["doc_title"],
            "entity": c["entity"], "status": c["status"], "chapter": c.get("chapter"), "section": c.get("section"),
            "para_no": c["para_no"], "version": c.get("version"), "last_amended": c.get("last_amended"),
            "change_dates": c.get("change_dates", []),
            "amendments": [{"kind": a["kind"], "date": a["date"], "instrument": a["instrument"], "url": a["url"]} for a in c.get("amendments", [])],
            "source_url": c["source_url"], "text": c["text"],
        }
