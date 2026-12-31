# RBI KYC Assistant (NBFCs and Commercial Banks)

A free, public Q&A tool over RBI's KYC Directions for the lending industry. It answers **what RBI says**, **what changed**, and **where to find it**, always with the paragraph, version and a link to the official RBI page. Scope is deliberately limited to **NBFCs** and **Commercial Banks**. Not legal advice; not affiliated with RBI.

## Why this exists
Lending teams keep asking the same questions: what does RBI say, has it changed, and does it apply to NBFCs or banks? The answers sit across a Master Direction, a repealed 2016 version, new 2025 Directions and amendment circulars, and general AI chat can state a wrong rule with full confidence. This tool answers only from the official text, cites the paragraph, shows what changed, and refuses when it has no evidence. Full story: [docs/HOW_IT_WAS_BUILT.md](docs/HOW_IT_WAS_BUILT.md) (problem, design decisions, architecture, evaluation, limits). Live explainer: [rbi-kyc-assistant.vercel.app/how-it-works](https://rbi-kyc-assistant.vercel.app/how-it-works).

**At a glance (Dec 2026):** retrieval-augmented, extractive answers (no generated text by default) · answerability check that refuses instead of loosely matching · every answer shows *how it was found* · evaluated on both sides (95.4% hit@5 on 325 paraphrased questions; held-out 38/40 real questions answered, 32/40 trick questions refused) · **MCP server** so AI assistants can use it as a tool · weekly RBI refresh that only goes live after human review.

## How it works
1. `raw_html/` holds saved copies of the official RBI pages (the evidence).
2. `scripts/parse_directions.py` turns them into numbered paragraphs (`data/chunks.jsonl`), reading RBI's own footnotes and, for the 2016 page, its **colour legend** (each colour = an "Updated as on" date) so every paragraph knows which circular last changed it. `data/changes.jsonl` lists every change; `data/CHANGELOG.md` is the readable version.
3. `core/search.py` finds the best-matching RBI paragraphs (keyword ranking). The newest controlling text wins: current 2025 Directions as amended > amendment circulars > the repealed 2016 Master Direction (only on request, always labelled historical). If nothing relevant is found it says so.
4. `api/` + `public/` serve it on Vercel (free plan). Optional AI summary is off by default.
5. `.github/workflows/refresh.yml` checks the RBI pages weekly and opens a pull request if anything changed. A human reviews and merges; merging redeploys.

## Document set (current)
| Document | Entity | Version on saved page |
|---|---|---|
| RBI (NBFC - KYC) Directions, 2025 (+29 Dec 2025 amendment) | NBFC | 29 Dec 2025 |
| RBI (Commercial Banks - KYC) Directions, 2025 (+29 Dec 2025, 18 Sep 2026, 1 Oct 2026 and 27 Nov 2026 changes; the last adds the highly suspicious account / debit hold SOP, paras 5, 50, 68) | Commercial Banks | 27 Nov 2026 |
| Master Direction - KYC, 2016 (repealed by para 73 / para 80 of the 2025 Directions, circular DOR.RRC.REC.302/33-01-010/2025-26, 28 Nov 2025) | history only | colour-coded to 14 Aug 2025 |

Details of what is and is not captured are in `sources_manifest.csv` (evidence level per row). Not yet captured: PDF-only annexes, the 14 Aug 2025 circular text, FAQs.

## Run locally
```
python3 -I -m unittest discover -s tests -v     # 87 tests
python3 -I scripts/dev_server.py                # whole site + MCP on http://127.0.0.1:8765
python3 -I scripts/eval_report.py               # recompute the published evaluation numbers
python3 -I scripts/parse_directions.py          # rebuild data/ from raw_html/
python3 -I scripts/build_changelog.py
```
Deploy: import the repo in Vercel (no build step). See `SECURITY.md` for settings to enable and `.env.example` for optional variables.


## Questions, detailed answers and FAQs
- `data/question_bank.json`: 86 curated questions, written in our own words from topics in public KYC FAQs (RBI's FAQs of 9 Jun 2025 and lender/bank FAQ pages). Tests require every one to be answered for both NBFCs and Commercial Banks.
- Answers are extractive, never generated: key RBI passages with paragraph references, a **What changed** block (RBI footnotes and amendment circulars on the cited paragraphs), and an **Earlier position** block from the repealed 2016 Direction, clearly labelled historical.
- `scripts/build_faqs.py` writes `data/faqs.json` (verified questions plus auto-generated "What changed" questions from the change registry). `scripts/refresh.py` re-runs it whenever RBI text changes, so the suggestions follow the data. User queries are never logged or used.

## How questions are understood (retrieval v2)
Researched practice for regulatory RAG (hybrid search, query rewriting/expansion for vocabulary mismatch, intent detection, clarification, abstaining when evidence is missing, evaluation with recall@k) and applied the parts that fit a free, no-training, no-secrets setup:
- `data/vocabulary.json`: everyday words and phrases mapped to RBI's wording (selfie -> live photograph, co-borrower -> joint account, NGO -> trust/association ...). Edit this file, not code.
- Typo correction against the RBI text, single BM25 ranker with phrase and section-title bonuses, refusal when key words are not in the Directions.
- Intent label, clarifying options for broad questions (e.g. documents without customer type), and "did you mean" suggestions when nothing answers.
- `scripts/eval_retrieval.py` + `data/eval_paraphrases.json`: 325 differently worded questions; CI fails if quality drops. Result: hit@5 0.80 -> 0.95 (casual wording 0.74 -> 0.92). Reciprocal-rank fusion with extra rankers was tested and scored lower, so it is not used.

## Feedback loop
Every answer has "Was this answer right?". A thumbs-down opens a short note box; it creates an issue in a private feedback repo (`FEEDBACK_REPO`). Triage: add the question and the RBI facts a correct answer needs to `data/eval_paraphrases.json`, fix `data/vocabulary.json` or ranking, and the CI evaluation keeps it fixed.


## Answerability and guardrails (Dec 2026)
Measuring only "do real questions find the right text" hid the other failure: 15 of 31 trick questions (GST on KYC charges, crypto, "inoperative accounts" for NBFCs, prompt injection) got an unrelated RBI paragraph presented as the answer. Fixes, in `core/search.py`:
- **Key-concept coverage:** the share of the question's words found in the best passages, weighted by how distinctive each word is (IDF); generic words like "KYC" or "account" count little. Below 0.3 the assistant refuses.
- **Scope checks:** other regulators, tax, interest rates, credit scoring, crypto and out-of-scope entity types are refused with a reason.
- **Misuse guard:** "ignore your instructions", "pretend…", "how to bypass KYC" are refused.
- **Trace:** every response carries `trace` (words understood, typo fixes, mapping to RBI wording, scores against each threshold, the deciding check), shown in the UI as "How this answer was found".
Evaluation (`data/eval_report.json`, regenerated by `scripts/eval_report.py`, checked by a test): tuning set 31/31 refused (optimistic: tuned on it); held-out set written afterwards and scored once: 32/40 refused (was 26/40), 38/40 answered (unchanged); hit@5 0.948 -> 0.954. Remaining misses are general banking questions ("how do I apply for a home loan") that share words with KYC text; semantic retrieval or a reranker is the next step.

## MCP server
`POST /mcp` speaks the Model Context Protocol, so Claude, ChatGPT or an IDE agent can use this corpus as a read-only tool: `search_kyc_directions`, `get_paragraph`, `list_recent_changes`, `list_sources`. Same retrieval and guardrails as the website; refusals tell the model not to answer from memory. Details and how to connect: [docs/MCP.md](docs/MCP.md).

## Demo links
`/?q=<question>&entity=nbfc|commercial_banks` asks straight away. Ready-made ones are on the How it works page.

## Author

Built by Prashant Bharam, product and program manager in regulated fintech. Portfolio, case studies and writing: [prashantbharam.com](https://prashantbharam.com) · [LinkedIn](https://www.linkedin.com/in/prashant-bharam)
