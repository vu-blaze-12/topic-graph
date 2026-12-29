"""Give every statement a short subject descriptor, so statements on one matter end up close.

One model call per document and batch of statements. The descriptor names the matter, not the
stance, so a demand and its refusal get the same descriptor.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from pydantic import BaseModel, ConfigDict

from .llm import LLM, InvalidOutput
from .schema import CaseConfig, Document, Unit

BATCH_SIZE = 40
MAX_DESCRIPTOR_WORDS = 6


class DescriptorEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: str
    descriptor: str


class DescribeOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entries: list[DescriptorEntry]


def describe_batch(llm: LLM, doc: Document, units: list[Unit], log: list[dict]) -> None:
    """Set the descriptor of each unit in one batch of a document.

    The prompt uses local IDs (S1, S2, ...), so it depends only on the document and the
    statements. A unit without a usable descriptor keeps None and is logged.

    Args:
        llm: The model client.
        doc: The document of the units.
        units: The units, all from `doc`.
        log: Receives one entry per problem.
    """
    local = {f"S{i + 1}": u for i, u in enumerate(units)}

    def check(out: DescribeOut) -> None:
        got = sorted(e.unit for e in out.entries)
        if got != sorted(local):
            raise InvalidOutput(f"entries must cover exactly {sorted(local)}, got {got[:5]}")
        for e in out.entries:
            words = len(e.descriptor.split())
            if not 1 <= words <= MAX_DESCRIPTOR_WORDS:
                raise InvalidOutput(f"descriptor must have 1 to 6 words: {e.descriptor!r}")

    listing = "\n".join(f"[{lid}] {u.text}" for lid, u in local.items())
    try:
        out = llm.call(
            "describe_v1",
            {"doc_name": doc.name, "doc_text": doc.text, "units": listing},
            DescribeOut,
            check,
        )
    except InvalidOutput as e:
        log.append({"units": [u.id for u in units], "problem": "describe_failed", "detail": str(e)})
        return
    for e in out.entries:
        local[e.unit].descriptor = e.descriptor.strip().lower()


def run(cfg: CaseConfig, llm: LLM, documents: list[Document], units: list[Unit]) -> dict:
    """Set the descriptor of every unit, in batches of up to `BATCH_SIZE` per document.

    Args:
        cfg: The case config.
        llm: The model client.
        documents: The ingested documents.
        units: The units. Their descriptors are set in place.

    Returns:
        The units and the log of problems.
    """
    docs = {d.id: d for d in documents}
    by_doc: dict[str, list[Unit]] = {}
    for u in units:
        by_doc.setdefault(u.doc, []).append(u)
    batches = [
        (docs[doc_id], doc_units[i : i + BATCH_SIZE])
        for doc_id, doc_units in by_doc.items()
        for i in range(0, len(doc_units), BATCH_SIZE)
    ]
    log: list[dict] = []
    with ThreadPoolExecutor(max_workers=cfg.llm.concurrency) as pool:
        list(pool.map(lambda batch: describe_batch(llm, batch[0], batch[1], log), batches))
    return {"units": units, "describe_log": log}
