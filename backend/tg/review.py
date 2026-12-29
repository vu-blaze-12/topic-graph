"""Background review: the model checks the third-party statements against the finished topics.

The similarity rule in `tg/issues.py` attaches a third-party statement to its closest topic
only above a fixed cosine threshold. That misses statements that matter for a topic but use
other words. Here the model reads each typed third-party statement with its document and the
topic list and names the one topic it bears on directly, or "none". One model call per
document and batch of statements.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from pydantic import BaseModel, ConfigDict

from .llm import LLM, InvalidOutput
from .schema import CaseConfig, Document, Topic, Unit

BATCH_SIZE = 40
MAX_SUBJECTS = 8
NONE = "none"


class ReviewEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: str
    topic: str


class ReviewOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entries: list[ReviewEntry]


def topic_listing(topics: list[Topic], units: dict[str, Unit]) -> str:
    """Return one line per topic with its ID, name and its statements' most common subjects."""
    lines = []
    for t in topics:
        counts: dict[str, int] = {}
        for x in t.units:
            subject = units[x].descriptor
            if units[x].role == "party" and subject:
                counts[subject] = counts.get(subject, 0) + 1
        subjects = sorted(counts, key=lambda s: (-counts[s], s))[:MAX_SUBJECTS]
        lines.append(f"{t.id}: {t.name} ({', '.join(subjects)})")
    return "\n".join(lines)


def review_batch(
    llm: LLM,
    cfg: CaseConfig,
    doc: Document,
    batch: list[Unit],
    topics_text: str,
    topic_ids: set[str],
    verdicts: dict[str, str],
    log: list[dict],
) -> None:
    """Store the model's topic, or "none", for each statement of one batch in `verdicts`.

    A batch without a usable answer gets no verdicts and is logged, so its statements keep
    the similarity rule.
    """
    local = {f"S{i + 1}": u for i, u in enumerate(batch)}

    def check(out: ReviewOut) -> None:
        got = sorted(e.unit for e in out.entries)
        if got != sorted(local):
            raise InvalidOutput(f"entries must cover exactly {sorted(local)}, got {got[:5]}")
        unknown = sorted({e.topic for e in out.entries} - topic_ids - {NONE})
        if unknown:
            raise InvalidOutput(f"unknown topic IDs: {unknown}")

    inputs = {
        "party_a": cfg.actors[cfg.parties["A"]].name,
        "party_b": cfg.actors[cfg.parties["B"]].name,
        "topics": topics_text,
        "doc_name": doc.name,
        "doc_text": doc.text,
        "units": "\n".join(f"[{lid}] {u.text}" for lid, u in local.items()),
    }
    try:
        out = llm.call("review_v1", inputs, ReviewOut, check)
    except InvalidOutput as e:
        log.append({"units": [u.id for u in batch], "problem": "review_failed", "detail": str(e)})
        return
    for e in out.entries:
        verdicts[local[e.unit].id] = e.topic


def run(
    cfg: CaseConfig,
    llm: LLM,
    documents: list[Document],
    topics: list[Topic],
    units: dict[str, Unit],
    candidates: list[Unit],
) -> tuple[dict[str, str], list[dict]]:
    """Ask the model which topic each candidate statement bears on.

    Args:
        cfg: The case config.
        llm: The model client.
        documents: The ingested documents.
        topics: The named topics, without the No topic group.
        units: All units by ID, with the party statements' roles set.
        candidates: The typed third-party statements to check.

    Returns:
        The topic ID or "none" per checked statement, and the log of failed batches.
    """
    docs = {d.id: d for d in documents}
    by_doc: dict[str, list[Unit]] = {}
    for u in candidates:
        by_doc.setdefault(u.doc, []).append(u)
    batches = [
        (docs[doc_id], doc_units[i : i + BATCH_SIZE])
        for doc_id, doc_units in by_doc.items()
        for i in range(0, len(doc_units), BATCH_SIZE)
    ]
    topics_text = topic_listing(topics, units)
    topic_ids = {t.id for t in topics}
    verdicts: dict[str, str] = {}
    log: list[dict] = []
    with ThreadPoolExecutor(max_workers=cfg.llm.concurrency) as pool:
        list(
            pool.map(
                lambda b: review_batch(llm, cfg, b[0], b[1], topics_text, topic_ids, verdicts, log),
                batches,
            )
        )
    return verdicts, log
