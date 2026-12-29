"""Evidence links: tie each evidence statement to at most one party statement of its topic.

A topic's evidence comes from other actors. Showing it only as a list leaves the reader to
work out which party statement it backs or undercuts. Here the model reads one topic's party
statements and its evidence and names, for each evidence statement, the one party statement
it supports or contradicts, or none. At most one link per evidence statement keeps the view
small. One call per topic and batch of evidence, repeated `label_votes` times. A link is kept
when more than half of the passes name the same partner and label.
"""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .llm import LLM, InvalidOutput
from .schema import CaseConfig, EvidenceLink, Topic, Unit

BATCH_SIZE = 40
NONE = "none"


class EvidenceEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: str
    partner: str
    label: Literal["supports", "contradicts", "none"]


class EvidenceLinkOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entries: list[EvidenceEntry]


Ballot = tuple[str, str]


def label_batch(
    llm: LLM,
    cfg: CaseConfig,
    topic: Topic,
    party: list[Unit],
    evidence: list[Unit],
    vote: int,
) -> dict[str, Ballot] | None:
    """Return the (party unit ID, label) per evidence unit ID for one pass, None on failure.

    An entry with label "none" or partner "none" gives the ballot ("none", "none").
    """
    names = {side: cfg.actors[cfg.parties[side]].name for side in ("A", "B")}
    local_party = {f"P{i + 1}": u for i, u in enumerate(party)}
    local_evidence = {f"E{i + 1}": u for i, u in enumerate(evidence)}

    def check(out: EvidenceLinkOut) -> None:
        got = sorted(e.unit for e in out.entries)
        if got != sorted(local_evidence):
            raise InvalidOutput(f"entries must cover exactly {sorted(local_evidence)}, got {got}")
        unknown = sorted({e.partner for e in out.entries} - set(local_party) - {NONE})
        if unknown:
            raise InvalidOutput(f"unknown party statement IDs: {unknown}")

    inputs = {
        "party_a": names["A"],
        "party_b": names["B"],
        "topic": topic.name,
        "party": "\n".join(
            f"[{lid}] ({names[str(u.side)]}) {u.text}" for lid, u in local_party.items()
        ),
        "evidence": "\n".join(f"[{lid}] {u.text}" for lid, u in local_evidence.items()),
        "vote": vote,
    }
    try:
        out = llm.call("evidence_link_v1", inputs, EvidenceLinkOut, check)
    except InvalidOutput:
        return None
    ballots: dict[str, Ballot] = {}
    for e in out.entries:
        none = e.label == NONE or e.partner == NONE
        ballots[local_evidence[e.unit].id] = (
            (NONE, NONE) if none else (local_party[e.partner].id, e.label)
        )
    return ballots


def run(
    cfg: CaseConfig, llm: LLM, topics: list[Topic], units: dict[str, Unit]
) -> tuple[list[EvidenceLink], list[dict]]:
    """Link the evidence of every topic to its party statements.

    Args:
        cfg: The case config.
        llm: The model client.
        topics: The topics, without the No topic group.
        units: All units by ID, with roles set.

    Returns:
        The kept links and the log of failed passes.
    """
    jobs = []
    for t in topics:
        party = [units[x] for x in t.units if units[x].role == "party"]
        evidence = [units[x] for x in t.evidence]
        if not party or not evidence:
            continue
        for i in range(0, len(evidence), BATCH_SIZE):
            for vote in range(1, cfg.issues.label_votes + 1):
                jobs.append((t, party, evidence[i : i + BATCH_SIZE], vote))
    with ThreadPoolExecutor(max_workers=cfg.llm.concurrency) as pool:
        answers = list(pool.map(lambda j: label_batch(llm, cfg, j[0], j[1], j[2], j[3]), jobs))
    ballots: dict[str, list[Ballot]] = {}
    log = []
    for (t, _, batch, vote), answer in zip(jobs, answers, strict=True):
        if answer is None:
            log.append(
                {
                    "topic": t.id,
                    "vote": vote,
                    "units": [u.id for u in batch],
                    "problem": "evidence_links_failed",
                }
            )
            continue
        for uid, ballot in answer.items():
            ballots.setdefault(uid, []).append(ballot)
    kept = []
    for uid, votes in ballots.items():
        (partner, label), count = Counter(votes).most_common(1)[0]
        if partner != NONE and count * 2 > cfg.issues.label_votes:
            kept.append(
                EvidenceLink(
                    id=f"e{len(kept) + 1}",
                    evidence=uid,
                    party=partner,
                    label=label,  # pyright: ignore[reportArgumentType]
                    votes=[f"{p}:{lab}" for p, lab in votes],
                )
            )
    return kept, log
