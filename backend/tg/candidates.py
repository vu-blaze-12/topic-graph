"""Step 5: choose which pairs to check. Code only.

Every pair in a topic and layer is checked. Only when a group would exceed the
fallback trigger does embedding similarity pick the top-k partners per unit. Statements in
the "No topic" group share no subject, so they are not paired.
"""

from __future__ import annotations

import numpy as np

from .schema import NO_TOPIC, CaseConfig, Unit

PARTY_SIDES = ("A", "B")
CONTEXT_SIDES = ("third", "shared")


def eligible(u: Unit) -> bool:
    """Tell whether a unit takes part in pairs: typed, not a duplicate, and with a side."""
    return u.type_status == "ok" and u.duplicate_of is None and u.side is not None


def run(cfg: CaseConfig, units: list[Unit], vectors: np.ndarray) -> dict:
    """Return the pairs to check per topic and layer, with the groups that used the fallback.

    Cross-party pairs are formed in every layer. Fact pairs also get context pairs (a party
    unit against a third or shared unit), and same-party pairs when the option is on. A pair
    is kept once per layer, with the first group that formed it.

    Args:
        cfg: The case config.
        units: The classified units with topics.
        vectors: The unit embeddings, one row per unit.

    Returns:
        The pairs, the topics where the fallback was used, and pair statistics.

    Raises:
        ValueError: An eligible unit has no topic.
    """
    index = {u.id: i for i, u in enumerate(units)}
    pairs: dict[tuple[str, str, str], str] = {}
    fallback_topics: set[str] = set()
    pairs_by_group: dict[str, int] = {}
    fallback_groups: list[dict[str, str]] = []
    stats = {"pairs_by_group": pairs_by_group, "fallback_groups": fallback_groups}

    def add(a: Unit, b: Unit, layer: str, group: str) -> None:
        """Record the pair under its IDs in document order, unless the layer already has it."""
        x, y = sorted((a.id, b.id), key=lambda i: index[i])
        pairs.setdefault((x, y, layer), group)

    by_topic_layer: dict[tuple[str, str], list[Unit]] = {}
    for u in units:
        if eligible(u):
            if u.topic is None:
                raise ValueError(f"unit {u.id} has no topic. Run the topics step first.")
            if u.topic == NO_TOPIC:
                continue
            for layer in u.types:
                by_topic_layer.setdefault((u.topic, layer), []).append(u)

    for (topic, layer), members in by_topic_layer.items():
        a_units = [u for u in members if u.side == "A"]
        b_units = [u for u in members if u.side == "B"]
        context = [u for u in members if u.side in CONTEXT_SIDES]
        groups: list[tuple[str, list[tuple[Unit, Unit]]]] = [
            ("cross_party", [(a, b) for a in a_units for b in b_units]),
        ]
        if layer == "fact":
            groups.append(("context", [(p, c) for p in a_units + b_units for c in context]))
            if cfg.options.same_party_links:
                same = [
                    (x, y)
                    for side in (a_units, b_units)
                    for i, x in enumerate(side)
                    for y in side[i + 1 :]
                ]
                groups.append(("same_party", same))
        for group, candidates in groups:
            if len(candidates) > cfg.thresholds.fallback_trigger_pairs:
                candidates = top_k(candidates, vectors, index, cfg.thresholds.fallback_k)
                fallback_topics.add(topic)
                fallback_groups.append({"topic": topic, "layer": layer, "group": group})
            for a, b in candidates:
                add(a, b, layer, group)

    out = [
        {"a": a, "b": b, "layer": layer, "group": group} for (a, b, layer), group in pairs.items()
    ]
    for p in out:
        pairs_by_group[p["group"]] = pairs_by_group.get(p["group"], 0) + 1
    return {"pairs": out, "fallback_topics": sorted(fallback_topics), "candidate_stats": stats}


def top_k(
    candidates: list[tuple[Unit, Unit]], vectors: np.ndarray, index: dict[str, int], k: int
) -> list[tuple[Unit, Unit]]:
    """Keep, for each first unit, its k most similar partners. Not a hard cap on the total."""
    by_first: dict[str, list[tuple[float, Unit, Unit]]] = {}
    for a, b in candidates:
        sim = float(vectors[index[a.id]] @ vectors[index[b.id]])
        by_first.setdefault(a.id, []).append((sim, a, b))
    kept: list[tuple[Unit, Unit]] = []
    for items in by_first.values():
        items.sort(key=lambda t: -t[0])
        kept.extend((a, b) for _, a, b in items[:k])
    return kept
