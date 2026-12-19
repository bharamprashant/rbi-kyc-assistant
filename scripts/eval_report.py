#!/usr/bin/env python3
"""Write data/eval_report.json: the numbers shown on the 'How it works' page, computed from the eval sets.
Both sides of the trade-off are measured:
  * answer quality  - do real questions retrieve the RBI text a correct answer needs? (hit@5, MRR@5)
  * refusal quality - are questions RBI's KYC text cannot answer refused instead of loosely matched?
A test (tests/test_eval_report.py) recomputes everything, so the published numbers cannot drift from the code.
Usage: eval_report.py [--check]"""
import json, sys
from datetime import date
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "scripts"))
from core.search import Index  # noqa: E402
import eval_retrieval  # noqa: E402

BOTH = ("NBFC", "Commercial Banks")


def compute(ix=None):
    ix = ix or Index.load()
    ret = eval_retrieval.evaluate(ix)
    tune = json.loads((ROOT / "data" / "eval_refusals.json").read_text(encoding="utf-8"))["questions"]
    cases = [(t["q"], e) for t in tune for e in t.get("entities", BOTH)]
    tune_ok = sum(ix.search(q, entity=e)["status"] != "answered" for q, e in cases)
    held = json.loads((ROOT / "data" / "eval_heldout.json").read_text(encoding="utf-8"))
    hr = [(q, e) for q in held["should_refuse"] for e in BOTH]
    ha = [(q, e) for q in held["should_answer"] for e in BOTH]
    hr_miss = [f"{q} ({e})" for q, e in hr if ix.search(q, entity=e)["status"] == "answered"]
    ha_miss = [f"{q} ({e})" for q, e in ha if ix.search(q, entity=e)["status"] != "answered"]
    bank = json.loads((ROOT / "data" / "question_bank.json").read_text(encoding="utf-8"))
    bank_ok = sum(ix.search(q, entity=e)["status"] == "answered" for _, q in bank for e in BOTH)
    counts = {}
    for c in ix.chunks:
        counts[c["doc_key"]] = counts.get(c["doc_key"], 0) + 1
    return {
        "retrieval": {"questions": ret["n"], "hit_at_5": round(ret["hit"], 3), "mrr_at_5": round(ret["mrr"], 3),
                      "by_style": {k: round(v, 3) for k, v in ret["by_style"].items() if v is not None}},
        "question_bank": {"answered": bank_ok, "total": len(bank) * 2},
        "refusal_tuning_set": {"refused": tune_ok, "total": len(cases),
                               "note": "The refusal check was tuned on this set, so this number is optimistic."},
        "heldout": {"refused": len(hr) - len(hr_miss), "refuse_total": len(hr),
                    "answered": len(ha) - len(ha_miss), "answer_total": len(ha),
                    "wrongly_answered": hr_miss, "wrongly_refused": ha_miss,
                    "note": "Written after tuning and scored once. Written by the project owner, so not independent."},
        "before_after": {"note": "Same data (27 Nov 2026 RBI text), old refusal check vs new (Dec 2026).",
                         "heldout_refused": [26, 32], "heldout_answered": [38, 38], "tuning_refused": [16, 31]},
        "corpus": {"paragraph_chunks": len(ix.chunks), "by_document": counts},
    }


def main():
    rep = compute()
    out = ROOT / "data" / "eval_report.json"
    if "--check" in sys.argv:
        old = json.loads(out.read_text(encoding="utf-8")); old.pop("generated", None)
        sys.exit(0 if old == rep else 1)
    rep = {"generated": date.today().isoformat(), **rep}
    out.write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: rep[k] for k in ("retrieval", "refusal_tuning_set")}, indent=1))
    print("heldout:", {k: rep["heldout"][k] for k in ("refused", "refuse_total", "answered", "answer_total")})


if __name__ == "__main__":
    main()
