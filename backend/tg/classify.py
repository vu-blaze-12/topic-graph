"""Step 3: types, speaker, and described party, then duplicate grouping.

Code sets the speaker only where metadata makes it explicit. The LLM always sets the
described party. The LLM sets the type in the same call.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

from pydantic import BaseModel, ConfigDict

from .ingest import speaker_prefix
from .llm import LLM, InvalidOutput
from .schema import (
    OTHER_ACTOR,
    UNCLEAR,
    CaseConfig,
    Document,
    DocumentConfig,
    Flag,
    Layer,
    Segment,
    TypeStatus,
    Unit,
)


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: str
    types: list[Layer]
    type_status: TypeStatus
    speaker: str
    described_party: str


class TypeAttrOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entries: list[Entry]


def code_speaker(unit: Unit, doc_cfg: DocumentConfig, first_segment_text: str) -> str | None:
    """Return the speaker that explicit metadata gives, or None.

    Only a mapped speaker prefix or a single-speaker document counts.

    Args:
        unit: The unit.
        doc_cfg: The config of the unit's document.
        first_segment_text: The text of the unit's first sentence.

    Returns:
        The speaker's actor ID, or None if the metadata does not say.
    """
    prefix = speaker_prefix(first_segment_text, doc_cfg.speaker_prefixes)
    if prefix:
        return doc_cfg.speaker_prefixes[prefix]
    if doc_cfg.single_speaker:
        return doc_cfg.source_owner
    return None


def actor_list(cfg: CaseConfig) -> str:
    """Return the actor list for the prompt, with the two reserved IDs at the end."""
    lines = [f"- {aid}: {a.name}" for aid, a in cfg.actors.items()]
    lines.append(f"- {OTHER_ACTOR}: an identifiable actor who is not on this list")
    lines.append(f"- {UNCLEAR}: the text does not establish who")
    return "\n".join(lines)


def classify_paragraph(
    cfg: CaseConfig,
    llm: LLM,
    doc: Document,
    units: list[Unit],
    code_speakers: dict[str, str | None],
    log: list[dict],
) -> dict[str, Entry | None]:
    """Ask the model for the types, speaker, and described party of a paragraph's units.

    The prompt uses local IDs (S1, S2, ...) instead of global unit IDs. It then depends only on
    the paragraph's content, so a renumbering elsewhere in the case does not invalidate the
    cache. Entries with unknown IDs or actors, duplicates, or types that do not match the type
    status are dropped and logged.

    Args:
        cfg: The case config.
        llm: The model client.
        doc: The paragraph's document.
        units: The paragraph's units.
        code_speakers: The speaker set by code for each unit ID, or None.
        log: Receives one entry per problem.

    Returns:
        The checked entry for each unit ID, or None where there is no usable entry.
    """
    valid_actors = set(cfg.actors) | {OTHER_ACTOR, UNCLEAR}
    local = {u.id: f"S{i + 1}" for i, u in enumerate(units)}
    to_unit = {v: k for k, v in local.items()}
    listing = []
    for u in units:
        note = f"\nSpeaker set by code: {code_speakers[u.id]}" if code_speakers[u.id] else ""
        listing.append(f"Unit ID: {local[u.id]}{note}\nText: {u.text}")
    wanted = set(to_unit)

    def check(out: TypeAttrOut) -> None:
        got = [e.unit for e in out.entries]
        if sorted(got) != sorted(wanted):
            raise InvalidOutput(
                f"entries must cover exactly the unit IDs {sorted(wanted)}, got {got[:5]}"
            )

    try:
        out = llm.call(
            "type_attr_v1",
            {
                "actors": actor_list(cfg),
                "doc_name": doc.name,
                "source_owner": doc.source_owner,
                "provenance": doc.provenance or "none",
                "doc_text": doc.text,
                "units": "\n\n".join(listing),
            },
            TypeAttrOut,
            check,
        )
    except InvalidOutput as e:
        log.append({"units": [u.id for u in units], "problem": "classify_failed", "detail": str(e)})
        return {u.id: None for u in units}

    result: dict[str, Entry | None] = {u.id: None for u in units}
    seen: set[str] = set()
    for answered in out.entries:
        entry = answered.model_copy(update={"unit": to_unit.get(answered.unit, answered.unit)})
        problem = None
        if entry.unit not in local:
            problem = "unknown unit ID"
        elif entry.unit in seen:
            problem = "duplicate entry"
        elif entry.speaker not in valid_actors or entry.described_party not in valid_actors:
            problem = "unknown actor ID"
        elif (entry.type_status == "ok") != bool(entry.types):
            problem = "types do not match type_status"
        if problem:
            log.append({"unit": entry.unit, "problem": problem})
            continue
        seen.add(entry.unit)
        result[entry.unit] = entry
    for uid in set(local) - seen:
        log.append({"unit": uid, "problem": "missing entry"})
    return result


def normalized(text: str) -> str:
    """Return the text in lowercase, with runs of non-word characters as single spaces."""
    return re.sub(r"\W+", " ", text).strip().lower()


def group_duplicates(units: list[Unit]) -> None:
    """Mark exact duplicates by setting `duplicate_of` to the first unit with the same text.

    Units count as duplicates only with the same source owner and described party. Units with
    an unclear described party are never marked.
    """
    first: dict[tuple[str, str, str], str] = {}
    for u in units:
        if u.described_party == UNCLEAR:
            continue
        key = (normalized(u.text), u.source_owner, u.described_party)
        if key in first:
            u.duplicate_of = first[key]
        else:
            first[key] = u.id


def run(cfg: CaseConfig, llm: LLM, ingested: dict, extracted: dict) -> dict:
    """Set the types, speaker, described party, and side of every unit, then group duplicates.

    Args:
        cfg: The case config.
        llm: The model client.
        ingested: The output of the ingest step.
        extracted: The output of the extract step. Its units are changed in place.

    Returns:
        The units and the classification log.
    """
    docs = {d.id: d for d in ingested["documents"]}
    doc_cfgs = {d.id: d for d in cfg.documents}
    seg_by_id: dict[str, Segment] = {s.id: s for s in ingested["segments"]}
    units: list[Unit] = extracted["units"]
    log: list[dict] = []

    code_speakers: dict[str, str | None] = {}
    for u in units:
        first = seg_by_id[u.segments[0]]
        code_speakers[u.id] = code_speaker(
            u, doc_cfgs[u.doc], docs[u.doc].text[first.start : first.end]
        )

    by_para: dict[str, list[Unit]] = {}
    for u in units:
        by_para.setdefault(u.paragraph, []).append(u)
    with ThreadPoolExecutor(max_workers=cfg.llm.concurrency) as pool:
        results = list(
            pool.map(
                lambda us: classify_paragraph(cfg, llm, docs[us[0].doc], us, code_speakers, log),
                by_para.values(),
            )
        )
    entries: dict[str, Entry | None] = {}
    for paragraph_entries in results:
        entries.update(paragraph_entries)

    for u in units:
        entry = entries.get(u.id)
        speaker_by_code = code_speakers[u.id]
        if speaker_by_code:
            u.speaker, u.speaker_method = speaker_by_code, "code"
        if entry is None:
            u.type_status, u.types = "unclear", []
            u.described_party = UNCLEAR
            if not speaker_by_code:
                u.speaker = UNCLEAR
        else:
            if not speaker_by_code:
                u.speaker, u.speaker_method = entry.speaker, "llm"
            u.described_party = entry.described_party
            u.types, u.type_status = list(entry.types), entry.type_status

        u.is_report = u.speaker != u.source_owner or u.described_party != u.speaker
        u.side = cfg.side_of(u.described_party)
        if u.type_status == "unclear":
            u.flags.append(
                Flag(
                    kind="uncertain_type",
                    note="The type could not be determined. Check the passage.",
                )
            )
        if u.speaker == UNCLEAR or u.described_party == UNCLEAR:
            what = "whose view this is" if u.described_party == UNCLEAR else "who is speaking"
            u.flags.append(
                Flag(kind="ambiguous_attribution", note=f"The text does not establish {what}.")
            )

    group_duplicates(units)
    return {"units": units, "classify_log": log}
