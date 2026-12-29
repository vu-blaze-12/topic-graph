"""Step 4: embed units, cluster them into topics, flag uncertain membership, name topics."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from pydantic import BaseModel, ConfigDict

from .llm import LLM, InvalidOutput
from .schema import NO_TOPIC, NO_TOPIC_NAME, CaseConfig, Flag, Topic, Unit

MAX_NAME_MEMBERS = 15
MAX_NAME_WORDS = 6


class TopicName(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    shared_subject: bool


PREFIX = re.compile(r"^\s*[^:\n]{1,20}:\s+")


def embed(cfg: CaseConfig, units: list[Unit], run_dir: Path) -> np.ndarray:
    """Return normalized embeddings of the units, cached by model and text.

    Speaker prefixes ("E: ") are dropped before embedding, so short turns do not group by form.

    Args:
        cfg: The case config.
        units: The units to embed.
        run_dir: Folder of the run, where the embeddings are cached.

    Returns:
        One row per unit.
    """
    return embed_texts(cfg, [u.text for u in units], run_dir)


def embed_texts(cfg: CaseConfig, texts: list[str], run_dir: Path) -> np.ndarray:
    """Return normalized embeddings of texts, cached by model and texts.

    Speaker prefixes ("E: ") are dropped before embedding, so short turns do not group by form.

    Args:
        cfg: The case config.
        texts: The texts to embed.
        run_dir: Folder of the run, where the embeddings are cached.

    Returns:
        One row per text.
    """
    from sentence_transformers import SentenceTransformer

    cleaned = [PREFIX.sub("", text) for text in texts]
    key = hashlib.sha256(("\n\x00".join([cfg.embedding_model, *cleaned])).encode()).hexdigest()
    path = run_dir / f"embeddings_{key[:16]}.npy"
    if path.exists():
        return np.load(path)
    if not cleaned:
        return np.zeros((0, 768), dtype=np.float32)
    model = SentenceTransformer(cfg.embedding_model)
    vectors = model.encode(cleaned, normalize_embeddings=True, show_progress_bar=False)
    np.save(path, vectors)
    return vectors


OUTLIER = -1


def cluster(cfg: CaseConfig, vectors: np.ndarray) -> np.ndarray:
    """Return a cluster label per vector, with `OUTLIER` for a vector that fits no cluster.

    The method is `cluster_method`. Agglomerative clustering never gives outliers itself.
    Ward linkage on normalized vectors (Euclidean, monotone in cosine) gives even topics.
    Average linkage put 104 of 312 Sim 1 statements into one topic that mixed several issues.
    HDBSCAN on all 768 dimensions put most Sim 1 statements into one cluster or into the
    outliers, so its vectors are reduced with PCA first.
    """
    th = cfg.thresholds
    if th.cluster_method == "hdbscan":
        return cluster_hdbscan(vectors, max(2, th.min_topic_size), th.hdbscan_dims)
    if th.cluster_method == "kmeans":
        assert th.max_topics is not None
        return cluster_kmeans(vectors, th.max_topics, th.kmeans_max_distance)
    if len(vectors) < 2:
        return np.zeros(len(vectors), dtype=int)
    from sklearn.cluster import AgglomerativeClustering

    model = AgglomerativeClustering(
        n_clusters=None,  # pyright: ignore[reportArgumentType]
        distance_threshold=th.cluster_distance,
        metric="euclidean" if th.cluster_linkage == "ward" else "cosine",
        linkage=th.cluster_linkage,
    )
    return model.fit_predict(vectors)


def cluster_hdbscan(vectors: np.ndarray, min_size: int, dims: int | None) -> np.ndarray:
    """Return HDBSCAN labels, after a PCA reduction to `dims` dimensions and renormalization.

    With fewer vectors than `min_size` every vector is an outlier.
    """
    if len(vectors) < min_size:
        return np.full(len(vectors), OUTLIER, dtype=int)
    from sklearn.cluster import HDBSCAN
    from sklearn.decomposition import PCA

    reduced = vectors
    if dims is not None and dims < min(vectors.shape):
        reduced = PCA(n_components=dims, random_state=0).fit_transform(vectors)
        reduced = reduced / (np.linalg.norm(reduced, axis=1, keepdims=True) + 1e-12)
    model = HDBSCAN(min_cluster_size=min_size, copy=True)  # pyright: ignore[reportArgumentType]
    return model.fit_predict(reduced)


def cluster_kmeans(vectors: np.ndarray, k: int, max_distance: float | None) -> np.ndarray:
    """Return k-means labels. A vector farther than `max_distance` from its center is an outlier."""
    if len(vectors) == 0:
        return np.zeros(0, dtype=int)
    from sklearn.cluster import KMeans

    model = KMeans(n_clusters=min(k, len(vectors)), n_init=10, random_state=0)  # pyright: ignore[reportArgumentType]
    labels = np.asarray(model.fit_predict(vectors)).copy()
    if max_distance is not None:
        distances = np.linalg.norm(vectors - model.cluster_centers_[labels], axis=1)
        labels[distances > max_distance] = OUTLIER
    return labels


def limit_groups(
    labels: np.ndarray, min_size: int, max_topics: int | None
) -> tuple[list[list[int]], list[dict]]:
    """Return the groups that become topics, largest first, and a log of what was dropped.

    A group smaller than `min_size` is dropped. Of the rest, only the `max_topics` largest
    are kept. Ties are ordered by first index.

    Args:
        labels: The cluster label per unit, with `OUTLIER` for outliers.
        min_size: The smallest group that is a topic.
        max_topics: The most topics to keep, or None for no limit.

    Returns:
        The unit indices of each kept group, and one log entry per reason units were dropped.
    """
    groups: dict[int, list[int]] = {}
    outliers = 0
    for i, label in enumerate(labels):
        if label == OUTLIER:
            outliers += 1
        else:
            groups.setdefault(int(label), []).append(i)
    ordered = sorted(groups.values(), key=lambda idx: (-len(idx), idx[0]))
    big = [g for g in ordered if len(g) >= min_size]
    small = [g for g in ordered if len(g) < min_size]
    kept = big if max_topics is None else big[:max_topics]
    beyond = [] if max_topics is None else big[max_topics:]
    log = []
    for rule, count, dropped in (
        ("outlier", outliers, None),
        ("below_min_topic_size", sum(map(len, small)), len(small)),
        ("beyond_max_topics", sum(map(len, beyond)), len(beyond)),
    ):
        if count:
            log.append({"rule": rule, "units": count, **({"groups": dropped} if dropped else {})})
    return kept, log


def name_topic(llm: LLM, members: list[Unit], number: int) -> TopicName:
    """Ask the model for a topic name of one to five words.

    The prompt asks for at most five words. A name of up to `MAX_NAME_WORDS` is accepted,
    because a six-word name is still a usable label and the fallback name says nothing.

    Without a usable answer the topic is called "Topic <number>" and counts as having a
    shared subject, so it is kept.

    Args:
        llm: The model client.
        members: The topic's units. Only the first `MAX_NAME_MEMBERS` go into the prompt.
        number: The topic's position, used in the fallback name.

    Returns:
        The name and whether the members share a subject.
    """
    listing = "\n".join(f"- {u.text}" for u in members[:MAX_NAME_MEMBERS])

    def check(out: TopicName) -> None:
        if not out.name.strip() or len(out.name.split()) > MAX_NAME_WORDS:
            raise InvalidOutput(f"topic name must have one to six words: {out.name!r}")

    try:
        out = llm.call("topic_name_v2", {"members": listing}, TopicName, check)
        return out.model_copy(update={"name": out.name.strip()})
    except InvalidOutput:
        return TopicName(name=f"Topic {number}", shared_subject=True)


def run(cfg: CaseConfig, llm: LLM, units: list[Unit], run_dir: Path) -> dict:
    """Cluster the units into named topics and group the topics into issues.

    Topics are ordered largest first, ties by first unit. Single-unit topics and units with a
    weak fit to their topic's centroid are flagged. Statements that fit no topic go to the
    "No topic" group: outliers of the clustering, groups below `min_topic_size` or beyond
    `max_topics`, and groups without a common subject (for example short agreeing replies).
    The remaining topics are then renumbered by size so IDs stay dense.

    Args:
        cfg: The case config.
        llm: The model client.
        units: The units. Their topic and flags are changed in place.
        run_dir: Folder of the run, where the embeddings are cached.

    Returns:
        The topics, the embeddings, and the topic log.
    """
    th = cfg.thresholds
    vectors = embed(cfg, units, run_dir)
    groups, log = limit_groups(cluster(cfg, vectors), th.min_topic_size, th.max_topics)

    topics: list[Topic] = []
    for n, idx in enumerate(groups, 1):
        tid = f"t{n}"
        members = [units[i] for i in idx]
        for u in members:
            u.topic = tid
        if len(idx) == 1:
            members[0].flags.append(
                Flag(
                    kind="uncertain_topic",
                    note=(
                        "Single-unit topic. This may be a separate issue, "
                        "or a statement that did not group."
                    ),
                )
            )
        else:
            centroid = vectors[idx].mean(axis=0)
            centroid /= np.linalg.norm(centroid) or 1.0
            for i in idx:
                sim = float(vectors[i] @ centroid)
                if sim < th.topic_centroid_cos:
                    units[i].flags.append(
                        Flag(
                            kind="uncertain_topic",
                            note=(
                                f"Weak fit with this topic (similarity {sim:.2f}). "
                                "Check whether it belongs here."
                            ),
                        )
                    )
        topics.append(Topic(id=tid, name="", units=[u.id for u in members]))

    with ThreadPoolExecutor(max_workers=cfg.llm.concurrency) as pool:
        names = list(
            pool.map(
                lambda tn: name_topic(llm, [u for u in units if u.topic == tn[1].id], tn[0]),
                enumerate(topics, 1),
            )
        )
    for t, out in zip(topics, names, strict=True):
        t.name = out.name

    index = {u.id: i for i, u in enumerate(units)}
    keep = [t for t, out in zip(topics, names, strict=True) if out.shared_subject]
    for t, out in zip(topics, names, strict=True):
        if not out.shared_subject:
            log.append(
                {"topic": t.id, "name": t.name, "units": len(t.units), "rule": "no_common_subject"}
            )
    rename = {t.id: f"t{n}" for n, t in enumerate(keep, 1)}
    for t in keep:
        t.id = rename[t.id]
    leftover = []
    for u in units:
        if u.topic in rename:
            u.topic = rename[u.topic]
        else:
            u.topic = NO_TOPIC
            u.flags = [f for f in u.flags if f.kind != "uncertain_topic"]
            leftover.append(u.id)
    topics = keep
    assign_issues(cfg, topics, units, vectors)
    if leftover:
        leftover.sort(key=lambda x: index[x])
        topics.append(Topic(id=NO_TOPIC, name=NO_TOPIC_NAME, units=leftover, no_topic=True))
    return {"topics": topics, "vectors": vectors, "topics_log": log}


def assign_issues(
    cfg: CaseConfig, topics: list[Topic], units: list[Unit], vectors: np.ndarray
) -> None:
    """Group topics into issues by cutting a Ward tree of all units at `issue_distance`.

    Each topic joins the issue that holds most of its statements. Issues are numbered by size.
    They only place related topics together on the map and carry no name.
    """
    if len(vectors) < 2 or cfg.thresholds.cluster_linkage != "ward":
        return
    from sklearn.cluster import AgglomerativeClustering

    coarse = AgglomerativeClustering(
        n_clusters=None,  # pyright: ignore[reportArgumentType]
        distance_threshold=cfg.thresholds.issue_distance,
        linkage="ward",
    ).fit_predict(vectors)
    index = {u.id: i for i, u in enumerate(units)}
    raw = {
        t.id: Counter(int(coarse[index[x]]) for x in t.units).most_common(1)[0][0] for t in topics
    }
    sizes: Counter[int] = Counter()
    for t in topics:
        sizes[raw[t.id]] += len(t.units)
    order = {label: n for n, (label, _) in enumerate(sizes.most_common(), 1)}
    for t in topics:
        t.issue = order[raw[t.id]]
