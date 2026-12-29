"""Step 1: files to documents, paragraphs, and numbered sentences.

Reading and paragraph building are code only. The sentence split is done by the model or by
pysbd, as `ingest.splitter` says. The model only places boundaries: code checks that its
pieces give back the paragraph text exactly.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import pysbd
from pydantic import BaseModel, ConfigDict

from .llm import LLM, InvalidOutput
from .readers import RawDocument, read
from .schema import CaseConfig, Document, DocumentConfig, Paragraph, RemovedLine, Segment

LIST_MARKER = re.compile(r"^\s*(?:[a-z]\.|\d+\.|[-•*–])\s+")
PAGE_NUMBER = [
    re.compile(p, re.I)
    for p in (
        r"^\d+$",
        r"^page \d+( of \d+)?$",
        r"^\d+ ?/ ?\d+$",
        r"^- ?\d+ ?-$",
    )
]
SENTENCE_END = re.compile(r"[.!?:;\"”’)]$")
EDGE_LINES = 3
HEADING_MAX_WORDS = 8
HEADING_MAX_WIDTH = 0.7


@dataclass
class PLine:
    """A line of a page, with its 1-based page number."""

    text: str
    page: int
    width_ratio: float
    block_start: bool


@dataclass
class Para:
    """A paragraph while it is built from lines.

    `page_starts` holds (character offset, page) pairs where a new page begins.
    """

    lines: list[PLine]
    heading_like: bool = False
    list_item: bool = False
    speaker_turn: str | None = None
    page_starts: list[tuple[int, int]] = field(default_factory=list)


def norm(text: str) -> str:
    """Return the text with runs of whitespace as single spaces, stripped."""
    return re.sub(r"\s+", " ", text).strip()


def is_page_number(text: str) -> bool:
    """Tell whether a line is only a page number, such as "3", "Page 3 of 9", or "- 3 -"."""
    return any(p.match(norm(text)) for p in PAGE_NUMBER)


def remove_page_lines(
    raw: RawDocument, dcfg: DocumentConfig, cfg: CaseConfig, removed: list[RemovedLine]
) -> list[list[PLine]]:
    """Remove configured page headers, then running headers, footers, and page numbers.

    A line is a running header or footer only if the same text sits in the same position on
    at least two distinct pages. The positions checked are the first and last `EDGE_LINES`
    non-blank lines of a page. Digits may differ only for page numbers.

    Args:
        raw: The document as read from its file.
        dcfg: The document's config.
        cfg: The case config, for the page header settings.
        removed: Receives every removed line with its reason.

    Returns:
        The remaining lines of each page.
    """
    icfg = cfg.ingest
    pages: list[list[PLine]] = []
    for pno, page in enumerate(raw.pages, 1):
        lines = [PLine(line.text, pno, line.width_ratio, line.block_start) for line in page]
        if icfg.page_header_pattern and icfg.page_header_lines:
            content = [i for i, line in enumerate(lines) if line.text.strip()]
            if content and re.match(icfg.page_header_pattern, norm(lines[content[0]].text)):
                header_lines = set(content[: icfg.page_header_lines])
                for i in sorted(header_lines):
                    removed.append(
                        RemovedLine(page=pno, text=norm(lines[i].text), reason="page_header")
                    )
                lines = [line for i, line in enumerate(lines) if i not in header_lines]
        pages.append(lines)

    if len(pages) >= 2:

        def edge_positions(page: list[PLine]) -> dict[tuple[str, int], int]:
            """Map ("top" or "bottom", rank) to the index of that non-blank line on the page."""
            content = [i for i, line in enumerate(page) if line.text.strip()]
            pos: dict[tuple[str, int], int] = {}
            for k, i in enumerate(content[:EDGE_LINES]):
                pos[("top", k)] = i
            for k, i in enumerate(reversed(content[-EDGE_LINES:])):
                pos[("bottom", k)] = i
            return pos

        def key(text: str) -> str:
            """Return the normalized line, or one shared key for every page number."""
            t = norm(text)
            return "<page-number>" if is_page_number(t) else t

        positions = [edge_positions(p) for p in pages]
        counts: dict[tuple[tuple[str, int], str], set[int]] = {}
        for pidx, (page, pos) in enumerate(zip(pages, positions, strict=True)):
            for where, i in pos.items():
                counts.setdefault((where, key(page[i].text)), set()).add(pidx)
        drop: dict[int, set[int]] = {}
        for pidx, (page, pos) in enumerate(zip(pages, positions, strict=True)):
            for where, i in pos.items():
                k = key(page[i].text)
                if len(counts[(where, k)]) >= 2:
                    drop.setdefault(pidx, set()).add(i)
                    reason = (
                        "page_number"
                        if k == "<page-number>"
                        else "running_header"
                        if where[0] == "top"
                        else "running_footer"
                    )
                    removed.append(
                        RemovedLine(page=pidx + 1, text=norm(page[i].text), reason=reason)
                    )
        pages = [
            [line for i, line in enumerate(p) if i not in drop.get(pidx, set())]
            for pidx, p in enumerate(pages)
        ]
    return pages


def speaker_prefix(text: str, prefixes: dict[str, str]) -> str | None:
    """Return the configured speaker label that starts the text as "<label>:", or None."""
    t = text.lstrip()
    for prefix in prefixes:
        if t.startswith(prefix + ":"):
            return prefix
    return None


def build_paragraphs(pages: list[list[PLine]], prefixes: dict[str, str]) -> list[Para]:
    """Split lines into paragraphs and keep speaker-turn, list, and heading boundaries.

    A new paragraph starts at a blank line, a speaker label, a list marker, a heading-like
    line, the line after a heading-like line, and a new layout block on the same page. At a
    page break the paragraph goes on only if the sentence clearly continues.

    Args:
        pages: The lines of each page.
        prefixes: The document's speaker labels.

    Returns:
        The paragraphs, with their heading, list, and speaker-turn marks set.
    """
    paras: list[Para] = []
    current: list[PLine] = []

    def flush() -> None:
        """Close the current paragraph, if it has lines."""
        if current:
            paras.append(Para(lines=list(current)))
            current.clear()

    flat = [line for page in pages for line in page]
    heading_flags: list[bool] = []
    for idx, line in enumerate(flat):
        if not line.text.strip():
            flush()
            heading_flags.append(False)
            continue
        prev = current[-1] if current else None
        nxt = next((later for later in flat[idx + 1 :] if later.text.strip()), None)
        prev_heading = idx > 0 and heading_flags[idx - 1]
        heading = is_heading_like(line, prev, nxt, prev_heading=prev_heading)
        heading_flags.append(heading)
        if prev is not None:
            new_page = prev.page != line.page
            if (
                speaker_prefix(line.text, prefixes) is not None
                or LIST_MARKER.match(line.text)
                or heading
                or prev_heading
                or (line.block_start and not new_page)
                or (new_page and not continues_across_page(prev, line, prefixes))
            ):
                flush()
        current.append(line)
    flush()

    for p in paras:
        first = p.lines[0]
        p.heading_like = len(p.lines) == 1 and is_heading_like(first, None, None, last_check=False)
        p.list_item = bool(LIST_MARKER.match(first.text))
        p.speaker_turn = speaker_prefix(first.text, prefixes)
    return paras


def is_heading_like(
    line: PLine,
    prev: PLine | None,
    nxt: PLine | None,
    last_check: bool = True,
    prev_heading: bool = False,
) -> bool:
    """Tell whether a line is short, without final punctuation, and starts after a sentence end.

    This is only a formatting hint. Heading-like lines stay eligible for extraction.

    Args:
        line: The line.
        prev: The line before it in the same paragraph, or None.
        nxt: The next non-blank line, or None.
        last_check: Whether a next line that starts in lowercase rules the line out.
        prev_heading: Whether the line before is heading-like itself.

    Returns:
        True if the line looks like a heading.
    """
    t = norm(line.text)
    if not t or SENTENCE_END.search(t) or len(t.split()) > HEADING_MAX_WORDS:
        return False
    if line.width_ratio > HEADING_MAX_WIDTH:
        return False
    if (
        prev is not None
        and not prev_heading
        and prev.page == line.page
        and not SENTENCE_END.search(norm(prev.text))
    ):
        return False
    if last_check and nxt is not None:
        n = norm(nxt.text)
        if n and n[0].islower():
            return False
    return True


def continues_across_page(prev: PLine, line: PLine, prefixes: dict[str, str]) -> bool:
    """Join across a page break only when the sentence clearly continues."""
    p, t = norm(prev.text), norm(line.text)
    return (
        bool(p)
        and bool(t)
        and not SENTENCE_END.search(p)
        and t[0].islower()
        and not LIST_MARKER.match(line.text)
        and speaker_prefix(line.text, prefixes) is None
    )


def join_lines(lines: list[PLine]) -> tuple[str, list[tuple[int, int]]]:
    """Join lines into one text and undo hyphenation before a lowercase continuation.

    Returns:
        The text and the (character offset, page) pairs where a new page begins.
    """
    text = ""
    page_starts: list[tuple[int, int]] = []
    for line in lines:
        piece = norm(line.text)
        if not piece:
            continue
        if text:
            text += (
                ""
                if text.endswith("-") and not text.endswith(" -") and piece[:1].islower()
                else " "
            )
        if not page_starts or page_starts[-1][1] != line.page:
            page_starts.append((len(text), line.page))
        text += piece
    return text, page_starts


def page_at(offset: int, page_starts: list[tuple[int, int]]) -> int | None:
    """Return the page of a character offset, or None if it lies before the first page start."""
    page = None
    for start, p in page_starts:
        if start <= offset:
            page = p
    return page


class SplitOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sentences: list[str]


_segmenter: pysbd.Segmenter | None = None


def sentences(text: str) -> list[tuple[int, int]]:
    """Return sentence spans within `text`, found by locating each pysbd sentence in order.

    Raises:
        ValueError: A sentence from pysbd is not found in the text.
    """
    global _segmenter
    if _segmenter is None:
        _segmenter = pysbd.Segmenter(language="en", clean=False)
    spans = []
    cursor = 0
    for sent in _segmenter.segment(text):
        s = sent.strip()
        if not s:
            continue
        start = text.find(s, cursor)
        if start < 0:
            raise ValueError(f"sentence not found in paragraph: {s[:60]!r}")
        spans.append((start, start + len(s)))
        cursor = start + len(s)
    return spans


def locate(text: str, pieces: list[str]) -> list[tuple[int, int]]:
    """Return the spans of the pieces in `text`, which must give back the whole text in order.

    Only whitespace may lie between two pieces or around them.

    Raises:
        InvalidOutput: A piece is not found next in the text, or text is left out.
    """
    spans = []
    cursor = 0
    for piece in pieces:
        p = piece.strip()
        if not p:
            continue
        start = text.find(p, cursor)
        if start < 0 or text[cursor:start].strip():
            raise InvalidOutput(f"piece is not the next text of the paragraph: {p[:60]!r}")
        spans.append((start, start + len(p)))
        cursor = start + len(p)
    if text[cursor:].strip() or not spans:
        raise InvalidOutput("the pieces leave out the end of the paragraph")
    return spans


def llm_sentences(llm: LLM, text: str, prompt: str = "split_v2") -> list[tuple[int, int]]:
    """Return sentence spans within `text` from the model's split with the prompt `prompt`.

    Raises:
        InvalidOutput: Both attempts gave pieces that do not give back the text.
    """

    def check(out: SplitOut) -> None:
        """Reject pieces that do not give back the paragraph."""
        locate(text, out.sentences)

    return locate(text, llm.call(prompt, {"paragraph": text}, SplitOut, check).sentences)


def split_all(
    cfg: CaseConfig, llm: LLM | None, texts: list[tuple[str, str]], log: list[dict]
) -> list[list[tuple[int, int]]]:
    """Return the sentence spans of every paragraph, split as `ingest.splitter` says.

    With the model, a paragraph whose split stays unusable after the retry is split by pysbd
    and logged with the rule "split_fallback_pysbd".

    Args:
        cfg: The case config.
        llm: The model client. Needed for the "llm" splitter.
        texts: The paragraph ID and text of every paragraph.
        log: Receives one entry per paragraph that fell back to pysbd.

    Returns:
        The spans per paragraph, in the order of `texts`.

    Raises:
        ValueError: The splitter is "llm" and no model client was given.
    """
    if cfg.ingest.splitter == "pysbd":
        return [sentences(text) for _, text in texts]
    if llm is None:
        raise ValueError("ingest.splitter 'llm' needs a model client")
    model = llm

    def split(item: tuple[str, str]) -> list[tuple[int, int]]:
        """Split one paragraph with the model, or with pysbd after an unusable answer."""
        pid, text = item
        try:
            return llm_sentences(model, text, cfg.ingest.split_prompt)
        except InvalidOutput as e:
            log.append({"paragraph": pid, "rule": "split_fallback_pysbd", "detail": str(e)})
            return sentences(text)

    with ThreadPoolExecutor(max_workers=cfg.llm.concurrency) as pool:
        return list(pool.map(split, texts))


def ingest_document(dcfg: DocumentConfig, cfg: CaseConfig, case_dir: Path) -> dict:
    """Read one document and split it into paragraphs.

    A first paragraph that matches the provenance pattern becomes the document's provenance
    and is removed from the text.

    Args:
        dcfg: The document's config.
        cfg: The case config.
        case_dir: The case folder that the document's file path is relative to.

    Returns:
        The document, its paragraphs, and for each paragraph the (offset, page) pairs where a
        new page begins, with offsets relative to the paragraph.
    """
    raw = read(case_dir / dcfg.file)
    removed: list[RemovedLine] = []
    pages = remove_page_lines(raw, dcfg, cfg, removed)
    paras = build_paragraphs(pages, dcfg.speaker_prefixes)

    provenance = None
    if cfg.ingest.provenance_pattern and paras:
        first = paras[0]
        if re.match(cfg.ingest.provenance_pattern, norm(first.lines[0].text)):
            provenance, _ = join_lines(first.lines)
            removed.append(
                RemovedLine(page=first.lines[0].page, text=provenance, reason="provenance")
            )
            paras = paras[1:]

    doc_text = ""
    paragraphs: list[Paragraph] = []
    page_starts_of: list[list[tuple[int, int]]] = []
    for p in paras:
        text, page_starts = join_lines(p.lines)
        if not text:
            continue
        if doc_text:
            doc_text += "\n\n"
        start = len(doc_text)
        doc_text += text
        paragraphs.append(
            Paragraph(
                id=f"{dcfg.id}:p{len(paragraphs) + 1}",
                doc=dcfg.id,
                index=len(paragraphs) + 1,
                page=page_starts[0][1],
                start=start,
                end=start + len(text),
                heading_like=p.heading_like,
                list_item=p.list_item,
                speaker_turn=p.speaker_turn,
            )
        )
        page_starts_of.append(page_starts)

    document = Document(
        id=dcfg.id,
        name=dcfg.name or Path(dcfg.file).stem,
        file=dcfg.file,
        format=raw.format,
        source_owner=dcfg.source_owner,
        provenance=provenance,
        removed_lines=removed,
        pages_without_text=[
            i for i, page in enumerate(raw.pages, 1) if not any(line.text.strip() for line in page)
        ],
        text=doc_text,
    )
    return {"document": document, "paragraphs": paragraphs, "page_starts": page_starts_of}


def run(
    cfg: CaseConfig,
    case_dir: Path,
    llm: LLM | None = None,
    report: Callable[..., None] | None = None,
) -> dict:
    """Ingest every document of the case and number its sentences.

    Args:
        cfg: The case config.
        case_dir: The case folder.
        llm: The model client, needed when `ingest.splitter` is "llm".
        report: Called as `report(step="ingest", total=n)` with the number of paragraphs
            once the documents are read, so progress can count the split calls.

    Returns:
        The documents, paragraphs, and sentences of all documents, the splitter used, and
        the split log.
    """
    documents: list[Document] = []
    paragraphs: list[Paragraph] = []
    page_starts: list[list[tuple[int, int]]] = []
    for dcfg in cfg.documents:
        out = ingest_document(dcfg, cfg, case_dir)
        documents.append(out["document"])
        paragraphs.extend(out["paragraphs"])
        page_starts.extend(out["page_starts"])
    if report and cfg.ingest.splitter == "llm":
        report(step="ingest", total=len(paragraphs))
    texts = {d.id: d.text for d in documents}
    log: list[dict] = []
    spans = split_all(cfg, llm, [(p.id, texts[p.doc][p.start : p.end]) for p in paragraphs], log)
    segments: list[Segment] = []
    count: dict[str, int] = {}
    for p, starts, para_spans in zip(paragraphs, page_starts, spans, strict=True):
        for s, e in para_spans:
            count[p.doc] = count.get(p.doc, 0) + 1
            segments.append(
                Segment(
                    id=f"{p.doc}:s{count[p.doc]}",
                    doc=p.doc,
                    paragraph=p.id,
                    page=page_at(s, starts),
                    start=p.start + s,
                    end=p.start + e,
                )
            )
    return {
        "documents": documents,
        "paragraphs": paragraphs,
        "segments": segments,
        "splitter": cfg.ingest.splitter,
        "split_log": log,
    }
