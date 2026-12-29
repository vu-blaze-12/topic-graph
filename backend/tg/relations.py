"""Step 6: label each checked pair. One LLM call per owner unit, layer, and group."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from pydantic import BaseModel, ConfigDict

from .llm import LLM, InvalidOutput
from .schema import (
    Assessed,
    CaseConfig,
    Document,
    Flag,
    Group,
    Layer,
    Relation,
    Unit,
    allowed_labels,
)

GROUP_NOTES = {
    "cross_party": (
        "a statement attributed to one negotiating party against statements attributed to the other"
    ),
    "context": (
        "a party's factual statement against background statements from other actors. "
        "This tests factual consistency, not agreement between parties."
    ),
    "same_party": "two factual statements attributed to the same party",
}
CONTEXT_CHARS = 300


class PairLabel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    partner: str
    label: str


class RelationOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    labels: list[PairLabel]


def owner_of(pair: dict, units: dict[str, Unit]) -> tuple[str, str]:
    """Return the owner and partner unit IDs of a pair.

    The owner is the A unit of a cross-party pair, the party unit of a context pair, and the
    first unit otherwise. One model call covers an owner and all its partners.

    Args:
        pair: A candidate pair with unit IDs `a` and `b` and its `group`.
        units: The units by ID.

    Returns:
        The owner's ID and the partner's ID.
    """
    a, b = units[pair["a"]], units[pair["b"]]
    if pair["group"] == "cross_party":
        return (a.id, b.id) if a.side == "A" else (b.id, a.id)
    if pair["group"] == "context":
        return (a.id, b.id) if a.side in ("A", "B") else (b.id, a.id)
    return a.id, b.id


def context(doc: Document, u: Unit) -> str:
    """Return the text around a unit, with the unit itself replaced by [STATEMENT]."""
    before = doc.text[max(0, u.start - CONTEXT_CHARS) : u.start].replace("\n", " ")
    after = doc.text[u.end : u.end + CONTEXT_CHARS].replace("\n", " ")
    return f"...{before}[STATEMENT]{after}..."


def party_label(cfg: CaseConfig, u: Unit) -> str:
    """Return "view of <actor name>" for the unit's described party."""
    actor = cfg.actors.get(u.described_party)
    name = actor.name if actor else u.described_party
    return f"view of {name}"


def label_group(
    cfg: CaseConfig,
    llm: LLM,
    docs: dict[str, Document],
    units: dict[str, Unit],
    owner: str,
    layer: Layer,
    group: Group,
    partners: list[str],
    log: list[dict],
) -> dict[str, str]:
    """Ask the model for the label of each pair of one owner unit, layer, and group.

    The prompt uses local IDs (P1, P2, ...) for the partners, so it does not depend on global
    unit numbering.

    Args:
        cfg: The case config.
        llm: The model client.
        docs: The documents by ID.
        units: The units by ID.
        owner: The owner unit's ID.
        layer: The layer of all pairs.
        group: The group of all pairs.
        partners: The partner unit IDs.
        log: Receives one entry per problem.

    Returns:
        The label per partner ID, "invalid" where there is no usable label.
    """
    allowed = allowed_labels(layer, group)
    owner_unit = units[owner]
    local = {p: f"P{i + 1}" for i, p in enumerate(partners)}
    to_unit = {v: k for k, v in local.items()}
    listing = "\n".join(
        f"[{local[p]}] ({party_label(cfg, units[p])}, "
        f'from "{docs[units[p].doc].name}") "{units[p].text}"'
        for p in partners
    )
    try:
        out = llm.call(
            "relation_v1",
            {
                "layer": layer,
                "group_note": GROUP_NOTES[group],
                "labels": ", ".join(allowed),
                "owner_id": "S",
                "owner_party": party_label(cfg, owner_unit),
                "owner_doc": docs[owner_unit.doc].name,
                "owner_text": owner_unit.text,
                "owner_context": context(docs[owner_unit.doc], owner_unit),
                "partners": listing,
            },
            RelationOut,
        )
    except InvalidOutput as e:
        log.append(
            {
                "owner": owner,
                "layer": layer,
                "group": group,
                "problem": "relations_failed",
                "detail": str(e),
            }
        )
        return {p: "invalid" for p in partners}

    result = {p: "invalid" for p in partners}
    seen: set[str] = set()
    for answered in out.labels:
        item = answered.model_copy(
            update={"partner": to_unit.get(answered.partner, answered.partner)}
        )
        if item.partner not in result or item.partner in seen or item.label not in allowed:
            log.append(
                {
                    "owner": owner,
                    "partner": item.partner,
                    "label": item.label,
                    "problem": "invalid entry",
                }
            )
            continue
        seen.add(item.partner)
        result[item.partner] = item.label
    return result


def run(
    cfg: CaseConfig, llm: LLM, docs: list[Document], units: list[Unit], pairs: list[dict]
) -> dict:
    """Label every candidate pair and record which partners each unit was checked against.

    Pairs without a usable label become "unclear" with an "abstained" flag.

    Args:
        cfg: The case config.
        llm: The model client.
        docs: The documents.
        units: The units.
        pairs: The candidate pairs of the candidates step.

    Returns:
        The relations, the assessed partners per unit, layer, and group, and the log.
    """
    doc_by_id = {d.id: d for d in docs}
    unit_by_id = {u.id: u for u in units}
    jobs: dict[tuple[str, Layer, Group], list[str]] = {}
    for p in pairs:
        owner, partner = owner_of(p, unit_by_id)
        jobs.setdefault((owner, p["layer"], p["group"]), []).append(partner)
    log: list[dict] = []

    with ThreadPoolExecutor(max_workers=cfg.llm.concurrency) as pool:
        results = list(
            pool.map(
                lambda job: label_group(
                    cfg, llm, doc_by_id, unit_by_id, job[0][0], job[0][1], job[0][2], job[1], log
                ),
                jobs.items(),
            )
        )

    relations: list[Relation] = []
    assessed: dict[tuple[str, Layer, Group], list[str]] = {}
    for ((owner, layer, group), partners), labels in zip(jobs.items(), results, strict=True):
        for partner in partners:
            label = labels[partner]
            flags = []
            if label == "invalid":
                label = "unclear"
                flags.append(
                    Flag(kind="abstained", note="Invalid model output. No label was assigned.")
                )
            elif label == "unclear":
                flags.append(
                    Flag(
                        kind="abstained",
                        note="The statements do not give enough evidence to decide.",
                    )
                )
            relations.append(
                Relation(
                    id=f"r{len(relations) + 1}",
                    a=owner,
                    b=partner,
                    layer=layer,
                    group=group,
                    label=label,
                    flags=flags,
                )
            )
            assessed.setdefault((owner, layer, group), []).append(partner)
            assessed.setdefault((partner, layer, group), []).append(owner)
    return {
        "relations": relations,
        "assessed": [
            Assessed(unit=unit, layer=layer, group=group, candidates=checked)
            for (unit, layer, group), checked in assessed.items()
        ],
        "relations_log": log,
    }
