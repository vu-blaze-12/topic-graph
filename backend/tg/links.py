"""Label pairs of statements of the two parties before any clustering.

A party statement is a typed, non-duplicate statement that states the view of party A or B.
Each A statement is paired with its `pair_k` nearest B statements and each B statement with its
`pair_k` nearest A statements. When there are at most `all_pairs_cap` A-B pairs, all of them are
labeled instead, which also shows how many confirmed pairs the nearest-neighbour search finds.
"""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from pydantic import BaseModel, ConfigDict

from .llm import LLM, InvalidOutput
from .relations import context, party_label
from .schema import Assessed, CaseConfig, Document, Layer, Link, LinkLabel, Relation, Unit
from .topics import embed_texts

PARTNERS_PER_CALL = 12
LABELS: tuple[LinkLabel, ...] = (
    "conflict",
    "different_preference",
    "agreement",
    "unrelated",
    "unclear",
)


class LinkEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    partner: str
    label: LinkLabel


class LinkOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    labels: list[LinkEntry]


class ProposedPair(BaseModel):
    model_config = ConfigDict(extra="forbid")
    a: str
    b: str


class ProposeOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pairs: list[ProposedPair]


def is_party_statement(u: Unit) -> bool:
    """Return whether a unit states the view of party A or B and can be compared."""
    return u.side in ("A", "B") and u.type_status == "ok" and u.duplicate_of is None


def statement_vectors(
    cfg: CaseConfig, units: list[Unit], run_dir: Path, embed_on: str | None = None
) -> np.ndarray:
    """Return one normalized vector per unit in the configured space.

    "descriptor" embeds the descriptor, "text" the statement, and "both" averages the two.
    A unit without a descriptor uses its text in the descriptor space.

    Args:
        cfg: The case config.
        units: The units.
        run_dir: Folder of the run, where embeddings are cached.
        embed_on: Overrides `cfg.issues.embed_on`, for experiments.

    Returns:
        One row per unit.
    """
    space = embed_on or cfg.issues.embed_on
    text = embed_texts(cfg, [u.text for u in units], run_dir)
    if space == "text":
        return text
    desc = embed_texts(cfg, [u.descriptor or u.text for u in units], run_dir)
    if space == "descriptor":
        return desc
    both = text + desc
    return both / (np.linalg.norm(both, axis=1, keepdims=True) + 1e-12)


def candidate_pairs(
    a_vectors: np.ndarray, b_vectors: np.ndarray, k: int, all_pairs_cap: int
) -> list[tuple[int, int, float, bool]]:
    """Return the A-B index pairs to label, with their similarity and whether they are nearest.

    Args:
        a_vectors: Normalized vectors of the A statements.
        b_vectors: Normalized vectors of the B statements.
        k: How many nearest statements of the other party each statement is paired with.
        all_pairs_cap: Label all pairs when there are at most this many.

    Returns:
        (A index, B index, cosine similarity, is among the nearest) for each pair to label,
        ordered by A index and then by B index. The order does not depend on the embedding
        space, so the cached labels of a batch stay valid when the space changes.
    """
    if len(a_vectors) == 0 or len(b_vectors) == 0:
        return []
    sim = a_vectors @ b_vectors.T
    nearest: set[tuple[int, int]] = set()
    for i in range(sim.shape[0]):
        for j in np.argsort(-sim[i])[:k]:
            nearest.add((i, int(j)))
    for j in range(sim.shape[1]):
        for i in np.argsort(-sim[:, j])[:k]:
            nearest.add((int(i), j))
    if sim.size <= all_pairs_cap:
        chosen = {(i, j) for i in range(sim.shape[0]) for j in range(sim.shape[1])}
    else:
        chosen = nearest
    return sorted(
        ((i, j, float(sim[i, j]), (i, j) in nearest) for i, j in chosen),
        key=lambda p: (p[0], p[1]),
    )


def majority(ballots: list[LinkLabel]) -> LinkLabel:
    """Return the label more than half of the ballots agree on, otherwise "unclear"."""
    label, count = Counter(ballots).most_common(1)[0]
    return label if count * 2 > len(ballots) else "unclear"


def types_label(u: Unit) -> str:
    """Return the unit's types as text, e.g. "fact and position"."""
    return " and ".join(u.types) or "untyped"


def label_owner(
    cfg: CaseConfig,
    llm: LLM,
    docs: dict[str, Document],
    owner: Unit,
    partners: list[Unit],
    log: list[dict],
    vote: int = 1,
) -> dict[str, LinkLabel]:
    """Ask the model for the label of each pair of one A statement with some B statements.

    The prompt uses local IDs (P1, P2, ...) for the partners. Partners without a usable label
    get "unclear" and are logged.

    Args:
        cfg: The case config.
        llm: The model client.
        docs: The documents by ID.
        owner: The A statement.
        partners: The B statements, at most `PARTNERS_PER_CALL`.
        log: Receives one entry per problem.
        vote: The labeling pass. It is part of the "pair_v2" prompt, so each pass is a
            separate call and not a cache hit of the first.

    Returns:
        The label per partner unit ID.
    """
    local = {f"P{i + 1}": p for i, p in enumerate(partners)}
    listing = "\n".join(
        f'[{lid}] ({party_label(cfg, p)}, {types_label(p)}, from "{docs[p.doc].name}") "{p.text}"'
        for lid, p in local.items()
    )

    def check(out: LinkOut) -> None:
        got = sorted(e.partner for e in out.labels)
        if got != sorted(local):
            raise InvalidOutput(f"labels must cover exactly {sorted(local)}, got {got[:5]}")

    result: dict[str, LinkLabel] = {p.id: "unclear" for p in partners}
    prompt_id = cfg.issues.pair_prompt
    inputs = {"vote": vote} if prompt_id == "pair_v2" else {}
    try:
        out = llm.call(
            prompt_id,
            {
                **inputs,
                "owner_party": party_label(cfg, owner),
                "owner_types": types_label(owner),
                "owner_doc": docs[owner.doc].name,
                "owner_text": owner.text,
                "owner_context": context(docs[owner.doc], owner),
                "partners": listing,
            },
            LinkOut,
            check,
        )
    except InvalidOutput as e:
        log.append(
            {"owner": owner.id, "vote": vote, "problem": "pair_labels_failed", "detail": str(e)}
        )
        return result
    for e in out.labels:
        result[local[e.partner].id] = e.label
    return result


def propose_pairs(
    cfg: CaseConfig,
    llm: LLM,
    documents: list[Document],
    a_units: list[Unit],
    b_units: list[Unit],
    known: set[tuple[int, int]],
    log: list[dict],
) -> list[tuple[int, int]]:
    """Ask the model, which reads the whole case, for A-B pairs that may disagree.

    The prompt uses local IDs (A1, B1, ...). Code keeps only pairs of a known A and a known B
    statement and logs the rest. "propose_v2" lists the pairs in `known` and asks for others.

    Args:
        cfg: The case config.
        llm: The model client.
        documents: The ingested documents.
        a_units: The A statements.
        b_units: The B statements.
        known: The (A index, B index) pairs of the nearest-neighbour search.
        log: Receives one entry per dropped pair or failed call.

    Returns:
        (A index, B index) per proposed pair, without repeats, in the model's order.
    """
    a_ids = {f"A{i + 1}": i for i in range(len(a_units))}
    b_ids = {f"B{j + 1}": j for j in range(len(b_units))}
    names = {side: cfg.actors[cfg.parties[side]].name for side in ("A", "B")}
    inputs = {
        "party_a": names["A"],
        "party_b": names["B"],
        "documents": "\n\n".join(f"=== {d.name} ===\n{d.text}" for d in documents),
        "a_statements": "\n".join(f'[{k}] "{a_units[i].text}"' for k, i in a_ids.items()),
        "b_statements": "\n".join(f'[{k}] "{b_units[j].text}"' for k, j in b_ids.items()),
        "max_pairs": cfg.issues.propose_pairs,
    }
    if cfg.issues.propose_prompt == "propose_v2":
        inputs["known_pairs"] = " ".join(f"A{i + 1}-B{j + 1}" for i, j in sorted(known))
    try:
        out = llm.call(cfg.issues.propose_prompt, inputs, ProposeOut)
    except InvalidOutput as e:
        log.append({"problem": "propose_pairs_failed", "detail": str(e)})
        return []
    proposed: list[tuple[int, int]] = []
    for p in out.pairs[: cfg.issues.propose_pairs]:
        if p.a not in a_ids or p.b not in b_ids:
            log.append({"problem": "proposed_pair_unknown_id", "detail": f"{p.a} {p.b}"})
            continue
        pair = (a_ids[p.a], b_ids[p.b])
        if pair not in proposed:
            proposed.append(pair)
    return proposed


def run(
    cfg: CaseConfig, llm: LLM, documents: list[Document], units: list[Unit], run_dir: Path
) -> dict:
    """Pick and label the A-B pairs of the case.

    Args:
        cfg: The case config.
        llm: The model client.
        documents: The ingested documents.
        units: All units, with types, sides, and descriptors set.
        run_dir: Folder of the run, where embeddings are cached.

    Returns:
        The links, the number of A and B statements, whether all pairs were labeled, and the
        log of problems.
    """
    docs = {d.id: d for d in documents}
    party = [u for u in units if is_party_statement(u)]
    a_units = [u for u in party if u.side == "A"]
    b_units = [u for u in party if u.side == "B"]
    vectors = statement_vectors(cfg, a_units + b_units, run_dir)
    pairs = candidate_pairs(
        vectors[: len(a_units)],
        vectors[len(a_units) :],
        cfg.issues.pair_k,
        cfg.issues.all_pairs_cap,
    )
    log: list[dict] = []
    known = {(i, j) for i, j, _, _ in pairs}
    nearest_pairs = {(i, j) for i, j, _, is_nearest in pairs if is_nearest}
    proposed = set(
        propose_pairs(cfg, llm, documents, a_units, b_units, nearest_pairs, log)
        if cfg.issues.propose_pairs
        else []
    )
    extra = proposed - known
    jobs: list[tuple[Unit, list[Unit]]] = []
    for group in (
        [(i, j) for i, j, _, _ in pairs],
        sorted(extra),
    ):
        by_owner: dict[int, list[int]] = {}
        for i, j in group:
            by_owner.setdefault(i, []).append(j)
        for i, js in by_owner.items():
            for start in range(0, len(js), PARTNERS_PER_CALL):
                chunk = js[start : start + PARTNERS_PER_CALL]
                jobs.append((a_units[i], [b_units[j] for j in chunk]))
    similarity = vectors[: len(a_units)] @ vectors[len(a_units) :].T
    pairs += [(i, j, float(similarity[i, j]), False) for i, j in sorted(extra)]
    votes = cfg.issues.label_votes
    passes = [(owner, partners, v) for v in range(1, votes + 1) for owner, partners in jobs]
    with ThreadPoolExecutor(max_workers=cfg.llm.concurrency) as pool:
        results = list(
            pool.map(lambda p: label_owner(cfg, llm, docs, p[0], p[1], log, p[2]), passes)
        )
    given: dict[tuple[str, str], list[LinkLabel]] = {}
    for (owner, _, _), result in zip(passes, results, strict=True):
        for partner_id, label in result.items():
            given.setdefault((owner.id, partner_id), []).append(label)
    links = []
    for n, (i, j, sim, nearest) in enumerate(pairs, 1):
        ballots = given[(a_units[i].id, b_units[j].id)]
        links.append(
            Link(
                id=f"l{n}",
                a=a_units[i].id,
                b=b_units[j].id,
                label=majority(ballots),
                votes=ballots if votes > 1 else [],
                similarity=round(sim, 4),
                nearest=nearest,
                proposed=(i, j) in proposed,
            )
        )
    return {
        "links": links,
        "a_statements": len(a_units),
        "b_statements": len(b_units),
        "all_pairs": not extra and len(pairs) == len(a_units) * len(b_units) and len(pairs) > 0,
        "proposed_pairs": len(extra),
        "links_log": log,
    }


LAYER_ORDER: tuple[Layer, ...] = ("position", "norm", "fact")
GRAPH_LABELS: dict[str, dict[str, str]] = {
    "position": {
        "conflict": "conflicts",
        "different_preference": "different_preferences",
        "agreement": "compatible",
    },
    "norm": {"conflict": "diverges", "different_preference": "diverges", "agreement": "converges"},
    "fact": {"conflict": "contradicts", "agreement": "same_claim"},
}


def as_relations(found: list[Link], units: list[Unit]) -> tuple[list[Relation], list[Assessed]]:
    """Return the links as cross-party relations and checked partners for the topic graph.

    Every link is converted, also between statements of different types, so the graph can
    draw all of them. The relation's layer is the first shared type of position, norm, fact.
    Without a shared type it is the first of these either statement has. A layer that has no
    label for the link, such as a different preference between facts, is skipped for the next
    one. "unrelated" becomes no_relation.

    Args:
        found: The labeled links.
        units: All units.

    Returns:
        The relations and, per statement and layer, the partners it was checked against.
    """
    by_id = {u.id: u for u in units}
    rels: list[Relation] = []
    checked: dict[tuple[str, Layer], list[str]] = {}
    for x in found:
        shared = set(by_id[x.a].types) & set(by_id[x.b].types)
        either = set(by_id[x.a].types) | set(by_id[x.b].types)
        first: list[Layer] = [lay for lay in LAYER_ORDER if shared.intersection([lay])]
        rest: list[Layer] = [
            lay for lay in LAYER_ORDER if either.intersection([lay]) and lay not in first
        ]
        order = first + rest
        layer: Layer | None = None
        label: str | None = None
        for candidate in order:
            if x.label == "unrelated":
                layer, label = candidate, "no_relation"
            elif x.label == "unclear":
                layer, label = candidate, "unclear"
            elif x.label in GRAPH_LABELS[candidate]:
                layer, label = candidate, GRAPH_LABELS[candidate][x.label]
            if layer is not None:
                break
        if layer is None or label is None:
            continue
        rels.append(
            Relation(id=f"r{x.id}", a=x.a, b=x.b, layer=layer, group="cross_party", label=label)
        )
        checked.setdefault((x.a, layer), []).append(x.b)
        checked.setdefault((x.b, layer), []).append(x.a)
    assessed = [
        Assessed(unit=u, layer=layer, group="cross_party", candidates=c)
        for (u, layer), c in checked.items()
    ]
    return rels, assessed
