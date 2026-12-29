"""Relations-first topics: cluster the party statements and pick the parameters by the links.

The steps:

1. Cluster only the statements that state the view of party A or B (`links.is_party_statement`),
   A statements first, then B, each in document order. k-means and Louvain depend on this
   order, so it is fixed.
2. Try every setting in `settings_grid`. A setting is usable when it gives `min_topics` to
   `max_topics` topics, puts at most `max_no_topic_share` of the party statements in no
   topic, and no topic holds more than `max_topic_share` of them. Groups below
   `min_topic_size` go to no topic. Louvain clusters a graph of each statement's five nearest
   statements plus the confirmed links, so it is the one method that sees the links. Only
   confirmed links (conflict, different preference, agreement) from the nearest-neighbour
   search count, so a label between statements on different matters does
   not decide the clustering. With `selection_rule` "most_links", take the usable setting
   that keeps the most links inside one topic, ties to more topics with a disagreement. With
   "most_contested", take the usable setting with the most topics holding a disagreement,
   among those that keep at least 80% of the best coverage.
3. A statement linked to statements in two or more other topics, and to none in its own,
   moves to the topic of its strongest link: a disagreement between two positions first, then
   any disagreement, then an agreement, and on a tie the most similar partner. A statement
   whose partners all sit in one other topic stays, so one statement linked to many others
   does not pull them all into one topic. A move that would leave a topic below
   `min_topic_size` is skipped.
4. A party statement with a confirmed link to a statement in another topic is also listed in
   that topic as linked, so the topic shows the link. It keeps its own topic. Linked entries
   are not counted in the sizes, the link coverage, or the ranking.
5. With `outlier_max_cos` set, a party statement without any confirmed link goes to no topic
   when its cosine similarity to its topic's centroid is below that value. A statement with a
   link never does, because in no topic it would lose its link. A move that would leave a
   topic below `min_topic_size` is skipped.
6. A third-party statement becomes evidence of the topic it is closest to, if the cosine
   similarity to the topic's centroid is at least `evidence_min_cos`. With
   `review_background`, the model also checks each typed third-party statement against the
   named topics (`tg/review.py`), and one it places in a topic becomes evidence there. All
   others go to the background.
7. With `link_evidence`, each evidence statement is tied to at most one party statement of its
   topic that it supports or contradicts (`tg/evidence_links.py`).
"""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import evidence_links, review
from .links import is_party_statement, statement_vectors
from .llm import LLM
from .schema import (
    CONFIRMED_LABELS,
    DISAGREEMENT_LABELS,
    NO_TOPIC,
    NO_TOPIC_NAME,
    CaseConfig,
    Document,
    EvidenceLink,
    Link,
    Topic,
    Unit,
)
from .topics import OUTLIER, assign_issues, cluster_hdbscan, cluster_kmeans, name_topic

NEIGHBOURS = 5
LOUVAIN_RESOLUTIONS = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0]
WARD_DISTANCES = [round(x, 2) for x in np.arange(0.6, 2.81, 0.1)]
KMEANS_MAX_DISTANCES: list[float | None] = [None, 0.8, 0.9, 1.0]
HDBSCAN_MIN_SIZES = [2, 3, 4, 5]


def settings_grid(min_topics: int, max_topics: int) -> list[dict]:
    """Return every clustering setting the search tries."""
    grid: list[dict] = [{"method": "agglomerative", "distance": d} for d in WARD_DISTANCES]
    grid += [
        {"method": "kmeans", "k": k, "max_distance": md}
        for k in range(min_topics, max_topics + 1)
        for md in KMEANS_MAX_DISTANCES
    ]
    grid += [{"method": "hdbscan", "min_size": m} for m in HDBSCAN_MIN_SIZES]
    grid += [{"method": "louvain", "resolution": r} for r in LOUVAIN_RESOLUTIONS]
    return grid


def cluster_louvain(
    vectors: np.ndarray, pairs: list[tuple[int, int, str]], resolution: float
) -> np.ndarray:
    """Return Louvain communities of the nearest-neighbour graph plus the confirmed links.

    Each statement is joined to its `NEIGHBOURS` most similar statements with the cosine
    similarity as weight. Each confirmed link adds a weight of 1.
    """
    import networkx as nx

    sim = vectors @ vectors.T
    graph = nx.Graph()
    graph.add_nodes_from(range(len(vectors)))
    for i in range(len(vectors)):
        for j in np.argsort(-sim[i])[1 : NEIGHBOURS + 1]:
            weight = max(float(sim[i, j]), 0.0)
            current = graph.get_edge_data(i, int(j), {"weight": 0.0})["weight"]
            graph.add_edge(i, int(j), weight=max(current, weight))
    for i, j, _ in pairs:
        current = graph.get_edge_data(i, j, {"weight": 0.0})["weight"]
        graph.add_edge(i, j, weight=current + 1.0)
    labels = np.zeros(len(vectors), dtype=int)
    communities = nx.community.louvain_communities(
        graph, weight="weight", resolution=resolution, seed=0
    )
    for c, members in enumerate(communities):
        for i in members:
            labels[i] = c
    return labels


def cluster_labels(
    setting: dict, vectors: np.ndarray, pairs: list[tuple[int, int, str]] | None = None
) -> np.ndarray:
    """Return a cluster label per vector for one setting, with `OUTLIER` for outliers.

    `pairs` are the confirmed links, used only by Louvain.
    """
    if len(vectors) < 2:
        return np.full(len(vectors), OUTLIER, dtype=int)
    if setting["method"] == "louvain":
        return cluster_louvain(vectors, pairs or [], setting["resolution"])
    if setting["method"] == "kmeans":
        return cluster_kmeans(vectors, setting["k"], setting["max_distance"])
    if setting["method"] == "hdbscan":
        return cluster_hdbscan(vectors, setting["min_size"], 5)
    from sklearn.cluster import AgglomerativeClustering

    model = AgglomerativeClustering(
        n_clusters=None,  # pyright: ignore[reportArgumentType]
        distance_threshold=setting["distance"],
        linkage="ward",
    )
    return model.fit_predict(vectors)


def groups_of(labels: np.ndarray, min_size: int = 3) -> list[int]:
    """Return a topic index per statement, -1 for no topic, with groups below `min_size` dropped.

    Topics are numbered largest first, ties by first statement.
    """
    members: dict[int, list[int]] = {}
    for i, label in enumerate(labels):
        if label != OUTLIER:
            members.setdefault(int(label), []).append(i)
    kept = sorted(
        (g for g in members.values() if len(g) >= min_size),
        key=lambda g: (-len(g), g[0]),
    )
    topic_of = [-1] * len(labels)
    for t, g in enumerate(kept):
        for i in g:
            topic_of[i] = t
    return topic_of


def link_pairs(links: list[Link], index: dict[str, int]) -> list[tuple[int, int, str]]:
    """Return the confirmed links as (statement index, statement index, label).

    Only links from the nearest-neighbour search or from the model's proposals count. When all
    A-B pairs were labeled, the others are left out, so all cases use the same kind of links.
    """
    return [
        (index[x.a], index[x.b], x.label)
        for x in links
        if x.label in CONFIRMED_LABELS
        and (x.nearest or x.proposed)
        and x.a in index
        and x.b in index
    ]


def measure(topic_of: list[int], pairs: list[tuple[int, int, str]]) -> dict:
    """Return the size and link figures of one assignment of statements to topics.

    Args:
        topic_of: The topic index per statement, -1 for no topic.
        pairs: The confirmed links.

    Returns:
        Topics, statements in no topic, links kept in one topic and their share, and the
        number of topics holding at least one disagreement.
    """
    topics = {t for t in topic_of if t >= 0}
    kept = [
        (i, j, label) for i, j, label in pairs if topic_of[i] >= 0 and topic_of[i] == topic_of[j]
    ]
    contested = {topic_of[i] for i, _, label in kept if label in DISAGREEMENT_LABELS}
    return {
        "topics": len(topics),
        "largest": max((topic_of.count(t) for t in topics), default=0),
        "no_topic": sum(1 for t in topic_of if t < 0),
        "links_kept": len(kept),
        "coverage": round(len(kept) / len(pairs), 4) if pairs else 0.0,
        "contested_topics": len(contested),
    }


def failed_limits(m: dict, n: int, cfg: CaseConfig) -> list[str]:
    """Return the limits an assignment misses, in words, empty when it meets them all."""
    s = cfg.issues
    failed = []
    if m["topics"] < s.min_topics:
        failed.append("too few topics")
    if m["topics"] > s.max_topics:
        failed.append("too many topics")
    if m["no_topic"] > s.max_no_topic_share * n:
        failed.append("too many in no topic")
    if m["largest"] > s.max_topic_share * n:
        failed.append("one topic too large")
    return failed


def usable(m: dict, n: int, cfg: CaseConfig) -> bool:
    """Return whether an assignment meets the topic and no-topic limits."""
    return not failed_limits(m, n, cfg)


def violation(m: dict, n: int, cfg: CaseConfig) -> float:
    """Return how far an assignment is from the limits, 0 when it meets them."""
    s = cfg.issues
    too_few = max(0, s.min_topics - m["topics"]) / s.min_topics
    too_many = max(0, m["topics"] - s.max_topics) / s.max_topics
    excess = max(0.0, m["no_topic"] / max(n, 1) - s.max_no_topic_share)
    too_large = max(0.0, m["largest"] / max(n, 1) - s.max_topic_share)
    return too_few + too_many + excess + too_large


def search(cfg: CaseConfig, vectors: np.ndarray, pairs: list[tuple[int, int, str]]) -> dict:
    """Try every setting and pick one by the rule in the module docstring.

    When no setting meets the limits, the one closest to them is taken and `usable` is False.

    Args:
        cfg: The case config.
        vectors: The vectors of the party statements.
        pairs: The confirmed links between them.

    Returns:
        The chosen setting with its figures, the figures of every setting, and the setting the
        other selection rule would pick.
    """
    n = len(vectors)
    rows = []
    for setting in settings_grid(cfg.issues.min_topics, cfg.issues.max_topics):
        topic_of = groups_of(cluster_labels(setting, vectors, pairs), cfg.issues.min_topic_size)
        m = measure(topic_of, pairs)
        failed = failed_limits(m, n, cfg)
        rows.append(
            {"setting": setting, **m, "usable": not failed, "failed": failed, "topic_of": topic_of}
        )
    candidates = [r for r in rows if r["usable"]]
    if candidates:
        chosen = max(candidates, key=lambda r: (r["coverage"], r["contested_topics"], r["topics"]))
    else:
        chosen = min(rows, key=lambda r: (violation(r, n, cfg), -r["coverage"]))
    best_coverage = max((r["coverage"] for r in candidates), default=0.0)
    covered = [r for r in candidates if r["coverage"] >= 0.8 * best_coverage]
    most_contested = (
        max(covered, key=lambda r: (r["contested_topics"], r["coverage"], r["topics"]))
        if covered
        else None
    )
    alternative = chosen
    if cfg.issues.selection_rule == "most_contested" and most_contested is not None:
        chosen, alternative = most_contested, chosen
    elif most_contested is not None:
        alternative = most_contested

    def public(r: dict | None) -> dict | None:
        return None if r is None else {k: v for k, v in r.items() if k != "topic_of"}

    return {
        "chosen": public(chosen),
        "topic_of": chosen["topic_of"],
        "alternative": public(alternative),
        "settings": [public(r) for r in rows],
        "statements": n,
        "confirmed_links": len(pairs),
    }


def link_strength(label: str, a: Unit, b: Unit) -> int:
    """Return the order of a link for moving statements: 0 is the strongest."""
    if label in DISAGREEMENT_LABELS:
        return 0 if "position" in a.types and "position" in b.types else 1
    return 2


def join_linked(
    topic_of: list[int],
    units: list[Unit],
    pairs: list[tuple[int, int, str]],
    similarity: dict[tuple[int, int], float],
    min_size: int = 3,
) -> tuple[list[int], int]:
    """Move statements linked across several topics to their strongest link, as in step 3.

    The decision uses the topics before any move, so the order of statements does not matter.

    Args:
        topic_of: The topic index per statement, -1 for no topic.
        units: The party statements, in the same order.
        pairs: The confirmed links.
        similarity: The similarity of each linked pair, keyed by (index, index) both ways.
        min_size: A move that would leave a topic with fewer statements is skipped.

    Returns:
        The new topic per statement and the number of moved statements.
    """
    before = list(topic_of)
    after = list(topic_of)
    partners: dict[int, list[tuple[int, int, float]]] = {}
    for i, j, label in pairs:
        strength = link_strength(label, units[i], units[j])
        partners.setdefault(i, []).append((j, strength, similarity[(i, j)]))
        partners.setdefault(j, []).append((i, strength, similarity[(i, j)]))
    moved = 0
    size = {t: before.count(t) for t in set(before) if t >= 0}
    for i, linked in sorted(partners.items()):
        topics = {before[j] for j, _, _ in linked if before[j] >= 0}
        if before[i] in topics or len(topics) < 2:
            continue
        if before[i] >= 0 and size[before[i]] - 1 < min_size:
            continue
        if before[i] >= 0:
            size[before[i]] -= 1
        _, _, best = min((s, -sim, j) for j, s, sim in linked if before[j] >= 0)
        after[i] = before[best]
        moved += 1
    return after, moved


def add_linked(
    topics: list[Topic],
    party: list[Unit],
    topic_of: list[int],
    links: list[Link],
    index: dict[str, int],
) -> int:
    """List each party statement in the other topics it has a confirmed link into, as in step 4.

    All confirmed links count here, not only the nearest ones, so a topic shows every link of
    its statements.

    Returns:
        The number of linked entries added.
    """
    added = 0
    for x in links:
        if x.label not in CONFIRMED_LABELS or x.a not in index or x.b not in index:
            continue
        ta, tb = topic_of[index[x.a]], topic_of[index[x.b]]
        if ta < 0 or tb < 0 or ta == tb:
            continue
        for unit, topic in ((party[index[x.a]], topics[tb]), (party[index[x.b]], topics[ta])):
            if unit.id not in topic.linked:
                topic.linked.append(unit.id)
                added += 1
    return added


def topic_fit(topic_of: list[int], vectors: np.ndarray) -> dict[int, float]:
    """Return the cosine similarity of each statement in a topic to that topic's centroid."""
    centers = centroids(vectors, topic_of, max(topic_of, default=-1) + 1)
    return {i: float(vectors[i] @ centers[t]) for i, t in enumerate(topic_of) if t >= 0}


def drop_outliers(
    topic_of: list[int],
    fit: dict[int, float],
    linked: set[int],
    max_cos: float,
    min_size: int = 3,
) -> list[int]:
    """Return the statements that go to no topic under step 5, weakest fit first.

    Args:
        topic_of: The topic index per statement, -1 for no topic. Changed in place.
        fit: The similarity of each statement to its topic's centroid, from `topic_fit`.
        linked: The statements with at least one confirmed link.
        max_cos: A statement below this similarity to its topic's centroid is an outlier.
        min_size: A move that would leave a topic with fewer statements is skipped.

    Returns:
        The indices of the moved statements.
    """
    size = {t: topic_of.count(t) for t in set(topic_of) if t >= 0}
    moved = []
    for cos, i in sorted((cos, i) for i, cos in fit.items()):
        t = topic_of[i]
        if cos >= max_cos or i in linked or size[t] - 1 < min_size:
            continue
        topic_of[i] = -1
        size[t] -= 1
        moved.append(i)
    return moved


def centroids(vectors: np.ndarray, topic_of: list[int], count: int) -> np.ndarray:
    """Return the normalized centroid of each topic's statements."""
    out = np.zeros((count, vectors.shape[1]))
    for t in range(count):
        members = [i for i, x in enumerate(topic_of) if x == t]
        c = vectors[members].mean(axis=0)
        out[t] = c / (np.linalg.norm(c) or 1.0)
    return out


def run(
    cfg: CaseConfig,
    llm: LLM,
    documents: list[Document],
    units: list[Unit],
    links: list[Link],
    run_dir: Path,
) -> dict:
    """Build the topics of the relations-first pipeline.

    Args:
        cfg: The case config.
        llm: The model client, for the topic names and the background review.
        documents: The ingested documents, for the background review.
        units: All units. Their topic and role are set in place.
        links: The labeled A-B pairs.
        run_dir: Folder of the run, where embeddings are cached.

    Returns:
        The topics (with the No topic group last), the background unit IDs, the selection
        record (the limits, the chosen setting, all tried settings, and the effect of steps
        3 to 6), the review verdict and similarity per third-party statement, the log of
        failed review batches, the topic fit of each party statement without a link, and the
        evidence links with the log of their failed passes.
    """
    party = [u for side in "AB" for u in units if is_party_statement(u) and u.side == side]
    others = [u for u in units if not is_party_statement(u)]
    index = {u.id: i for i, u in enumerate(party)}
    vectors = statement_vectors(cfg, party, run_dir)
    pairs = link_pairs(links, index)
    found = search(cfg, vectors, pairs)
    similarity = {}
    for x in links:
        if x.a in index and x.b in index:
            similarity[(index[x.a], index[x.b])] = x.similarity
            similarity[(index[x.b], index[x.a])] = x.similarity
    topic_of, moved = join_linked(
        found["topic_of"], party, pairs, similarity, cfg.issues.min_topic_size
    )
    linked = {
        index[u] for x in links if x.label in CONFIRMED_LABELS for u in (x.a, x.b) if u in index
    }
    fit = topic_fit(topic_of, vectors)
    unlinked_fit = [
        {"unit": party[i].id, "cos": round(cos, 4)} for i, cos in fit.items() if i not in linked
    ]
    outliers: list[int] = []
    if cfg.issues.outlier_max_cos is not None:
        outliers = drop_outliers(
            topic_of, fit, linked, cfg.issues.outlier_max_cos, cfg.issues.min_topic_size
        )
    used = sorted({t for t in topic_of if t >= 0}, key=lambda t: (-topic_of.count(t), t))
    renumber = {t: n for n, t in enumerate(used)}
    topic_of = [renumber.get(t, -1) for t in topic_of]
    after = measure(topic_of, pairs)

    topics = [Topic(id=f"t{n + 1}", name="", units=[]) for n in range(len(used))]
    for i, (u, t) in enumerate(zip(party, topic_of, strict=True)):
        u.role = "party"
        u.outlier = i in outliers
        u.topic = topics[t].id if t >= 0 else NO_TOPIC
        if t >= 0:
            topics[t].units.append(u.id)

    if topics:
        assign_issues(
            cfg,
            topics,
            [u for u, t in zip(party, topic_of, strict=True) if t >= 0],
            vectors[[i for i, t in enumerate(topic_of) if t >= 0]],
        )
    copies = add_linked(topics, party, topic_of, links, index)
    by_id = {u.id: u for u in units}
    with ThreadPoolExecutor(max_workers=cfg.llm.concurrency) as pool:
        names = list(
            pool.map(
                lambda tn: name_topic(
                    llm, [by_id[x] for x in tn[1].units if by_id[x].role == "party"], tn[0]
                ),
                enumerate(topics, 1),
            )
        )
    for t, out in zip(topics, names, strict=True):
        t.name = out.name

    typed = (
        [u for u in others if u.type_status == "ok" and u.duplicate_of is None] if topics else []
    )
    verdicts: dict[str, str] = {}
    review_log: list[dict] = []
    if cfg.issues.review_background and typed:
        verdicts, review_log = review.run(cfg, llm, documents, topics, by_id, typed)
    other_vectors = statement_vectors(cfg, typed, run_dir) if typed else np.zeros((0, 1))
    centers = centroids(vectors, topic_of, len(topics)) if topics else np.zeros((0, 1))
    topic_by_id = {t.id: t for t in topics}
    nearest: dict[str, tuple[str, float]] = {}
    for u, v in zip(typed, other_vectors, strict=True):
        sims = centers @ v
        best = int(np.argmax(sims))
        nearest[u.id] = (topics[best].id, float(sims[best]))
    background: list[str] = []
    reviewed: list[dict] = []
    for u in others:
        u.role, u.topic, u.placed_by = "background", None, None
        if u.id in nearest:
            near, cos = nearest[u.id]
            verdict = verdicts.get(u.id)
            reviewed.append({"unit": u.id, "nearest": near, "cos": round(cos, 4), "model": verdict})
            if cos >= cfg.issues.evidence_min_cos:
                u.role, u.topic, u.placed_by = "evidence", near, "similarity"
            elif verdict is not None and verdict != review.NONE:
                u.role, u.topic, u.placed_by = "evidence", verdict, "model"
        if u.role == "evidence" and u.topic is not None:
            topic_by_id[u.topic].units.append(u.id)
            topic_by_id[u.topic].evidence.append(u.id)
        else:
            background.append(u.id)

    support: list[EvidenceLink] = []
    support_log: list[dict] = []
    if cfg.issues.link_evidence:
        support, support_log = evidence_links.run(cfg, llm, topics, by_id)
    leftover = [u.id for u, t in zip(party, topic_of, strict=True) if t < 0]
    if leftover:
        topics.append(Topic(id=NO_TOPIC, name=NO_TOPIC_NAME, units=leftover, no_topic=True))

    model_agrees = sum(
        1
        for r in reviewed
        if r["cos"] >= cfg.issues.evidence_min_cos and r["model"] == r["nearest"]
    )
    selection = {
        "limits": {
            "min_topics": cfg.issues.min_topics,
            "max_topics": cfg.issues.max_topics,
            "min_topic_size": cfg.issues.min_topic_size,
            "max_topic_share": cfg.issues.max_topic_share,
            "max_no_topic_share": cfg.issues.max_no_topic_share,
            "selection_rule": cfg.issues.selection_rule,
            "contested_within": 0.8,
            "outlier_max_cos": cfg.issues.outlier_max_cos,
            "evidence_min_cos": cfg.issues.evidence_min_cos,
        },
        "rule": (
            f"{cfg.issues.selection_rule.replace('_', ' ')}, within "
            f"{cfg.issues.min_topics}-{cfg.issues.max_topics} topics and at most "
            f"{cfg.issues.max_no_topic_share:.0%} of party statements in no topic"
        ),
        "embed_on": cfg.issues.embed_on,
        "statements": found["statements"],
        "confirmed_links": found["confirmed_links"],
        "chosen": found["chosen"],
        "alternative": found["alternative"],
        "after_joining": {**after, "moved": moved},
        "outliers": len(outliers),
        "linked_copies": copies,
        "evidence": sum(len(t.evidence) for t in topics),
        "evidence_by_model": sum(1 for u in others if u.placed_by == "model"),
        "background": len(background),
        "reviewed": len(verdicts),
        "similar_and_model_agrees": model_agrees,
        "evidence_links": dict(Counter(x.label for x in support)),
        "evidence_similarity": sorted(r["cos"] for r in reviewed),
        "settings": found["settings"],
    }
    return {
        "topics": topics,
        "background": background,
        "selection": selection,
        "review": reviewed,
        "review_log": review_log,
        "unlinked_fit": unlinked_fit,
        "evidence_links": support,
        "evidence_link_log": support_log,
    }
