import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePosixPath

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from markdown_it import MarkdownIt
from pypdf import PdfReader
from pypdf.errors import PdfReadError

HEADINGS = {f"h{level}" for level in range(1, 7)}
BLOCKS = {
    "address",
    "blockquote",
    "br",
    "div",
    "li",
    "p",
    "pre",
    "section",
    "td",
    "th",
    "tr",
}


class InvalidDocument(ValueError):
    pass


@dataclass
class Section:
    heading: str | None
    page: int | None
    text: str


def clean(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[^\S\n]+", " ", text)).strip()


def load_document(filename: str, raw: bytes) -> list[Section]:
    suffix = PurePosixPath(filename).suffix.lower()
    sections: list[Section] = []
    if suffix == ".pdf":
        try:
            reader = PdfReader(BytesIO(raw))
            if reader.is_encrypted or len(reader.pages) > 200:
                raise InvalidDocument(
                    "PDFs must be unencrypted and have at most 200 pages."
                )
            sections = [
                Section(None, i, page.extract_text() or "")
                for i, page in enumerate(reader.pages, start=1)
            ]
        except (PdfReadError, ValueError, RecursionError) as exc:
            if isinstance(exc, InvalidDocument):
                raise
            raise InvalidDocument("The PDF could not be read.") from exc
    elif suffix in {".md", ".markdown", ".txt", ".html", ".htm"}:
        try:
            text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError as exc:
            raise InvalidDocument(
                "Text, Markdown and HTML uploads must use UTF-8."
            ) from exc
        if suffix in {".md", ".markdown"}:
            text = MarkdownIt("commonmark").enable("table").render(text)
        if suffix == ".txt":
            sections = [Section(None, None, text)]
        else:
            sections = html_sections(text)
    else:
        raise InvalidDocument("Supported uploads are Markdown, text, HTML and PDF.")
    result = [
        Section(item.heading, item.page, cleaned)
        for item in sections
        if (cleaned := clean(item.text))
    ]
    if not result:
        raise InvalidDocument(
            "No extractable text was found. Scanned PDFs require OCR before upload."
        )
    if sum(len(item.text) for item in result) > 500_000:
        raise InvalidDocument(
            "Extracted text is limited to 500,000 characters per document."
        )
    return result


def html_sections(text: str) -> list[Section]:
    soup = BeautifulSoup(text, "html.parser")
    for element in soup(["script", "style", "template", "noscript"]):
        element.decompose()
    root = soup.body or soup
    for block in root.find_all(BLOCKS):
        block.insert_before("\n")
        block.insert_after("\n")

    items: list[Section] = []
    lines: list[str] = []
    heading = None
    for node in root.descendants:
        if isinstance(node, Tag) and node.name in HEADINGS:
            items.append(Section(heading, None, "".join(lines)))
            heading = clean(node.get_text())
            lines = []
        elif isinstance(node, NavigableString) and not isinstance(node, Comment):
            if node.find_parent(HEADINGS) is None:
                lines.append(str(node))
    items.append(Section(heading, None, "".join(lines)))
    return items
