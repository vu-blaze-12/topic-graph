# Topic Graph

Source-linked negotiation preparation. The tool turns the case documents into a topic graph: verbatim statements sorted by topic, party and type (fact, norm, position), with the relations between the two parties and a link to each source passage.

By Leander Lauenburg and Viraj Singh, for the Harvard course CS 2822R (Fall 2026). Leander wrote most of the code. Viraj added the No topic group, k-means and HDBSCAN clustering, the LLM sentence splitter, the party filter, the clustering explanation, the background review, and the links from evidence to party statements.

This is a code-only copy of the team's private repo. The course's simulation documents, the runs made from them, the proposals and the frontend test that used a course case are left out.

## Where to find what

The pipeline runs these steps in order (`backend/tg/pipeline.py`). New cases use the relations-first mode.

| Step | Model or code | Where |
|---|---|---|
| Read files. Word tables become one paragraph per row. | code | `tg/readers.py` |
| Split paragraphs into statements, verbatim. | model, boundaries only | `tg/ingest.py`, `prompts/split_v1.txt`, `split_v2.txt` |
| Select the statements that state a fact, norm or position. | model | `tg/extract.py`, `prompts/extract_v1.txt` |
| Type, speaker and the party whose view it is. | model | `tg/classify.py`, `prompts/type_attr_v1.txt` |
| Give each statement a short subject. | model | `tg/describe.py`, `prompts/describe_v1.txt` |
| Pair A and B statements (5 nearest each way). | code | `tg/links.py` |
| Read the whole case and propose more A-B pairs, up to `propose_pairs`. Code keeps only known A and B statement IDs. | model | `tg/links.py`, `prompts/propose_v1.txt` |
| Label each pair three times and keep the majority. | model | `tg/links.py`, `prompts/pair_v2.txt` |
| Cluster the party statements, pick the setting, move linked statements, send unlinked outliers to no topic, attach evidence by similarity. | code, model for topic names | `tg/issues.py`, `prompts/topic_name_v2.txt` |
| Check each third-party statement against the topics. One the model places becomes evidence. The rest is background. | model | `tg/review.py`, `prompts/review_v1.txt` |
| Tie each evidence statement to at most one party statement it supports or contradicts, three passes. | model | `tg/evidence_links.py`, `prompts/evidence_link_v1.txt` |
| Rank the topics for each party in six tiers. | code | `tg/ranking.py` |

Other parts of the backend:

- `tg/schema.py`: the case config, all settings with their defaults, and the `case.json` format.
- `tg/llm.py`: every model call, with caching and logging.
- `tg/pipeline.py`: also collects the model calls that failed, for example a refusal. They are stored as `problems` in `case.json` and listed in the ranking view.
- `tg/intake.py` and `tg/api.py`: case setup from the interface and the HTTP API.
- `tg/topics.py`, `tg/candidates.py`, `tg/relations.py`: the older topics-first mode, still selectable with `issues.mode`.

The interface is in `frontend/src`. `CaseOverview.jsx` draws the map of topics and documents, `Sidebar.jsx` the ranked topic list, `TopicGraph.jsx` one topic as a graph around the actor hubs, and `SourcePanel.jsx` the selected statement with its passage and relations.

The evaluation scripts in `backend/scripts` make no model calls unless noted:

- `evaluate_relations_first.py`: pairing recall, the clustering per method, how the input order changes each method, the old topics-first clustering, ranking stability, the outlier counts per cutoff, and the evidence threshold compared with the model's review.
- `baseline_llm.py`: a plain LLM gets all documents of a case and is asked for the same output. `run` makes the calls, `compare` checks the answers against the documents and the run.
- `cluster_sweep.py`: clustering settings of the topics-first mode.
- `quota.py`: the remaining HUIT budget.

## Setup

You need [uv](https://docs.astral.sh/uv/) and Node.js. It was tested with uv 0.12 and Node 24.

```
cd backend && uv sync
cd frontend && npm install
```

The model runs through the Harvard HUIT gateway to Amazon Bedrock. Put the key in a `.env` file in the repo root, or in any folder above it, as `HUIT_API_KEY=...`. The file is gitignored. You need a key to start a run. No finished cases are included.

## Run the interface

```
cd backend && .venv/bin/uvicorn tg.api:app --port 8770
cd frontend && npx vite --port 5173
```

Open http://localhost:5173. Without a case in the address, the page lists the cases and lets you create one: upload documents (PDF, Word, text, or a zip), name the parties and actors, check the authors and speaker labels, and start the run.

Do not use `--reload` while a run is going on. The run is a thread in the API server, and a reload stops it. Finished model calls are cached, so a new start continues where it stopped.

## Run from the command line

```
cd backend
.venv/bin/python -m tg.pipeline ../cases/<case_id>
.venv/bin/python scripts/evaluate_relations_first.py <case_id> --out results.md
.venv/bin/python scripts/baseline_llm.py run ../cases/<case_id> --runs 3
.venv/bin/python scripts/baseline_llm.py compare ../cases/<case_id> --out baseline.md
```

A case is a folder in `cases/` with `config.yaml` and `docs/`. Cases made in the interface start from `cases/defaults.yaml`.

Model answers are cached in `runs/<case_id>/llm_cache/`, so a rerun with unchanged inputs makes no calls and needs no key.

Output per case in `runs/<case_id>/`: `case.json`, `run_log.json` (time, calls and tokens per step), `llm_log.jsonl` (every call), and `steps/*.json` (each step's output). The user's checks, notes, rejections and corrections are stored next to `case.json` and survive a rerun.

## Tests

```
cd backend && .venv/bin/python -m pytest -q
cd frontend && npx vitest run
cd backend && uvx ruff check . && uvx ruff format --check . && uvx pyright
```

The code rules are in `CLAUDE.md`. `backend/tests/fake_llm.py` is a fake model client with keyword rules for the tests.
