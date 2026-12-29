"""Run the pipeline on one case.

Usage: python -m tg.pipeline ../cases/<case_id> [--until STEP]

The config is checked before anything else. No LLM call happens before the check passes.
Each step's output is written to runs/<case_id>/steps/ for inspection.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

import yaml
from pydantic import ValidationError

from . import (
    candidates,
    classify,
    describe,
    extract,
    ingest,
    issues,
    links,
    ranking,
    relations,
    topics,
)
from .llm import LLM, PROMPTS
from .schema import Case, CaseConfig, CaseMeta, Problem

STEPS = ["ingest", "extract", "classify", "topics", "candidates", "relations"]
RELATIONS_FIRST_STEPS = ["ingest", "extract", "classify", "describe", "links", "issues"]
ROOT = Path(__file__).resolve().parents[2]

StepOutput = TypeVar("StepOutput")


def load_config(case_dir: Path) -> tuple[CaseConfig, str]:
    """Read and validate the case's config.yaml.

    Returns:
        The config and the SHA-256 of the file's text.

    Raises:
        ValidationError: The config is invalid.
    """
    text = (case_dir / "config.yaml").read_text()
    return CaseConfig.model_validate(yaml.safe_load(text)), hashlib.sha256(
        text.encode()
    ).hexdigest()


def dump(path: Path, data: object) -> None:
    """Write data as JSON. Pydantic models are dumped, other unknown objects become strings."""

    def default(o: Any) -> Any:
        """Return the JSON-ready form of an object that json cannot encode itself."""
        if hasattr(o, "model_dump"):
            return o.model_dump(by_alias=True)
        return str(o)

    path.write_text(json.dumps(data, indent=1, default=default, ensure_ascii=False))


def failed_calls(step: str, entries: list[dict]) -> list[Problem]:
    """Return the entries of a step log that record a failed model call.

    A failed call is a problem ending in "_failed", or a paragraph the LLM splitter gave up on.
    Its items continue without the call's answer, for example without a subject.
    """
    found = []
    for e in entries:
        problem = e.get("problem") or e.get("rule") or ""
        if not (problem.endswith("_failed") or problem == "split_fallback_pysbd"):
            continue
        ids = e.get("units") or [e.get(k) for k in ("paragraph", "unit", "owner", "topic")]
        found.append(
            Problem(
                step=step,
                problem=problem,
                items=[str(i) for i in ids if i],
                detail=str(e.get("detail", ""))[:300],
            )
        )
    return found


def load_env(start: Path) -> None:
    """Load the nearest .env at or above `start`.

    Variables already set in the environment win. Values are never printed.
    """
    from dotenv import load_dotenv

    for folder in [start, *start.parents]:
        if (folder / ".env").exists():
            load_dotenv(folder / ".env", override=False)
            return


def run(
    case_dir: Path,
    until: str | None = None,
    client: Any = None,
    use_cache: bool = True,
    report: Callable[..., None] | None = None,
) -> Path:
    """Run the steps up to `until` and write case.json and the run log.

    Args:
        case_dir: The case folder with config.yaml.
        until: The last step to run, or None for all steps of the config's mode.
        client: A model client to use instead of the Bedrock client, for example in tests.
        use_cache: Whether cached model answers are read.
        report: Called as `report(**event)` with progress for the interface: the current
            step and its expected number of model calls, one tick per finished call, and what
            has been found so far (documents, statements, topics, relations).

    Returns:
        The path of the written case.json.

    Raises:
        SystemExit: The config check failed. No model call has been made.
    """
    report = report or (lambda **event: None)
    try:
        cfg, config_hash = load_config(case_dir)
    except ValidationError as e:
        raise SystemExit(f"Config check failed for {case_dir}:\n{e}") from None
    run_dir = ROOT / "runs" / cfg.case_id
    steps_dir = run_dir / "steps"
    steps_dir.mkdir(parents=True, exist_ok=True)
    llm = LLM(cfg.llm, run_dir, client=client, use_cache=use_cache)
    llm.on_done = lambda: report(tick=1)
    steps = RELATIONS_FIRST_STEPS if cfg.issues.mode == "relations_first" else STEPS
    until = until or steps[-1]
    if until not in steps:
        raise SystemExit(f"Step {until} is not part of the {cfg.issues.mode} pipeline: {steps}")
    log: dict = {"case": cfg.case_id, "mode": cfg.issues.mode, "until": until, "steps": {}}
    last = steps.index(until)

    def timed(name: str, fn: Callable[[], StepOutput]) -> StepOutput:
        """Run one step and add its time and model-call counters to the run log."""
        before = llm.stats.as_dict()
        start = time.monotonic()
        out = fn()
        after = llm.stats.as_dict()
        log["steps"][name] = {
            "seconds": round(time.monotonic() - start, 2),
            **{
                k: after[k] - before[k]
                for k in (
                    "calls",
                    "cache_hits",
                    "input_tokens",
                    "output_tokens",
                    "cache_read_input_tokens",
                    "cache_creation_input_tokens",
                    "refusals",
                    "invalid",
                )
            },
        }
        return out

    report(step="ingest", total=len(cfg.documents))
    ingested = timed("ingest", lambda: ingest.run(cfg, case_dir, llm, report))
    dump(steps_dir / "ingest.json", ingested)
    log["steps"]["ingest"]["splitter"] = cfg.ingest.splitter
    log["steps"]["ingest"]["split_fallbacks"] = len(ingested["split_log"])
    report(documents=len(ingested["documents"]), paragraphs=len(ingested["paragraphs"]))
    problems = failed_calls("ingest", ingested["split_log"])
    units, topic_list, rels, assessed, fallback_topics = [], [], [], [], []
    link_list, background, selection, support = [], [], {}, []
    vectors = None
    if last >= 1:
        report(step="extract", total=len(ingested["paragraphs"]))
        extracted = timed("extract", lambda: extract.run(cfg, llm, ingested))
        units = extracted["units"]
        dump(steps_dir / "extract.json", extracted)
        problems += failed_calls("extract", extracted["extract_log"])
        report(statements=len(units))
        if last >= 2:
            report(step="classify", total=len({u.paragraph for u in units}))
            classified = timed("classify", lambda: classify.run(cfg, llm, ingested, extracted))
            dump(steps_dir / "classify.json", classified)
            problems += failed_calls("classify", classified["classify_log"])
    if cfg.issues.mode == "relations_first":
        if last >= 3 and units:
            report(step="describe", total=None)
            described = timed(
                "describe", lambda: describe.run(cfg, llm, ingested["documents"], units)
            )
            dump(steps_dir / "describe.json", described)
            problems += failed_calls("describe", described["describe_log"])
        if last >= 4 and units:
            report(step="links", total=None)
            linked = timed(
                "links", lambda: links.run(cfg, llm, ingested["documents"], units, run_dir)
            )
            link_list = linked["links"]
            rels, assessed = links.as_relations(link_list, units)
            log["steps"]["links"].update(
                {
                    k: linked[k]
                    for k in ("a_statements", "b_statements", "all_pairs", "proposed_pairs")
                }
            )
            log["steps"]["links"]["pairs"] = len(link_list)
            dump(steps_dir / "links.json", linked)
            problems += failed_calls("links", linked["links_log"])
        if last >= 5 and units:
            report(step="issues", total=None)
            built = timed(
                "issues",
                lambda: issues.run(cfg, llm, ingested["documents"], units, link_list, run_dir),
            )
            topic_list, background, selection, support = (
                built["topics"],
                built["background"],
                built["selection"],
                built["evidence_links"],
            )
            ranking.run(
                topic_list,
                units,
                link_list,
                {str(k): v for k, v in cfg.issues.role_card_docs.items()},
            )
            dump(steps_dir / "issues.json", built)
            problems += failed_calls("issues", built["review_log"] + built["evidence_link_log"])
            report(
                topics=[
                    {"name": tp.name, "n": len(tp.units)} for tp in topic_list if not tp.no_topic
                ]
            )
    if cfg.issues.mode == "topics_first" and last >= 3 and units:
        report(step="topics", total=None)
        t = timed("topics", lambda: topics.run(cfg, llm, units, run_dir))
        topic_list, vectors = t["topics"], t["vectors"]
        dump(steps_dir / "topics.json", {"topics": topic_list, "log": t["topics_log"]})
        report(
            topics=[{"name": tp.name, "n": len(tp.units)} for tp in topic_list if not tp.no_topic]
        )
    if cfg.issues.mode == "topics_first" and last >= 4 and vectors is not None:
        report(step="candidates", total=None)
        cand = timed("candidates", lambda: candidates.run(cfg, units, vectors))
        fallback_topics = cand["fallback_topics"]
        log["steps"]["candidates"].update(cand["candidate_stats"])
        dump(steps_dir / "candidates.json", cand)
        if last >= 5:
            by_id = {u.id: u for u in units}
            jobs = {
                (relations.owner_of(p, by_id)[0], p["layer"], p["group"]) for p in cand["pairs"]
            }
            report(step="relations", total=len(jobs))
            r = timed(
                "relations",
                lambda: relations.run(cfg, llm, ingested["documents"], units, cand["pairs"]),
            )
            rels, assessed = r["relations"], r["assessed"]
            log["steps"]["relations"]["pairs_checked"] = len(rels)
            report(relations=sum(1 for x in rels if x.label not in ("no_relation", "unclear")))
            dump(steps_dir / "relations.json", r)
    for t in topic_list:
        t.fallback_used = t.id in fallback_topics

    used_prompts = {
        "ingest": [cfg.ingest.split_prompt] if cfg.ingest.splitter == "llm" else [],
        "extract": ["extract_v1"],
        "classify": ["type_attr_v1"],
        "topics": ["topic_name_v2"],
        "candidates": [],
        "relations": ["relation_v1"],
        "describe": ["describe_v1"],
        "links": [cfg.issues.pair_prompt]
        + ([cfg.issues.propose_prompt] if cfg.issues.propose_pairs else []),
        "issues": ["topic_name_v2"]
        + (["review_v1"] if cfg.issues.review_background else [])
        + (["evidence_link_v1"] if cfg.issues.link_evidence else []),
    }
    prompt_versions = {
        p: hashlib.sha256((PROMPTS / f"{p}.txt").read_bytes()).hexdigest()[:12]
        for step in steps[: last + 1]
        for p in used_prompts[step]
    }
    case = Case(
        case=CaseMeta(
            id=cfg.case_id,
            title=cfg.title,
            run_type=cfg.run_type,
            model=cfg.llm.model,
            models_answered=sorted(llm.stats.models_answered),
            embedding_model=cfg.embedding_model,
            prompt_versions=prompt_versions,
            config_hash=config_hash,
            created=datetime.now(UTC).isoformat(timespec="seconds"),
        ),
        parties={side: actor for side, actor in cfg.parties.items()},
        actors=cfg.actors,
        documents=ingested["documents"],
        paragraphs=ingested["paragraphs"],
        segments=ingested["segments"],
        units=units,
        topics=topic_list,
        relations=rels,
        assessed=assessed,
        links=link_list,
        background=background,
        selection=selection,
        evidence_links=support,
        problems=problems,
    )
    out = run_dir / "case.json"
    out.write_text(case.model_dump_json(by_alias=True, indent=1))
    log["failed_calls"] = len(problems)
    log["totals"] = llm.stats.as_dict()
    log["finished"] = datetime.now(UTC).isoformat(timespec="seconds")
    dump(run_dir / "run_log.json", log)
    return out


def main(argv: list[str] | None = None) -> None:
    """Run the pipeline from the command line and print the run log."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_dir", type=Path)
    parser.add_argument("--until", choices=sorted(set(STEPS) | set(RELATIONS_FIRST_STEPS)))
    parser.add_argument("--no-cache", action="store_true", help="ignore the LLM cache")
    args = parser.parse_args(argv)
    load_env(args.case_dir.resolve())
    out = run(args.case_dir.resolve(), args.until, use_cache=not args.no_cache)
    print(f"wrote {out}")
    print((out.parent / "run_log.json").read_text())


if __name__ == "__main__":
    sys.exit(main())
