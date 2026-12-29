"""File readers. Each returns pages of lines. No later step knows the file format.

PDF, Word (.docx), and plain text (.txt, .md). Word and text files have no pages, so they are one
page, and every paragraph starts a new block. The Word reader uses only the standard library: a
.docx file is a zip archive with the text in word/document.xml.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast


class UnsupportedFormat(Exception):
    """The file's format is not supported, or the file cannot be read in its format."""


@dataclass
class Line:
    """A line of a page.

    Attributes:
        text: The line's text.
        width_ratio: The line's width divided by the widest line in the document.
        block_start: Whether the line is the first line of a layout block.
    """

    text: str
    width_ratio: float
    block_start: bool

    @property
    def blank(self) -> bool:
        """Whether the line has no visible text."""
        return not self.text.strip()


@dataclass
class RawDocument:
    """A document as read from its file. Page numbers are 1-based positions in `pages`."""

    format: str
    pages: list[list[Line]]


SUPPORTED = (".pdf", ".docx", ".txt", ".md")


def read(path: Path) -> RawDocument:
    """Read a supported file into pages of lines.

    Raises:
        UnsupportedFormat: The file's extension is not supported or the file is unreadable.
    """
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return read_pdf(path)
    if suffix == ".docx":
        return read_docx(path)
    if suffix in (".txt", ".md"):
        return read_text(path)
    raise UnsupportedFormat(
        f"{path.name}: format '{suffix}' is not supported. Supported: {', '.join(SUPPORTED)}."
    )


def _paragraph_lines(paragraphs: list[str], fmt: str) -> RawDocument:
    """One page. Every paragraph is a block, separated by a blank line, so paragraph breaks hold."""
    lines: list[Line] = []
    for p in paragraphs:
        text = p.strip()
        if not text:
            continue
        if lines:
            lines.append(Line("", 0.0, True))
        lines.append(Line(text, 1.0, True))
    return RawDocument(format=fmt, pages=[lines])


TABLE_CELL_SEPARATOR = " | "


def read_docx(path: Path) -> RawDocument:
    """Read the paragraphs of a Word file. Tabs stay tabs, line breaks become spaces.

    A table becomes one paragraph per row, with the cells joined by " | ". A number in a cell
    then stays with the label of its row, e.g. "Water trucking | 3,100", instead of becoming a
    statement of its own.

    Raises:
        UnsupportedFormat: The file is not a readable Word file.
    """
    import zipfile
    from xml.etree import ElementTree

    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(path) as z:
            root = ElementTree.fromstring(z.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as e:
        raise UnsupportedFormat(
            f"{path.name}: not a readable Word file ({e.__class__.__name__})."
        ) from None

    def text_of(p: ElementTree.Element) -> str:
        parts = []
        for node in p.iter():
            if node.tag == f"{w}t" and node.text:
                parts.append(node.text)
            elif node.tag == f"{w}tab":
                parts.append("\t")
            elif node.tag in (f"{w}br", f"{w}cr"):
                parts.append(" ")
        return "".join(parts)

    def row_text(tr: ElementTree.Element) -> str:
        cells = [
            " ".join(t.strip() for t in map(text_of, tc.iter(f"{w}p")) if t.strip())
            for tc in tr.findall(f"{w}tc")
        ]
        return TABLE_CELL_SEPARATOR.join(c for c in cells if c)

    paragraphs: list[str] = []
    body = root.find(f"{w}body")
    for block in body if body is not None else []:
        if block.tag == f"{w}tbl":
            paragraphs.extend(row_text(tr) for tr in block.iter(f"{w}tr"))
        else:
            paragraphs.extend(text_of(p) for p in block.iter(f"{w}p"))
    return _paragraph_lines(paragraphs, "docx")


def read_text(path: Path) -> RawDocument:
    """Read a text file. Blank lines separate paragraphs."""
    text = path.read_text(encoding="utf-8", errors="replace")
    return _paragraph_lines(re.split(r"\n\s*\n", text), path.suffix.lower().lstrip("."))


def read_pdf(path: Path) -> RawDocument:
    """Read the text lines of a PDF with their relative widths and block starts.

    Raises:
        UnsupportedFormat: The PDF cannot be opened.
    """
    import pymupdf

    pages: list[list[tuple[str, float, bool]]] = []
    widest = 1.0
    try:
        doc = pymupdf.open(path)
    except pymupdf.FileDataError as e:
        raise UnsupportedFormat(f"{path.name}: the PDF cannot be read ({e})") from None
    with doc:
        for page in doc:
            lines: list[tuple[str, float, bool]] = []
            layout = cast(dict[str, Any], page.get_text("dict"))
            for block in layout["blocks"]:
                if block.get("type") != 0:
                    continue
                first = True
                for line in block["lines"]:
                    text = "".join(span["text"] for span in line["spans"])
                    x0, _, x1, _ = line["bbox"]
                    width = x1 - x0
                    if text.strip():
                        widest = max(widest, width)
                    lines.append((text, width, first))
                    first = False
            pages.append(lines)
    return RawDocument(
        format="pdf",
        pages=[[Line(t, w / widest, b) for t, w, b in page] for page in pages],
    )
