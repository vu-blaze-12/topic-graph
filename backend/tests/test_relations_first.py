"""Tests of the relations-first pipeline: pairing, parameter search, joining, tiers, and a run."""

import json
import shutil
from pathlib import Path

import numpy as np

from tests.fake_llm import FakeClient
from tg import issues, links, pipeline, ranking
from tg.llm import LLM
from tg.schema import Document, Link, Topic, Unit


def unit(uid: str, side: str | None, types: list[str], doc: str = "d") -> Unit:
    """Return a typed unit with the given side."""
    return Unit(
        id=uid,
        doc=doc,
        paragraph=f"{doc}:p1",
        segments=[f"{doc}:s1"],
        start=0,
        end=1,
        text=uid,
        page=1,
        types=types,  # pyright: ignore[reportArgumentType]
        type_status="ok",
        source_owner="x",
        described_party="x",
        side=side,
    )


def test_candidate_pairs_take_nearest_both_ways_or_all_under_the_cap() -> None:
    """Each statement gets its nearest partner from the other side. Under the cap all pairs."""
    a = np.array([[1.0, 0.0], [0.0, 1.0]])
    b = np.array([[1.0, 0.0], [0.6, 0.8], [0.0, 1.0]])
    nearest = links.candidate_pairs(a, b, k=1, all_pairs_cap=0)
    assert {(i, j) for i, j, _, _ in nearest} == {(0, 0), (1, 2), (1, 1)}
    every = links.candidate_pairs(a, b, k=1, all_pairs_cap=6)
    assert len(every) == 6
    assert sum(1 for *_, near in every if near) == len(nearest)


def test_measure_counts_links_kept_in_one_topic() -> None:
    """A link counts when both statements share a topic. No topic never counts."""
    pairs = [(0, 1, "conflict"), (2, 3, "agreement"), (4, 5, "conflict")]
    m = issues.measure([0, 0, 1, 2, -1, -1], pairs)
    assert m["links_kept"] == 1
    assert m["coverage"] == round(1 / 3, 4)
    assert m["contested_topics"] == 1
    assert m["no_topic"] == 2


def test_join_linked_moves_only_statements_linked_across_several_topics() -> None:
    """A statement linked into two other topics joins its strongest link. A leaf stays."""
    units = [
        unit("a1", "A", ["position"]),
        unit("a2", "A", ["position"]),
        unit("b1", "B", ["position"]),
        unit("b2", "B", ["fact"]),
    ]
    pairs = [(0, 2, "conflict"), (1, 2, "conflict"), (0, 3, "agreement")]
    sim = {}
    for i, j, _ in pairs:
        sim[(i, j)] = sim[(j, i)] = 0.5
    topic_of, moved = issues.join_linked([0, 1, 1, 2], units, pairs, sim, min_size=0)
    assert topic_of == [1, 1, 1, 2]
    assert moved == 1


def test_join_linked_keeps_a_statement_when_its_topic_would_get_too_small() -> None:
    """A move that leaves the source topic below the minimum size is skipped."""
    units = [
        unit("a1", "A", ["position"]),
        unit("a2", "A", ["position"]),
        unit("b1", "B", ["position"]),
        unit("b2", "B", ["fact"]),
    ]
    pairs = [(0, 2, "conflict"), (0, 3, "agreement")]
    sim = {}
    for i, j, _ in pairs:
        sim[(i, j)] = sim[(j, i)] = 0.5
    topic_of, moved = issues.join_linked([0, 1, 1, 2], units, pairs, sim, min_size=1)
    assert topic_of == [0, 1, 1, 2]
    assert moved == 0


def test_add_linked_lists_a_statement_in_its_partner_topic() -> None:
    """Both ends of a confirmed link across topics are listed in the other topic."""
    units = [unit("a1", "A", ["position"]), unit("b1", "B", ["position"])]
    topics = [Topic(id="t1", name="", units=["a1"]), Topic(id="t2", name="", units=["b1"])]
    found = [Link(id="l1", a="a1", b="b1", label="conflict", similarity=0.3, nearest=False)]
    added = issues.add_linked(topics, units, [0, 1], found, {"a1": 0, "b1": 1})
    assert added == 2
    assert topics[0].linked == ["b1"]
    assert topics[1].linked == ["a1"]


def test_search_prefers_a_usable_setting(tmp_path: Path) -> None:
    """With two clear groups and links inside them, the chosen setting keeps the links."""
    rng = np.random.default_rng(0)
    centers = np.eye(6)
    vectors = np.vstack([centers[i // 6] + 0.05 * rng.standard_normal(6) for i in range(36)])
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    pairs = [(g * 6, g * 6 + 1, "conflict") for g in range(6)]
    cfg = pipeline_config(tmp_path)
    found = issues.search(cfg, vectors, pairs)
    assert found["chosen"]["usable"]
    assert found["chosen"]["coverage"] == 1.0
    assert 5 <= found["chosen"]["topics"] <= 20


def test_drop_outliers_moves_only_unlinked_statements_far_from_their_topic() -> None:
    """An unlinked statement far from its topic goes to no topic, a linked one stays."""
    vectors = np.array([[1.0, 0.0], [1.0, 0.0], [1.0, 0.0], [0.0, 1.0], [0.0, 1.0]])
    topic_of = [0, 0, 0, 0, 0]
    fit = issues.topic_fit(topic_of, vectors)
    moved = issues.drop_outliers(topic_of, fit, linked={4}, max_cos=0.6, min_size=2)
    assert moved == [3]
    assert topic_of == [0, 0, 0, -1, 0]


def test_drop_outliers_keeps_a_statement_when_its_topic_would_get_too_small() -> None:
    """No move leaves a topic below the minimum size."""
    vectors = np.array([[1.0, 0.0], [1.0, 0.0], [0.0, 1.0]])
    topic_of = [0, 0, 0]
    fit = issues.topic_fit(topic_of, vectors)
    assert issues.drop_outliers(topic_of, fit, linked=set(), max_cos=0.9, min_size=3) == []
    assert topic_of == [0, 0, 0]


def test_failed_limits_names_each_missed_limit(tmp_path: Path) -> None:
    """A setting outside the limits lists every limit it misses."""
    cfg = pipeline_config(tmp_path).model_copy(deep=True)
    cfg.issues.min_topics, cfg.issues.max_no_topic_share, cfg.issues.max_topic_share = 3, 0.1, 0.5
    m = {"topics": 1, "no_topic": 2, "largest": 8}
    assert issues.failed_limits(m, 10, cfg) == [
        "too few topics",
        "too many in no topic",
        "one topic too large",
    ]
    assert issues.failed_limits({"topics": 4, "no_topic": 0, "largest": 3}, 10, cfg) == []


def test_majority_keeps_a_label_only_with_more_than_half_of_the_votes() -> None:
    """Two of three votes win, a three-way split becomes unclear."""
    assert links.majority(["conflict", "conflict", "unrelated"]) == "conflict"
    assert links.majority(["conflict", "agreement", "unrelated"]) == "unclear"
    assert links.majority(["agreement"]) == "agreement"


def test_relations_first_run_with_three_votes_keeps_every_ballot(tmp_path: Path) -> None:
    """With pair_v2 and three votes each link stores three ballots and their majority."""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "gr.txt").write_text("Global Relief must transport patients to the clinic every week.")
    (docs / "rc.txt").write_text("Red Cross will not transport patients without a referral.")
    (docs / "news.txt").write_text("Roads to the clinic were closed for three days.")
    (tmp_path / "config.yaml").write_text(
        CONFIG.rstrip("\n") + "\n  pair_prompt: pair_v2\n  label_votes: 3\n"
    )
    run_dir = pipeline.ROOT / "runs" / "test_relations_first"
    try:
        case = json.loads(pipeline.run(tmp_path, client=FakeClient()).read_text())
        assert case["links"]
        for x in case["links"]:
            assert len(x["votes"]) == 3
            assert x["label"] == links.majority(x["votes"])
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def test_as_relations_maps_links_into_a_shared_layer() -> None:
    """A link goes into the first shared layer, else the first layer either side has a label in."""
    units = [
        unit("a1", "A", ["position", "fact"]),
        unit("b1", "B", ["position"]),
        unit("a2", "A", ["fact"]),
        unit("b2", "B", ["fact"]),
        unit("b3", "B", ["norm"]),
    ]

    def link(lid: str, a: str, b: str, label: str) -> Link:
        return Link(id=lid, a=a, b=b, label=label, similarity=0.5, nearest=True)  # pyright: ignore[reportArgumentType]

    rels, assessed = links.as_relations(
        [
            link("l1", "a1", "b1", "conflict"),
            link("l2", "a2", "b2", "different_preference"),
            link("l3", "a2", "b3", "conflict"),
            link("l4", "a1", "b2", "unrelated"),
        ],
        units,
    )
    assert [(r.a, r.b, r.layer, r.label) for r in rels] == [
        ("a1", "b1", "position", "conflicts"),
        ("a2", "b3", "norm", "diverges"),
        ("a1", "b2", "fact", "no_relation"),
    ]
    assert {(x.unit, x.layer) for x in assessed} == {
        ("a1", "position"),
        ("b1", "position"),
        ("a2", "norm"),
        ("b3", "norm"),
        ("a1", "fact"),
        ("b2", "fact"),
    }


def test_tiers_follow_the_perspective() -> None:
    """A one-sided position is tier 2 for its party and tier 3 for the other."""
    units = [unit("a1", "A", ["position"]), unit("a2", "A", ["fact"])]
    for u in units:
        u.role = "party"
    t = Topic(id="t1", name="x", units=["a1", "a2"])
    ranking.run([t], units, [], {})
    assert (t.rank["A"].tier, t.rank["B"].tier) == (2, 3)
    b = unit("b1", "B", ["position"])
    b.role = "party"
    t2 = Topic(id="t2", name="y", units=["a1", "b1"])
    conflict = Link(id="l1", a="a1", b="b1", label="conflict", similarity=0.9)
    ranking.run([t2], [*units, b], [conflict], {})
    assert t2.rank["A"].tier == 1
    assert "conflicting" in t2.rank["A"].reason


CONFIG = """
case_id: test_relations_first
title: t
parties: {A: gr, B: rc}
run_type: demo
documents_confirmed: false
actors:
  gr: {name: Global Relief, side: A, kind: party}
  rc: {name: Red Cross, side: B, kind: party}
ingest: {splitter: pysbd}
documents:
  - {id: d1, file: docs/gr.txt, source_owner: gr, single_speaker: true}
  - {id: d2, file: docs/rc.txt, source_owner: rc, single_speaker: true}
  - {id: d3, file: docs/news.txt, source_owner: other_actor, single_speaker: true}
thresholds:
  topic_centroid_cos: 0.4
  fallback_trigger_pairs: 400
  fallback_k: 5
issues:
  mode: relations_first
  min_topics: 1
  max_topics: 20
  max_no_topic_share: 1.0
  min_topic_size: 2
  max_topic_share: 1.0
"""


def pipeline_config(tmp_path: Path):  # noqa: ANN201
    """Return the config of the test case, written to `tmp_path`."""
    (tmp_path / "config.yaml").write_text(CONFIG)
    cfg, _ = pipeline.load_config(tmp_path)
    return cfg


def test_relations_first_run_writes_links_ranked_topics_and_evidence(tmp_path: Path) -> None:
    """A run with the fake client labels A-B pairs, ranks topics, and sorts other statements."""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "gr.txt").write_text(
        "Global Relief must transport patients to the clinic every week.\n\n"
        "Global Relief needs written security guarantees for every patient."
    )
    (docs / "rc.txt").write_text(
        "Red Cross will not transport patients without a referral.\n\n"
        "Red Cross requires written security guarantees from the authorities."
    )
    (docs / "news.txt").write_text(
        "The clinic received forty patients last month.\n\n"
        "Roads to the clinic were closed for three days."
    )
    (tmp_path / "config.yaml").write_text(CONFIG)
    run_dir = pipeline.ROOT / "runs" / "test_relations_first"
    try:
        out = pipeline.run(tmp_path, client=FakeClient())
        case = json.loads(out.read_text())
        assert case["links"], "the A-B pairs are labeled"
        assert {x["label"] for x in case["links"]} <= set(links.LABELS)
        assert case["relations"], "the links are converted for the topic graph"
        roles = {u["role"] for u in case["units"]}
        assert "party" in roles
        ranked = [t for t in case["topics"] if not t["no_topic"]]
        assert ranked
        assert all(set(t["rank"]) == {"A", "B"} for t in ranked)
        assert case["selection"]["chosen"]["setting"]["method"] in (
            "agglomerative",
            "kmeans",
            "hdbscan",
        )
        log = json.loads((out.parent / "run_log.json").read_text())
        assert log["mode"] == "relations_first"
        assert {"describe", "links", "issues"} <= set(log["steps"])
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def test_background_review_places_third_party_statements_the_model_names(
    tmp_path: Path,
) -> None:
    """With the review on, a third-party statement the model places becomes evidence."""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "gr.txt").write_text("Global Relief must transport patients to the clinic every week.")
    (docs / "rc.txt").write_text("Red Cross will not transport patients without a referral.")
    (docs / "news.txt").write_text(
        "The clinic received forty patients last month.\n\nRoads were closed for three days."
    )
    config = CONFIG.replace("  min_topic_size: 2\n", "  min_topic_size: 1\n")
    config += "  review_background: true\n  evidence_min_cos: 1.1\n  link_evidence: true\n"
    (tmp_path / "config.yaml").write_text(config)
    run_dir = pipeline.ROOT / "runs" / "test_relations_first"
    try:
        case = json.loads(pipeline.run(tmp_path, client=FakeClient()).read_text())
        third = {u["text"]: u for u in case["units"] if u["doc"] == "d3"}
        clinic = third["The clinic received forty patients last month."]
        roads = third["Roads were closed for three days."]
        assert clinic["role"] == "evidence" and clinic["placed_by"] == "model"
        assert roads["role"] == "background" and roads["placed_by"] is None
        assert case["selection"]["evidence_by_model"] == 1
        assert "review_v1" in case["case"]["prompt_versions"]
        party = {u["id"] for u in case["units"] if u["role"] == "party"}
        assert [(x["evidence"], x["label"]) for x in case["evidence_links"]] == [
            (clinic["id"], "supports")
        ]
        assert case["evidence_links"][0]["party"] in party
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def test_propose_pairs_keeps_known_a_b_pairs_once_and_logs_the_rest(tmp_path: Path) -> None:
    """Proposed pairs with an unknown ID are logged, and a repeated pair is kept once."""
    cfg = pipeline_config(tmp_path)
    cfg.issues.propose_pairs = 10
    doc = Document(
        id="d1",
        name="gr",
        file="gr.txt",
        format="txt",
        source_owner="gr",
        provenance=None,
        removed_lines=[],
        text="All text.",
    )
    a = [unit("a1", "A", ["position"]), unit("a2", "A", ["fact"])]
    b = [unit("b1", "B", ["position"])]
    log: list[dict] = []
    llm = LLM(cfg.llm, tmp_path, client=FakeClient(), use_cache=False)
    proposed = links.propose_pairs(cfg, llm, [doc], a, b, {(0, 0)}, log)
    assert proposed == [(0, 0), (1, 0)]
    assert [e["problem"] for e in log] == ["proposed_pair_unknown_id"]


def test_failed_calls_keeps_only_lost_model_answers() -> None:
    """Failed calls and splitter fallbacks are kept, other log entries are not."""
    entries = [
        {"units": ["u1", "u2"], "problem": "describe_failed", "detail": "refusal"},
        {"paragraph": "p3", "rule": "split_fallback_pysbd", "detail": "x"},
        {"paragraph": "p4", "rule": "backchannel", "text": "ok"},
        {"unit": "u5", "problem": "missing entry"},
    ]
    found = pipeline.failed_calls("describe", entries)
    assert [(p.problem, p.items) for p in found] == [
        ("describe_failed", ["u1", "u2"]),
        ("split_fallback_pysbd", ["p3"]),
    ]


def test_link_pairs_use_nearest_and_proposed_links_only() -> None:
    """A confirmed link counts when it is among the nearest or was proposed by the model."""
    index = {"a": 0, "b": 1, "c": 2}
    found = [
        Link(id="l1", a="a", b="b", label="conflict", similarity=0.5),
        Link(id="l2", a="a", b="c", label="conflict", similarity=0.1, nearest=False),
        Link(
            id="l3", a="c", b="b", label="agreement", similarity=0.1, nearest=False, proposed=True
        ),
    ]
    assert issues.link_pairs(found, index) == [(0, 1, "conflict"), (2, 1, "agreement")]
