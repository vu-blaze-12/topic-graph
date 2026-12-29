"""Tests of the pipeline steps from the sentence split to relations, and of the LLM cache."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from tests.fake_llm import FakeClient
from tests.test_ingest import config
from tg import candidates, classify, extract, ingest, topics
from tg.llm import LLM
from tg.schema import Document, LLMConfig, Paragraph, Relation, Segment, Side, Unit


class ScriptedClient:
    """Returns prepared outputs in order. None means an unusable (refused) answer."""

    def __init__(self, outputs: list[dict[str, Any] | None]) -> None:
        """Keep the outputs to return, one per call."""
        self.outputs = list(outputs)
        self.calls = 0
        self.messages = SimpleNamespace(parse=self.parse)

    def parse(self, **kwargs: Any) -> SimpleNamespace:
        """Return the next prepared output as a response."""
        self.calls += 1
        data = self.outputs.pop(0)
        usage = SimpleNamespace(
            input_tokens=1,
            output_tokens=1,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
        )
        if data is None:
            return SimpleNamespace(
                stop_reason="refusal", parsed_output=None, usage=usage, model="fake"
            )
        return SimpleNamespace(
            stop_reason="end_turn",
            parsed_output=kwargs["output_format"].model_validate(data),
            usage=usage,
            model="fake",
        )


def doc_with(sentences: list[str]) -> dict[str, Any]:
    """Return an ingested document "d" with one paragraph of the given sentences."""
    text = " ".join(sentences)
    segs: list[Segment] = []
    pos = 0
    for i, s in enumerate(sentences, 1):
        start = text.index(s, pos)
        segs.append(
            Segment(
                id=f"d:s{i}", doc="d", paragraph="d:p1", page=1, start=start, end=start + len(s)
            )
        )
        pos = start + len(s)
    doc = Document(
        id="d",
        name="d",
        file="d.pdf",
        format="pdf",
        source_owner="a",
        provenance=None,
        removed_lines=[],
        text=text,
    )
    para = Paragraph(id="d:p1", doc="d", index=1, page=1, start=0, end=len(text))
    return {"documents": [doc], "paragraphs": [para], "segments": segs}


def test_extract_rejects_bad_ids_and_keeps_undecided_sentences(tmp_path: Path) -> None:
    """Non-contiguous and unknown claims are dropped. An undecided sentence becomes a unit.

    s1+s3 is non-contiguous and s9 is unknown. s1 alone is valid and s2 was never decided.
    s3 is skipped and marked as possibly missed, since it contains "must".
    """
    ingested = doc_with(["One claim.", "Two claim.", "Three must be paid."])
    client = ScriptedClient(
        [
            {
                "claims": [
                    {"segments": ["d:s1", "d:s3"]},
                    {"segments": ["d:s9"]},
                    {"segments": ["d:s1"]},
                ],
                "skipped": [{"segment": "d:s3", "reason": "narrative_no_claim"}],
            }
        ]
    )
    cfg = config(tmp_path, [{"id": "d", "file": "d.pdf", "source_owner": "a"}])
    out = extract.run(cfg, LLM(cfg.llm, tmp_path, client=client), ingested)
    units = out["units"]
    assert [u.segments for u in units] == [["d:s1"], ["d:s2"]]
    assert units[1].flags[0].kind == "extraction_incomplete"
    s3 = ingested["segments"][2]
    assert s3.extraction == "skipped" and s3.possibly_missed
    for u in units:
        assert u.text == ingested["documents"][0].text[u.start : u.end]


def test_extract_failure_keeps_every_sentence(tmp_path: Path) -> None:
    """After a refusal and one retry, every sentence is kept as a flagged unit."""
    ingested = doc_with(["One.", "Two."])
    client = ScriptedClient([None, None])
    cfg = config(tmp_path, [{"id": "d", "file": "d.pdf", "source_owner": "a"}])
    out = extract.run(cfg, LLM(cfg.llm, tmp_path, client=client), ingested)
    assert client.calls == 2
    assert [u.flags[0].kind for u in out["units"]] == ["extraction_failed", "extraction_failed"]


def test_prefix_sets_speaker_only(tmp_path: Path) -> None:
    """A mapped speaker prefix overrides the model's speaker but not its described party."""
    ingested = doc_with(["Host: The tribal council wants the staff released."])
    cfg = config(
        tmp_path,
        [{"id": "d", "file": "d.pdf", "source_owner": "a", "speaker_prefixes": {"Host": "host"}}],
    )
    unit = Unit(
        id="u1",
        doc="d",
        paragraph="d:p1",
        segments=["d:s1"],
        start=0,
        end=len(ingested["documents"][0].text),
        text=ingested["documents"][0].text,
        page=1,
        source_owner="a",
    )
    client = ScriptedClient(
        [
            {
                "entries": [
                    {
                        "unit": "S1",
                        "types": ["position"],
                        "type_status": "ok",
                        "speaker": "a",
                        "described_party": "b",
                    }
                ]
            }
        ]
    )
    out = classify.run(cfg, LLM(cfg.llm, tmp_path, client=client), ingested, {"units": [unit]})
    u = out["units"][0]
    assert (u.speaker, u.speaker_method) == ("host", "code")
    assert u.described_party == "b" and u.side == "B" and u.is_report


def test_duplicates_only_with_same_owner_and_party() -> None:
    """Equal texts are duplicates only with the same owner and a clear described party."""

    def mk(i: str, owner: str, party: str) -> Unit:
        """Return a unit with a fixed text."""
        return Unit(
            id=i,
            doc="d",
            paragraph="p",
            segments=[],
            start=0,
            end=1,
            text="Same text.",
            page=1,
            source_owner=owner,
            described_party=party,
        )

    units = [mk("u1", "a", "b"), mk("u2", "a", "b"), mk("u3", "x", "b"), mk("u4", "a", "unclear")]
    classify.group_duplicates(units)
    assert [u.duplicate_of for u in units] == [None, "u1", None, None]


def test_candidates_no_duplicates_and_fallback_is_marked(tmp_path: Path) -> None:
    """Each pair appears once, and a group over the trigger uses the marked fallback."""
    cfg = config(tmp_path, [{"id": "d", "file": "d.pdf", "source_owner": "a"}])
    cfg.thresholds.fallback_trigger_pairs = 3

    def mk(i: str, side: Side) -> Unit:
        """Return a typed unit in topic t1 on the given side."""
        return Unit(
            id=i,
            doc="d",
            paragraph="p",
            segments=[],
            start=0,
            end=1,
            text=i,
            page=1,
            source_owner="a",
            side=side,
            types=["position"],
            type_status="ok",
            topic="t1",
        )

    small = [mk("u1", "A"), mk("u2", "B")]
    out = candidates.run(cfg, small, np.eye(2))
    assert out["pairs"] == [{"a": "u1", "b": "u2", "layer": "position", "group": "cross_party"}]
    big = [mk(f"a{i}", "A") for i in range(2)] + [mk(f"b{i}", "B") for i in range(3)]
    out = candidates.run(cfg, big, np.eye(5))
    assert out["fallback_topics"] == ["t1"]
    keys = [(p["a"], p["b"], p["layer"]) for p in out["pairs"]]
    assert len(keys) == len(set(keys))


def test_relation_label_must_fit_layer() -> None:
    """A position label is refused on a fact relation and accepted on a position relation."""
    with pytest.raises(ValueError):
        Relation(id="r", a="u1", b="u2", layer="fact", group="cross_party", label="conflicts")
    Relation(id="r", a="u1", b="u2", layer="position", group="cross_party", label="conflicts")


def test_cache_key_covers_settings(tmp_path: Path) -> None:
    """The cache key changes with max_tokens, effort, and the output schema."""
    cfg = LLMConfig()
    llm = LLM(cfg, tmp_path, client=FakeClient())
    base = llm.cache_key("topic_name_v2", "s", ["", "x"], extract.ExtractOut)
    llm.cfg = LLMConfig(max_tokens=100)
    assert llm.cache_key("topic_name_v2", "s", ["", "x"], extract.ExtractOut) != base
    llm.cfg = LLMConfig(effort="high")
    assert llm.cache_key("topic_name_v2", "s", ["", "x"], extract.ExtractOut) != base
    llm.cfg = cfg
    assert llm.cache_key("topic_name_v2", "s", ["", "x"], classify.TypeAttrOut) != base


def test_cached_call_makes_no_request(tmp_path: Path) -> None:
    """A repeated call is answered from the cache."""
    client = FakeClient()
    llm = LLM(LLMConfig(), tmp_path, client=client)
    llm.call("topic_name_v2", {"members": "- Payment is late."}, topics.TopicName)
    llm.call("topic_name_v2", {"members": "- Payment is late."}, topics.TopicName)
    assert len(client.calls) == 1


def test_backchannel_reply_is_skipped_only_in_a_short_dialogue_turn() -> None:
    """Only a short reply word at the opening of a dialogue turn, with no name or number."""
    turn = Paragraph(id="d:p1", doc="d", index=1, page=1, start=0, end=10, speaker_turn="E")
    prose = Paragraph(id="d:p1", doc="d", index=1, page=1, start=0, end=10)
    assert extract.is_backchannel("E: That’s correct.", turn, True)
    assert extract.is_backchannel("E: Yes, and that’s important.", turn, True)
    not_a_reply_word = "E: And they’re paying for it."
    assert not extract.is_backchannel(not_a_reply_word, turn, True)
    assert not extract.is_backchannel("Host: Even amongst people of the same tribe.", turn, True)
    assert not extract.is_backchannel("E: That’s correct.", prose, True)
    assert not extract.is_backchannel("E: That’s correct.", turn, False)
    names_an_actor = "E: HfA must leave Beta."
    assert not extract.is_backchannel(names_an_actor, turn, True)
    has_a_number = "E: About 900 were injured."
    assert not extract.is_backchannel(has_a_number, turn, True)


def test_classify_uses_local_ids(tmp_path: Path) -> None:
    """The model answers with local IDs S1, S2, which map back to the global unit IDs."""
    ingested = doc_with(["One claim.", "Two claim."])
    units = [
        Unit(
            id=f"u{40 + i}",
            doc="d",
            paragraph="d:p1",
            segments=[s.id],
            start=s.start,
            end=s.end,
            text=ingested["documents"][0].text[s.start : s.end],
            page=1,
            source_owner="a",
        )
        for i, s in enumerate(ingested["segments"])
    ]
    client = ScriptedClient(
        [
            {
                "entries": [
                    {
                        "unit": "S1",
                        "types": ["fact"],
                        "type_status": "ok",
                        "speaker": "a",
                        "described_party": "a",
                    },
                    {
                        "unit": "S2",
                        "types": ["norm"],
                        "type_status": "ok",
                        "speaker": "b",
                        "described_party": "b",
                    },
                ]
            }
        ]
    )
    cfg = config(tmp_path, [{"id": "d", "file": "d.pdf", "source_owner": "a"}])
    out = classify.run(cfg, LLM(cfg.llm, tmp_path, client=client), ingested, {"units": units})
    assert [u.types for u in out["units"]] == [["fact"], ["norm"]]
    assert [u.side for u in out["units"]] == ["A", "B"]


def make_units(texts: list[str]) -> list[Unit]:
    """Return one bare unit per text, with IDs u0, u1, and so on."""
    return [
        Unit(
            id=f"u{i}",
            doc="d",
            paragraph="p",
            segments=[],
            start=0,
            end=1,
            text=t,
            page=1,
            source_owner="a",
        )
        for i, t in enumerate(texts)
    ]


class Names:
    """A model client that names topics by keyword."""

    def call(
        self, prompt: str, inputs: dict[str, str], schema: object, check: object = None
    ) -> topics.TopicName:
        """Return a fixed name, without a shared subject for the "yes" group."""
        if "yes" in inputs["members"]:
            return topics.TopicName(name="No common subject", shared_subject=False)
        return topics.TopicName(
            name="Pay" if "pay" in inputs["members"] else "Staff", shared_subject=True
        )


def test_group_without_common_subject_goes_to_no_topic(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A group without a shared subject and a group below the minimum size become No topic."""
    vecs = np.eye(7)
    monkeypatch.setattr(topics, "embed", lambda cfg, units, run_dir: vecs)
    monkeypatch.setattr(topics, "cluster", lambda cfg, v: np.array([0, 0, 1, 1, 2, 2, 3]))
    texts = ["pay is late", "pay must rise", "staff left", "staff return", "E: yes", "yes", "x"]
    units = make_units(texts)
    out = topics.run(cfg := config(tmp_path, []), cast(LLM, Names()), units, tmp_path)
    assert cfg.thresholds.min_topic_size == 2
    assert [t.name for t in out["topics"]] == ["Pay", "Staff", "No topic"]
    assert out["topics"][-1].no_topic and out["topics"][-1].issue is None
    assert out["topics"][-1].units == ["u4", "u5", "u6"]
    assert [u.topic for u in units] == ["t1", "t1", "t2", "t2", "none", "none", "none"]
    assert {e["rule"] for e in out["topics_log"]} == {"below_min_topic_size", "no_common_subject"}


def test_limit_groups_drops_small_and_extra_groups() -> None:
    """Groups below the minimum go, then only the largest max_topics stay, largest first."""
    labels = np.array([0, 1, 1, 1, 2, 2, 3, 3, 3, 3, topics.OUTLIER])
    kept, log = topics.limit_groups(labels, min_size=2, max_topics=2)
    assert kept == [[6, 7, 8, 9], [1, 2, 3]]
    assert {e["rule"]: e["units"] for e in log} == {
        "outlier": 1,
        "below_min_topic_size": 1,
        "beyond_max_topics": 2,
    }


def test_kmeans_marks_far_vectors_as_outliers(tmp_path: Path) -> None:
    """k-means makes max_topics groups and leaves vectors beyond the distance limit out."""
    near = [[1, 0], [0.99, 0.14], [0, 1], [0.14, 0.99]]
    vecs = np.array([*near, [0.71, 0.71]], dtype=float)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
    th = {"cluster_method": "kmeans", "max_topics": 2, "kmeans_max_distance": 0.3}
    labels = topics.cluster(config(tmp_path, [], thresholds=th), vecs)
    assert labels[4] == topics.OUTLIER
    assert labels[0] == labels[1] != labels[2] == labels[3]


def test_kmeans_needs_max_topics(tmp_path: Path) -> None:
    """The config check rejects k-means without a number of topics."""
    with pytest.raises(ValueError, match="max_topics"):
        config(tmp_path, [], thresholds={"cluster_method": "kmeans"})


def test_hdbscan_finds_dense_groups_and_outliers(tmp_path: Path) -> None:
    """HDBSCAN groups two tight clusters and leaves a distant vector as an outlier."""
    rng = np.random.default_rng(0)
    a = rng.normal([1, 0, 0], 0.02, (8, 3))
    b = rng.normal([0, 1, 0], 0.02, (8, 3))
    vecs = np.vstack([a, b, [[0, 0, 1]]])
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
    th = {"cluster_method": "hdbscan", "min_topic_size": 4, "hdbscan_dims": None}
    labels = topics.cluster(config(tmp_path, [], thresholds=th), vecs)
    assert len(set(labels[:8])) == 1 and len(set(labels[8:16])) == 1
    assert labels[0] != labels[8] and labels[16] == topics.OUTLIER


def test_no_topic_statements_are_not_paired() -> None:
    """Statements in No topic get no candidate pairs, even across parties."""
    units = make_units(["a", "b"])
    for u, side in zip(units, ("A", "B"), strict=True):
        u.types, u.type_status, u.side, u.topic = ["fact"], "ok", side, "none"
    cfg = config(Path("."), [])
    assert candidates.run(cfg, units, np.eye(2))["pairs"] == []


def sentence_texts(out: dict) -> list[str]:
    """Return the sentence texts of a one-document ingest result."""
    doc = out["documents"][0]
    return [doc.text[s.start : s.end] for s in out["segments"]]


def test_llm_split_checks_the_pieces(tmp_path: Path) -> None:
    """The model's pieces become sentences. Pieces that change the text fall back to pysbd."""
    (tmp_path / "d.txt").write_text("Dr. Smith said yes so we wait. The council must decide.\n")
    cfg = config(tmp_path, [{"id": "d", "file": "d.txt", "source_owner": "a"}], {"splitter": "llm"})
    pieces = ["Dr. Smith said yes", "so we wait.", "The council must decide."]
    good = ScriptedClient([{"sentences": pieces}])
    out = ingest.run(cfg, tmp_path, LLM(cfg.llm, tmp_path / "r1", client=good))
    assert sentence_texts(out) == pieces and out["split_log"] == []

    changed = {"sentences": ["Dr Smith said yes so we wait.", "The council must decide."]}
    bad = ScriptedClient([changed, changed])
    out = ingest.run(cfg, tmp_path, LLM(cfg.llm, tmp_path / "r2", client=bad))
    assert out["split_log"][0]["rule"] == "split_fallback_pysbd"
    assert sentence_texts(out) == ["Dr. Smith said yes so we wait.", "The council must decide."]


def test_llm_split_needs_a_client(tmp_path: Path) -> None:
    """The llm splitter without a model client stops ingest."""
    (tmp_path / "d.txt").write_text("One sentence.\n")
    cfg = config(tmp_path, [{"id": "d", "file": "d.txt", "source_owner": "a"}], {"splitter": "llm"})
    with pytest.raises(ValueError, match="model client"):
        ingest.run(cfg, tmp_path)
