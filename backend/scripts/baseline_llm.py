"""Run a plain LLM baseline on a case and compare it with the topic graph of the same case.

The baseline gets all documents of the case in one prompt and is asked for the same output as
the tool: topics ranked for party A, verbatim statements with their speaker and type, and the
conflicts between the parties. `run` makes the model calls and stores the answers in
runs/<case>/baseline/. `compare` checks the answers against the documents and the run's
case.json with code only and writes a Markdown report.

Checks:
    Verbatim: a quote counts as verbatim when it occurs in the named document after
        whitespace and quote marks are normalized.
    Attribution: for a verbatim quote, the side the baseline gives is compared with the side
        of the tool's statement that covers it. A difference is listed, not judged.
    Topics: each baseline topic is placed in the tool topic that holds most of its quotes.
    Conflicts: each baseline conflict is looked up among the tool's labeled pairs.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tg.llm import LLM  # noqa: E402
from tg.pipeline import load_env  # noqa: E402
from tg.readers import read  # noqa: E402
from tg.schema import DISAGREEMENT_LABELS, CaseConfig  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
QUOTE_MARKS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})


class BaselineStatement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quote: str
    document: str
    speaker: str
    type: Literal["fact", "norm", "position"]


class BaselineConflict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    party_a_quote: str
    party_b_quote: str
    label: Literal["conflict", "different preference"]


class BaselineTopic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    why_important: str
    statements: list[BaselineStatement]
    conflicts: list[BaselineConflict]


class BaselineOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topics: list[BaselineTopic]


def normalize(text: str) -> str:
    """Return `text` with quote marks unified, whitespace collapsed, and lowercased."""
    return re.sub(r"\s+", " ", text.translate(QUOTE_MARKS)).strip().lower()


def case_documents(case_dir: Path) -> tuple[CaseConfig, dict[str, str]]:
    """Return the case config and the text of every document by its name."""
    cfg = CaseConfig.model_validate(yaml.safe_load((case_dir / "config.yaml").read_text()))
    texts = {}
    for d in cfg.documents:
        raw = read(case_dir / d.file)
        texts[d.name] = "\n".join(line.text for page in raw.pages for line in page)
    return cfg, texts


def run(case_dir: Path, runs: int) -> None:
    """Ask the model for the baseline overview `runs` times and store each answer."""
    load_env(case_dir)
    cfg, texts = case_documents(case_dir)
    names = {a: cfg.actors[cfg.parties[a]].name for a in ("A", "B")}
    documents = "\n\n".join(f"=== Document: {name} ===\n{text}" for name, text in texts.items())
    out_dir = ROOT / "runs" / cfg.case_id / "baseline"
    out_dir.mkdir(parents=True, exist_ok=True)
    llm = LLM(cfg.llm, out_dir)
    for n in range(1, runs + 1):
        inputs = {"party_a": names["A"], "party_b": names["B"], "documents": documents, "run": n}
        answer = llm.call("baseline_v1", inputs, BaselineOut)
        (out_dir / f"run{n}.json").write_text(answer.model_dump_json(indent=1))
    print(json.dumps(llm.stats.__dict__, default=str))


def aliases(name: str) -> list[str]:
    """Return a party name with its abbreviations, e.g. "Red Cross Alpha", "RC-A" and "RCA".

    A part in parentheses, as in "Red Cross Alpha (RC-A, incl. ...)", is dropped first.
    """
    base = normalize(re.sub(r"\(.*?\)", "", name))
    initials = "".join(w[0] for w in base.split())
    return [base, initials, f"{initials[:-1]}-{initials[-1]}"]


def side_of(speaker: str, names: dict[str, str]) -> str:
    """Return "A", "B", "both" or "third" for a speaker name the baseline gave."""
    s = normalize(speaker)
    hits = [
        side
        for side, name in names.items()
        if any(re.search(rf"(?<![\w-]){re.escape(a)}(?![\w-])", s) for a in aliases(name))
    ]
    return hits[0] if len(hits) == 1 else "both" if hits else "third"


def covering_unit(quote: str, doc_id: str, units: list[dict]) -> dict | None:
    """Return the tool statement of document `doc_id` that overlaps `quote` most."""
    q = normalize(quote)
    best, best_len = None, 0
    for u in units:
        if u["doc"] != doc_id:
            continue
        t = normalize(u["text"])
        overlap = len(t) if t in q else len(q) if q in t else 0
        if overlap > best_len:
            best, best_len = u, overlap
    return best


def compare(case_dir: Path) -> str:
    """Return the Markdown report that compares every stored baseline run with the tool."""
    cfg, texts = case_documents(case_dir)
    names = {a: cfg.actors[cfg.parties[a]].name for a in ("A", "B")}
    doc_ids = {d.name: d.id for d in cfg.documents}
    normalized = {name: normalize(t) for name, t in texts.items()}
    case = json.loads((ROOT / "runs" / cfg.case_id / "case.json").read_text())
    units = case["units"]
    topic_names = {t["id"]: t["name"] for t in case["topics"]}
    labels = {frozenset((x["a"], x["b"])): x["label"] for x in case["links"]}
    ranked = sorted(
        (t for t in case["topics"] if t.get("rank")), key=lambda t: t["rank"]["A"]["position"]
    )
    lines = [f"# Plain LLM baseline vs topic graph: {cfg.title}", ""]
    lines += [f"Tool: {len(units)} statements, {len(ranked)} topics. Top 5 for {names['A']}:"]
    lines += [
        f"{i}. {t['name']} (tier {t['rank']['A']['tier']})" for i, t in enumerate(ranked[:5], 1)
    ]
    per_run: list[set[str]] = []
    for path in sorted((ROOT / "runs" / cfg.case_id / "baseline").glob("run*.json")):
        out = BaselineOut.model_validate_json(path.read_text())
        for s in (s for t in out.topics for s in t.statements):
            s.document = s.document.removeprefix("Document:").strip()
        stmts = [s for t in out.topics for s in t.statements]
        verbatim, other_doc, missing, unknown_doc = [], [], [], []
        for s in stmts:
            q = normalize(s.quote)
            if s.document not in normalized:
                unknown_doc.append(s)
                found = [n for n, t in normalized.items() if q in t]
                (other_doc if found else missing).append(s)
            elif q in normalized[s.document]:
                verbatim.append(s)
            elif any(q in t for t in normalized.values()):
                other_doc.append(s)
            else:
                missing.append(s)
        matched = []
        for s in verbatim:
            u = covering_unit(s.quote, doc_ids[s.document], units)
            if u:
                matched.append((s, u))
        per_run.append({u["id"] for _, u in matched})
        sides = [(s, u, side_of(s.speaker, names)) for s, u in matched]
        side_diff = [(s, u) for s, u, b in sides if b != "both" and u["side"] and b != u["side"]]
        no_side = sum(1 for _, u, _ in sides if not u["side"])
        roles = Counter(u["role"] for _, u in matched)
        conflicts = [c for t in out.topics for c in t.conflicts]
        conflict_status: Counter[str] = Counter()
        for c in conflicts:
            ua = next(
                (u for s, u in matched if normalize(s.quote) == normalize(c.party_a_quote)), None
            )
            ub = next(
                (u for s, u in matched if normalize(s.quote) == normalize(c.party_b_quote)), None
            )
            if not ua or not ub:
                conflict_status["quote not matched to a tool statement"] += 1
                continue
            label = labels.get(frozenset((ua["id"], ub["id"])))
            if label is None:
                conflict_status["pair not labeled by the tool"] += 1
            elif label in DISAGREEMENT_LABELS:
                conflict_status["tool also labels a disagreement"] += 1
            else:
                conflict_status[f"tool labels it {label}"] += 1
        lines += ["", f"## {path.stem}", ""]
        lines += [
            f"Topics: {len(out.topics)}. Statements: {len(stmts)}. Conflicts: {len(conflicts)}.",
            "",
        ]
        lines += [
            "| check | count |",
            "|---|---|",
            f"| quote verbatim in the named document | {len(verbatim)} |",
            f"| quote verbatim, but in another document | {len(other_doc)} |",
            f"| quote not found in any document | {len(missing)} |",
            f"| document name not in the case | {len(unknown_doc)} |",
            f"| verbatim quote matched to a tool statement | {len(matched)} |",
            f"| of these, tool puts it in a topic / evidence / background | "
            f"{roles['party']} / {roles['evidence']} / {roles['background']} |",
            f"| of these, baseline gives a different side than the tool | {len(side_diff)} |",
            f"| of these, tool gives no side (not typed as fact, norm or position) | {no_side} |",
        ]
        lines += ["", "Conflicts: " + ", ".join(f"{k} {v}" for k, v in conflict_status.items()), ""]
        lines += [
            "Topics in baseline order, with the tool topic that holds most of their quotes:",
            "",
        ]
        for i, t in enumerate(out.topics, 1):
            hits = Counter(
                u.get("topic") for s, u in matched if s in t.statements and u.get("topic")
            )
            where = topic_names.get(hits.most_common(1)[0][0], "-") if hits else "-"
            lines.append(f"{i}. {t.name} -> {where}")
        if missing:
            lines += ["", "Quotes not found in any document:", ""]
            lines += [f'- "{s.quote[:160]}" ({s.document}, {s.speaker})' for s in missing]
        if side_diff:
            lines += ["", "Side differences (baseline speaker / tool side):", ""]
            lines += [
                f'- "{s.quote[:120]}": {s.speaker} / {u["side"]} ({u.get("speaker")})'
                for s, u in side_diff
            ]
    if len(per_run) > 1:
        overlaps = [
            len(a & b) / max(len(a | b), 1) for i, a in enumerate(per_run) for b in per_run[i + 1 :]
        ]
        lines += ["", "## Stability", ""]
        lines.append(
            "Overlap of the tool statements the runs quote (Jaccard), per pair of runs: "
            + ", ".join(f"{o:.0%}" for o in overlaps)
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    """Run or compare the baseline from the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["run", "compare"])
    parser.add_argument("case_dir", type=Path)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    case_dir = args.case_dir.resolve()
    if args.command == "run":
        run(case_dir, args.runs)
        return
    report = compare(case_dir)
    if args.out:
        args.out.write_text(report)
    print(report)


if __name__ == "__main__":
    main()
