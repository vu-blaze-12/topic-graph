# Topic Graph

An LLM summary of negotiation documents can misattribute a statement or add a claim that is not in them. Topic Graph does not summarize. It turns the case documents into a graph of verbatim statements, sorted by topic, party and type (fact, norm, position). It shows where the two parties conflict or agree, ranks the topics for the side you are preparing, and links every statement to its source passage.

By Leander Lauenburg and Viraj Singh, for the Harvard course CS 2822R (Fall 2026). I added the No topic group, k-means and HDBSCAN clustering, the LLM sentence splitter, the party filter, the clustering explanation, the background review, and the links from evidence to party statements.

The project asked which steps of such a pipeline need an LLM and which can be plain code. The LLM's answers are limited to things code can check: sentence boundaries instead of text, statement IDs instead of quotes, and fixed labels that are voted on three times.

## Results

We ran the final pipeline on the course's five negotiation simulations. The main measure is how many linked pairs (conflict, different preference or agreement) end up in the same topic, because we wanted a topic to hold both sides of a disagreement where possible.

| | Sim 1 | Sim 2 | Sim 3 | Sim 4 | Sim 5 |
|---|---|---|---|---|---|
| Statements | 316 | 325 | 1,061 | 815 | 280 |
| Links between the parties | 77 | 72 | 60 | 124 | 65 |
| Topics | 8 | 7 | 11 | 17 | 8 |
| **Links kept in one topic, final pipeline** | **47%** | **76%** | **60%** | **74%** | **65%** |
| Links kept in one topic, best Ward setting | 34% | 46% | 48% | 45% | 43% |
| Links kept in one topic, first version | 22–25% | 15–28% | 12–18% | 13–23% | 20–25% |

The first version clustered all statements by similarity and looked for relations afterwards. The final one finds the relations first, then clusters. Part of the gain is circular, because the final clustering uses the links and is also selected by them. Ward does not use the links to cluster, so its row is the fairer comparison. Its best setting is still picked by them.

What we learned:

- **Similarity alone misses conflicts.** Searching the 5 nearest statements found 84% and 92% of the disagreements in Sims 1 and 2. Letting the LLM read the whole case and propose more pairs raised both to 93%. These shares are measured against the LLM's own labels.
- **No single clustering setting fits every case.** The code tries 99 settings and picks one by a fixed rule that the interface explains. Louvain won all five times, at four different resolutions.
- **A strict rule for what counts as a link has a cost.** It removes pairs that only share a theme, but also real disagreements, such as a principle in one document against a policy in another. Of 40 removed pairs we checked by hand, 25 were real disagreements.
- **In the live simulations, it clearly helped once.** That was Sim 4, where we had the documents early, the graph was small enough to work through, and both parties were represented. In Sim 3 the run took 7 minutes of preparation time and the graph was too large.

Limits:

- One person checked samples by hand. Of 40 random pair labels, 28 were right, 7 debatable and 5 wrong.
- We built and tested the pipeline on the same cases, so it may do worse on new ones.
- We did not test whether the ranking matches what negotiators find important, or whether the topics improve their preparation.
- We moved steps to the LLM when the code version failed. That is not a systematic test of which steps need one.

This is a code-only copy of our team's private repo. The course's simulation documents, the runs made from them, the proposals and the frontend test that used a course case are left out, so the results above cannot be reproduced from this repo alone.

## How it works

The pipeline runs these steps in order (`backend/tg/pipeline.py`). New cases use the relations-first mode.

| Step | Model or code | Where |
|---|---|---|
| Read files. Word tables become one paragraph per row. | code | `tg/readers.py` |
| Split paragraphs into statements, verbatim. | model, boundaries only | `tg/ingest.py`, `prompts/split_v1.txt`, `split_v2.txt` |
| Select the statements that state a fact, norm or position. | model | `tg/extract.py`, `prompts/extract_v1.txt` |
| Type, speaker and the party whose view it is. | model | `tg/classify.py`, `prompts/type_attr_v1.txt` |
| Give each statement a short subject. | model | `tg/describe.py`, `prompts/describe_v1.txt` |
| Pair A and B statements (5 nearest each way). | code | `tg/links.py` |
| Read the whole case and propose more A-B pairs, up to `propose_pairs`. Code keeps only known A and B statement IDs. | model | `tg/links.py`, `prompts/propose_v2.txt` |
| Label each pair three times and keep the majority. | model | `tg/links.py`, `prompts/pair_v2.txt` |
| Cluster the party statements, pick the setting, move linked statements, send unlinked outliers to no topic, attach evidence by similarity. | code, model for topic names | `tg/issues.py`, `prompts/topic_name_v2.txt` |
| Check each third-party statement against the topics. One the model places becomes evidence. The rest is background. | model | `tg/review.py`, `prompts/review_v1.txt` |
| Tie each evidence statement to at most one party statement it supports or contradicts, three passes. | model | `tg/evidence_links.py`, `prompts/evidence_link_v1.txt` |
| Rank the topics for each party in six tiers. | code | `tg/ranking.py` |

The results above used `propose_pairs: 50` under `issues` in each case's `config.yaml`. New cases start with it off. Add that line to match the final pipeline.

The older prompts (`pair_v1.txt`, `propose_v1.txt`) and the topics-first mode stay in the repo because the evaluation compares against them.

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
