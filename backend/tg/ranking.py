"""Rank the topics from the perspective of each party with six tiers. Code only.

A topic gets the highest tier it qualifies for ("we" is the chosen party):

1. Our position and their position conflict or show different preferences.
2. We have a position, they do not.
3. They have a position, we do not.
4. Facts are contested or norms diverge (a disagreement that is not between two positions) in
   a topic that holds positions.
5. Both have positions and none of them conflict.
6. No position from either party.

Within a tier, topics with statements from more distinct documents come first, then larger
topics. Only links with both statements inside the topic count.
"""

from __future__ import annotations

from .schema import DISAGREEMENT_LABELS, Link, Topic, TopicRank, Unit

TIER_NAMES = {
    1: "Conflict between positions",
    2: "We have a position, they do not",
    3: "They have a position, we do not",
    4: "Facts or norms disputed",
    5: "Both have positions, no conflict",
    6: "No position from either party",
}


def topic_tier(topic: Topic, units: dict[str, Unit], links: list[Link], us: str) -> tuple[int, str]:
    """Return the tier of one topic for party `us` ("A" or "B") and the reason in words."""
    them = "B" if us == "A" else "A"
    members = set(topic.units)
    party = [units[x] for x in topic.units if units[x].role == "party"]
    has_position = {
        side: any(u.side == side and "position" in u.types for u in party) for side in "AB"
    }
    inside = [x for x in links if x.a in members and x.b in members]
    disagreements = [x for x in inside if x.label in DISAGREEMENT_LABELS]
    between_positions = [
        x
        for x in disagreements
        if "position" in units[x.a].types and "position" in units[x.b].types
    ]
    if between_positions:
        conflicts = sum(1 for x in between_positions if x.label == "conflict")
        preferences = len(between_positions) - conflicts
        parts = []
        if conflicts:
            parts.append(f"{conflicts} conflicting position pair{'s' * (conflicts != 1)}")
        if preferences:
            parts.append(f"{preferences} different preference{'s' * (preferences != 1)}")
        return 1, ", ".join(parts)
    if has_position[us] and not has_position[them]:
        return 2, "we state a position, they state none"
    if has_position[them] and not has_position[us]:
        return 3, "they state a position, we state none"
    if disagreements and (has_position["A"] or has_position["B"]):
        n = len(disagreements)
        return 4, f"{n} disputed fact or norm pair{'s' * (n != 1)}"
    if has_position["A"] and has_position["B"]:
        agreements = sum(1 for x in inside if x.label == "agreement")
        return 5, f"both state positions, {agreements} agreeing pair{'s' * (agreements != 1)}"
    return 6, "no position from either party"


def run(
    topics: list[Topic],
    units: list[Unit],
    links: list[Link],
    role_card_docs: dict[str, list[str]],
) -> None:
    """Set `rank` and the role card highlight on every topic. The No topic group is not ranked.

    Args:
        topics: The topics, with `units` holding party statements and evidence.
        units: All units, with their role set.
        links: The labeled A-B pairs.
        role_card_docs: The role card document IDs per side. A topic with a statement from
            one gets that side in `role_card`.
    """
    by_id = {u.id: u for u in units}
    ranked = [t for t in topics if not t.no_topic]
    for t in ranked:
        docs = {by_id[x].doc for x in t.units}
        t.role_card = [side for side, ids in sorted(role_card_docs.items()) if docs & set(ids)]
    for us in ("A", "B"):
        scored = []
        for t in ranked:
            tier, reason = topic_tier(t, by_id, links, us)
            documents = len({by_id[x].doc for x in t.units})
            scored.append((tier, -documents, -len(t.units), t.id, t, reason, documents))
        scored.sort(key=lambda s: s[:4])
        for position, (tier, _, _, _, t, reason, documents) in enumerate(scored, 1):
            t.rank[us] = TopicRank(tier=tier, position=position, reason=reason, documents=documents)
