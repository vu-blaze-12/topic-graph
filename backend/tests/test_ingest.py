"""Tests of ingest: page cleanup, paragraph boundaries, file formats, and Sim 1 invariants."""

from pathlib import Path

import pymupdf
import pytest
import yaml

from tg import ingest
from tg.readers import UnsupportedFormat
from tg.schema import CaseConfig, Document

SIM1 = Path(__file__).resolve().parents[2] / "cases" / "sim1"


def make_pdf(path: Path, pages: list[list[str]]) -> None:
    """Write a PDF with one line per entry. An empty entry leaves a blank line."""
    doc = pymupdf.open()
    for lines in pages:
        page = doc.new_page()
        y = 72
        for line in lines:
            if line:
                page.insert_text((72, y), line, fontsize=11)
            y += 16
    doc.save(path)


def config(
    tmp_path: Path,
    docs: list[dict],
    ingest_cfg: dict | None = None,
    thresholds: dict | None = None,
) -> CaseConfig:
    """Return a valid demo config with parties a and b, a host, and the given documents.

    Sentences are split by pysbd unless `ingest_cfg` sets another splitter.
    """
    return CaseConfig.model_validate(
        {
            "case_id": "t",
            "title": "t",
            "parties": {"A": "a", "B": "b"},
            "run_type": "demo",
            "documents_confirmed": False,
            "actors": {
                "a": {"name": "Party A", "side": "A"},
                "b": {"name": "Party B", "side": "B"},
                "host": {"name": "Host", "side": "third"},
            },
            "ingest": {"splitter": "pysbd", **(ingest_cfg or {})},
            "documents": docs,
            "thresholds": {
                "cluster_distance": 0.7,
                "topic_centroid_cos": 0.4,
                "fallback_trigger_pairs": 400,
                "fallback_k": 5,
                **(thresholds or {}),
            },
        }
    )


def texts(out: dict) -> tuple[list[str], Document]:
    """Return the sentence texts and the document of a one-document ingest result."""
    doc = out["documents"][0]
    return [doc.text[s.start : s.end] for s in out["segments"]], doc


def test_running_footer_removed_but_single_line_kept(tmp_path: Path) -> None:
    """A repeated page number is removed. A line on one page only is kept."""
    make_pdf(
        tmp_path / "d.pdf",
        [
            [
                "Unique opening line on page one only.",
                "",
                "The buyer must pay within 30 days.",
                "",
                "",
                "Page 1 of 2",
            ],
            ["The supplier agrees to deliver in June.", "", "", "Page 2 of 2"],
        ],
    )
    cfg = config(tmp_path, [{"id": "d", "file": "d.pdf", "source_owner": "a"}])
    sents, doc = texts(ingest.run(cfg, tmp_path))
    assert "Unique opening line on page one only." in sents
    assert not any("Page" in s and "of 2" in s for s in sents)
    assert {r.reason for r in doc.removed_lines} == {"page_number"}


def test_plain_document_loses_no_lines(tmp_path: Path) -> None:
    """A document without headers or provenance keeps every line."""
    lines = ["First sentence here.", "", "Second paragraph sentence.", "", "Third one."]
    make_pdf(tmp_path / "d.pdf", [lines])
    cfg = config(
        tmp_path,
        [{"id": "d", "file": "d.pdf", "source_owner": "a"}],
        {"provenance_pattern": r"^\d+\.\s"},
    )
    out = ingest.run(cfg, tmp_path)
    sents, doc = texts(out)
    assert sents == ["First sentence here.", "Second paragraph sentence.", "Third one."]
    assert doc.removed_lines == [] and doc.provenance is None


def test_boundaries_and_heading_like_lines_stay_extractable(tmp_path: Path) -> None:
    """Speaker turns, list items, and heading-like lines never share a paragraph."""
    make_pdf(
        tmp_path / "d.pdf",
        [
            [
                "Payment required within 30 days",
                "Host: The tribal council wants the staff released.",
                "E: That is not my view.",
                "a. First agenda point",
                "The meeting started late.",
            ]
        ],
    )
    cfg = config(
        tmp_path,
        [
            {
                "id": "d",
                "file": "d.pdf",
                "source_owner": "a",
                "speaker_prefixes": {"Host": "host", "E": "host"},
            }
        ],
    )
    out = ingest.run(cfg, tmp_path)
    sents, doc = texts(out)
    assert "Payment required within 30 days" in sents
    paras = out["paragraphs"]
    assert [p.speaker_turn for p in paras][1:3] == ["Host", "E"]
    assert any(p.heading_like for p in paras)
    for p in paras:
        assert doc.text[p.start : p.end].count("Host:") + doc.text[p.start : p.end].count("E:") <= 1


def test_page_break_joins_only_lowercase_continuation(tmp_path: Path) -> None:
    """A sentence that goes on in lowercase on the next page is joined."""
    make_pdf(
        tmp_path / "d.pdf",
        [["The parties met in the capital"], ["of Beta and agreed on a schedule."]],
    )
    cfg = config(tmp_path, [{"id": "d", "file": "d.pdf", "source_owner": "a"}])
    sents, _ = texts(ingest.run(cfg, tmp_path))
    assert sents == ["The parties met in the capital of Beta and agreed on a schedule."]


def test_unsupported_format_stops(tmp_path: Path) -> None:
    """An unsupported extension and a broken Word file both stop ingest."""
    (tmp_path / "d.rtf").write_bytes(b"x")
    cfg = config(tmp_path, [{"id": "d", "file": "d.rtf", "source_owner": "a"}])
    with pytest.raises(UnsupportedFormat):
        ingest.run(cfg, tmp_path)
    (tmp_path / "broken.docx").write_bytes(b"x")
    cfg = config(tmp_path, [{"id": "d", "file": "broken.docx", "source_owner": "a"}])
    with pytest.raises(UnsupportedFormat):
        ingest.run(cfg, tmp_path)


def test_docx_paragraphs_and_speaker_turns(tmp_path: Path) -> None:
    """Word paragraphs become paragraphs and keep their speaker labels."""
    import zipfile

    body = "".join(
        f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>"
        for t in ["Minutes of the meeting", "SML: Our men will be involved.", "CC: I understand."]
    )
    xml = (
        '<?xml version="1.0"?><w:document '
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    with zipfile.ZipFile(tmp_path / "d.docx", "w") as z:
        z.writestr("word/document.xml", xml)
    cfg = config(
        tmp_path,
        [
            {
                "id": "d",
                "file": "d.docx",
                "source_owner": "a",
                "speaker_prefixes": {"SML": "a", "CC": "b"},
            }
        ],
    )
    out = ingest.run(cfg, tmp_path)
    paras = out["paragraphs"]
    assert len(paras) == 3
    assert [p.speaker_turn for p in paras][1:] == ["SML", "CC"]
    assert out["documents"][0].format == "docx"


def test_docx_table_rows_become_one_paragraph_each(tmp_path: Path) -> None:
    """A Word table gives one paragraph per row, so a number stays with its row label."""
    import zipfile

    def cell(t: str) -> str:
        return f"<w:tc><w:p><w:r><w:t>{t}</w:t></w:r></w:p></w:tc>"

    rows = "".join(
        f"<w:tr>{cell(a)}{cell(b)}</w:tr>"
        for a, b in [("Item", "Weekly cost (SD)"), ("Water trucking", "3,100")]
    )
    xml = (
        '<?xml version="1.0"?><w:document '
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        "<w:p><w:r><w:t>Table 1. Current weekly spending</w:t></w:r></w:p>"
        f"<w:tbl>{rows}</w:tbl>"
        "<w:p><w:r><w:t>We cannot keep this up.</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(tmp_path / "d.docx", "w") as z:
        z.writestr("word/document.xml", xml)
    cfg = config(tmp_path, [{"id": "d", "file": "d.docx", "source_owner": "a"}])
    out = ingest.run(cfg, tmp_path)
    doc = out["documents"][0]
    texts = [doc.text[p.start : p.end] for p in out["paragraphs"]]
    assert texts == [
        "Table 1. Current weekly spending",
        "Item | Weekly cost (SD)",
        "Water trucking | 3,100",
        "We cannot keep this up.",
    ]


@pytest.mark.skipif(not (SIM1 / "docs").exists(), reason="Sim 1 documents not present")
def test_sim1_invariants() -> None:
    """Sim 1 sentences are trimmed and non-empty, and every document lost its page headers."""
    cfg = CaseConfig.model_validate(yaml.safe_load((SIM1 / "config.yaml").read_text()))
    cfg = cfg.model_copy(update={"ingest": cfg.ingest.model_copy(update={"splitter": "pysbd"})})
    out = ingest.run(cfg, SIM1)
    docs = {d.id: d for d in out["documents"]}
    for s in out["segments"]:
        text = docs[s.doc].text[s.start : s.end]
        assert text and text == text.strip()
        assert not text.startswith("DOCUMENT ")
    assert all(d.provenance for d in docs.values())
    assert all(any(r.reason == "page_header" for r in d.removed_lines) for d in docs.values())


def test_split_uses_the_configured_prompt() -> None:
    """The model splitter calls the prompt that `ingest.split_prompt` names."""
    used: list[str] = []
    text = "Ref CC-0412. Recvd wk 14. F, 46."

    class FakeLLM:
        """A model client that records the prompt and returns the paragraph as one piece."""

        def call(self, prompt_id, inputs, schema, check=None):  # noqa: ANN001, ANN201
            """Return the paragraph unsplit."""
            used.append(prompt_id)
            return schema.model_validate({"sentences": [inputs["paragraph"]]})

    spans = ingest.llm_sentences(FakeLLM(), text, "split_v2")  # pyright: ignore[reportArgumentType]
    assert used == ["split_v2"]
    assert spans == [(0, len(text))]
    assert (Path(ingest.__file__).parents[1] / "prompts" / "split_v2.txt").exists()
