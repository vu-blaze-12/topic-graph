"""Step 2: the LLM selects claim sentences by ID. Code copies the text and checks coverage.

Skipped sentences that contain an obligation word, a number, a date, or a negation are marked
as possibly missed. This is a review cue, not proof. `SIGNALS_VERSION` changes with the list.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

from pydantic import BaseModel, ConfigDict

from .llm import LLM, InvalidOutput
from .schema import CaseConfig, Document, Flag, Paragraph, Segment, SkipReason, Unit

SIGNALS_VERSION = "v1"
SIGNAL_WORDS = re.compile(
    r"\b(must|should|need|needs|needed|require[sd]?|demand[s]?|insist[s]?|expect[s]?|"
    r"will not|won't|cannot|can't|refuse[sd]?|condition|unless|only if)\b",
    re.I,
)
NUMBER = re.compile(r"\d")
DATE = re.compile(
    r"\b(january|february|march|april|may|june|july|august|september|october|"
    r"november|december|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
    re.I,
)
NEGATION = re.compile(r"\b(not|no|never|none|nobody|nothing|without)\b|n't\b", re.I)


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    segments: list[str]


class Skip(BaseModel):
    model_config = ConfigDict(extra="forbid")
    segment: str
    reason: SkipReason


class ExtractOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claims: list[Claim]
    skipped: list[Skip]


BACKCHANNEL_MAX_WORDS = 7
PREFIX = re.compile(r"^\s*[^:]{1,20}:\s*")
ACK = re.compile(
    r"^(yes|yeah|yep|no|nope|right|correct|exactly|indeed|true|absolutely|sure|ok|okay|agreed|"
    r"precisely|definitely|certainly|of course|"
    r"that[’']s (right|correct|true|it|fair|interesting))\b",
    re.I,
)


def is_backchannel(text: str, para: Paragraph, opens_turn: bool) -> bool:
    """Tell whether a claim is a short dialogue reply that only reacts to the previous turn.

    An example is "E: That's correct.". The rule is deterministic and narrow: the opening of a
    speaker turn, at most seven words, starting with an acknowledgement word (`ACK`), with no
    name (a capitalized word after the first) and no number. Such a reply is skipped, not
    deleted: the document view still shows it, and obligation words still put it on the
    "Possibly missed" list.

    Args:
        text: The claim text, with its speaker prefix.
        para: The paragraph that holds the claim.
        opens_turn: Whether the claim starts at the paragraph's first sentence.

    Returns:
        True if the claim is a backchannel reply.
    """
    if not para.speaker_turn or not opens_turn:
        return False
    rest = PREFIX.sub("", text)
    words = rest.split()
    if not words or len(words) > BACKCHANNEL_MAX_WORDS or not ACK.match(rest):
        return False
    return not NUMBER.search(text) and not any(w[:1].isupper() for w in words[1:])


def possibly_missed(text: str) -> bool:
    """Tell whether a skipped sentence has a signal that it may matter."""
    return bool(
        SIGNAL_WORDS.search(text)
        or NUMBER.search(text)
        or DATE.search(text)
        or NEGATION.search(text)
    )


def process_paragraph(
    llm: LLM, doc: Document, para: Paragraph, segs: list[Segment], log: list[dict]
) -> tuple[list[tuple[list[Segment], str | None]], list[tuple[Segment, SkipReason]]]:
    """Ask the model for the claims of one paragraph and check its answer.

    Claims with unknown, foreign, non-contiguous, or reused sentence IDs are dropped and logged.
    Sentences the model did not decide on become single-sentence claims with a flag. If the
    model gives no usable answer, every sentence becomes its own flagged claim.

    Args:
        llm: The model client.
        doc: The paragraph's document.
        para: The paragraph.
        segs: The paragraph's sentences in order.
        log: Receives one entry per problem.

    Returns:
        The claims, each as its sentences with an optional problem flag, and the skipped
        sentences with their reasons.
    """
    order = {s.id: i for i, s in enumerate(segs)}
    by_id = {s.id: s for s in segs}
    numbered = "\n".join(f"[{s.id}] {doc.text[s.start : s.end]}" for s in segs)
    try:
        out = llm.call(
            "extract_v1",
            {
                "doc_name": doc.name,
                "provenance": doc.provenance or "none",
                "doc_text": doc.text,
                "numbered": numbered,
            },
            ExtractOut,
        )
    except InvalidOutput as e:
        log.append({"paragraph": para.id, "problem": "extraction_failed", "detail": str(e)})
        return [([s], "extraction_failed") for s in segs], []

    used: set[str] = set()
    claims: list[tuple[list[Segment], str | None]] = []
    for claim in out.claims:
        ids = claim.segments
        problem = None
        if not ids:
            problem = "empty claim"
        elif any(i not in by_id for i in ids):
            problem = "unknown or foreign sentence ID"
        elif sorted(order[i] for i in ids) != list(
            range(min(order[i] for i in ids), max(order[i] for i in ids) + 1)
        ):
            problem = "non-contiguous sentences"
        elif used & set(ids):
            problem = "sentence already used in another claim"
        if problem:
            log.append({"paragraph": para.id, "problem": problem, "claim": ids})
            continue
        used.update(ids)
        claims.append((sorted((by_id[i] for i in ids), key=lambda s: order[s.id]), None))

    skipped: list[tuple[Segment, SkipReason]] = []
    for skip in out.skipped:
        if skip.segment in by_id and skip.segment not in used:
            used.add(skip.segment)
            skipped.append((by_id[skip.segment], skip.reason))
        else:
            log.append(
                {
                    "paragraph": para.id,
                    "problem": "invalid or duplicate skip",
                    "segment": skip.segment,
                }
            )

    leftovers = [s for s in segs if s.id not in used]
    for s in leftovers:
        log.append({"paragraph": para.id, "problem": "extraction_incomplete", "segment": s.id})
        claims.append(([s], "extraction_incomplete"))
    claims.sort(key=lambda c: order[c[0][0].id])
    return claims, skipped


def run(cfg: CaseConfig, llm: LLM, ingested: dict) -> dict:
    """Turn the ingested sentences into units, and mark each sentence as unit or skipped.

    Args:
        cfg: The case config.
        llm: The model client.
        ingested: The output of the ingest step.

    Returns:
        The units, the extraction log, and the version of the signal list.
    """
    docs = {d.id: d for d in ingested["documents"]}
    segments: list[Segment] = ingested["segments"]
    by_para: dict[str, list[Segment]] = {}
    for s in segments:
        by_para.setdefault(s.paragraph, []).append(s)
    paragraphs: list[Paragraph] = [p for p in ingested["paragraphs"] if p.id in by_para]
    log: list[dict] = []

    with ThreadPoolExecutor(max_workers=cfg.llm.concurrency) as pool:
        results = list(
            pool.map(
                lambda p: process_paragraph(llm, docs[p.doc], p, by_para[p.id], log), paragraphs
            )
        )

    units: list[Unit] = []
    for para, (claims, skipped) in zip(paragraphs, results, strict=True):
        doc = docs[para.doc]
        segs = by_para[para.id]
        for claim, flag in list(claims):
            text = doc.text[claim[0].start : claim[-1].end]
            if flag is None and is_backchannel(text, para, claim[0].id == segs[0].id):
                claims.remove((claim, flag))
                skipped.extend((s, "backchannel") for s in claim)
                log.append({"paragraph": para.id, "rule": "backchannel", "text": text})
        for claim, flag in claims:
            for s in claim:
                s.extraction = "unit"
            start, end = claim[0].start, claim[-1].end
            unit_flags = []
            if flag == "extraction_failed":
                unit_flags.append(
                    Flag(
                        kind="extraction_failed",
                        note=(
                            "The model output for this paragraph was unusable. "
                            "Every sentence was kept."
                        ),
                    )
                )
            elif flag == "extraction_incomplete":
                unit_flags.append(
                    Flag(
                        kind="extraction_incomplete",
                        note="The model did not decide on this sentence, so it was kept.",
                    )
                )
            units.append(
                Unit(
                    id=f"u{len(units) + 1}",
                    doc=doc.id,
                    paragraph=para.id,
                    segments=[s.id for s in claim],
                    start=start,
                    end=end,
                    text=doc.text[start:end],
                    page=claim[0].page,
                    source_owner=doc.source_owner,
                    flags=unit_flags,
                )
            )
        for s, reason in skipped:
            s.extraction = "skipped"
            s.skip_reason = reason
            s.possibly_missed = possibly_missed(doc.text[s.start : s.end])
    return {"units": units, "extract_log": log, "signals_version": SIGNALS_VERSION}
