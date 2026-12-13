"""Article HTML parsing: title, sections, tables, lists, images, and hash."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Tag

_CLEANUP_TAGS = (
    "script",
    "style",
    "noscript",
    "nav",
    "footer",
    "aside",
    "form",
    "iframe",
    "svg",
)
_CLEANUP_SELECTORS = (
    ".breadcrumb",
    ".breadcrumbs",
    ".sidebar",
    ".side-bar",
    ".menu",
    ".navbar",
    ".site-header",
    ".site-footer",
    ".cookie",
    ".cookies",
    ".advertisement",
    ".advert",
    ".ad",
    ".social",
    ".share",
    ".related",
    ".comments",
)
_HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")
_BLOCK_TAGS = (*_HEADINGS, "p", "ul", "ol", "table")
_SPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class TableData:
    headers: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    caption: str | None = None

    def to_markdown(self) -> str:
        lines: list[str] = []
        if self.caption:
            lines.append(f"**{self.caption}**")
        if self.headers:
            lines.append(_markdown_row(self.headers))
            lines.append(_markdown_row(["---"] * len(self.headers)))
        lines.extend(_markdown_row(row) for row in self.rows)
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class Section:
    heading: str | None
    level: int
    paragraphs: list[str] = field(default_factory=list)
    lists: list[list[str]] = field(default_factory=list)
    tables: list[TableData] = field(default_factory=list)

    def to_markdown(self) -> str:
        lines: list[str] = []
        if self.heading:
            lines.append(f"{'#' * max(self.level, 1)} {self.heading}")
        lines.extend(self.paragraphs)
        for items in self.lists:
            lines.extend(f"- {item}" for item in items)
        lines.extend(table.to_markdown() for table in self.tables)
        return "\n\n".join(part for part in lines if part)


@dataclass(frozen=True, slots=True)
class ImageRef:
    url: str
    alt: str = ""
    context: str = ""
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True, slots=True)
class ParsedArticle:
    url: str
    title: str
    sections: list[Section]
    images: list[ImageRef]
    content: str
    content_hash: str


def _clean_text(value: str | None) -> str:
    return _SPACE_RE.sub(" ", value or "").strip()


def _int_attr(element: Tag, name: str) -> int | None:
    raw = element.get(name)
    if raw is None:
        return None
    match = re.match(r"\d+", str(raw).strip())
    return int(match.group()) if match else None


def _markdown_cell(value: str) -> str:
    return _clean_text(value).replace("|", "\\|")


def _markdown_row(values: list[str]) -> str:
    return "| " + " | ".join(_markdown_cell(value) for value in values) + " |"


def _remove_boilerplate(soup: BeautifulSoup) -> None:
    for tag in _CLEANUP_TAGS:
        for element in soup.find_all(tag):
            element.decompose()
    for selector in _CLEANUP_SELECTORS:
        for element in soup.select(selector):
            element.decompose()


def _article_root(soup: BeautifulSoup) -> Tag:
    root = (
        soup.find("article")
        or soup.find("main")
        or soup.select_one("[role='main']")
        or soup.select_one(".article-content")
        or soup.select_one("#content")
        or soup.body
        or soup
    )
    return root if isinstance(root, Tag) else soup


def _extract_title(soup: BeautifulSoup, root: Tag) -> str:
    heading = root.find("h1")
    if isinstance(heading, Tag):
        title = _clean_text(heading.get_text(" ", strip=True))
        if title:
            return title

    for meta in soup.find_all("meta"):
        if meta.get("property") == "og:title" and meta.get("content"):
            return _clean_text(meta["content"])

    if soup.title and soup.title.text:
        return _clean_text(soup.title.text)
    return "Untitled article"


def _parse_table(element: Tag) -> TableData:
    caption_tag = element.find("caption")
    caption = (
        _clean_text(caption_tag.get_text(" ", strip=True))
        if isinstance(caption_tag, Tag)
        else None
    )

    headers: list[str] = []
    rows: list[list[str]] = []
    head = element.find("thead")
    header_row = head.find("tr") if isinstance(head, Tag) else None
    if isinstance(header_row, Tag):
        headers = [
            _clean_text(cell.get_text(" ", strip=True))
            for cell in header_row.find_all(["th", "td"])
        ]

    for row in element.find_all("tr"):
        if row is header_row:
            continue
        cells = row.find_all(["th", "td"])
        if not cells:
            continue
        values = [_clean_text(cell.get_text(" ", strip=True)) for cell in cells]
        if not headers and all(cell.name == "th" for cell in cells):
            headers = values
        else:
            rows.append(values)

    return TableData(headers=headers, rows=rows, caption=caption)


def _parse_sections(root: Tag, title: str) -> list[Section]:
    sections: list[Section] = []
    current: Section | None = None

    for element in root.find_all(list(_BLOCK_TAGS)):
        if element.find_parent(["ul", "ol", "table"]) is not None:
            continue

        if element.name in _HEADINGS:
            heading = _clean_text(element.get_text(" ", strip=True))
            if not heading:
                continue
            if element.name == "h1" and heading == title:
                continue
            current = Section(heading=heading, level=int(element.name[1]))
            sections.append(current)
            continue

        if element.name == "p":
            text = _clean_text(element.get_text(" ", strip=True))
            if not text:
                continue
            if current is None:
                current = Section(heading=None, level=0)
                sections.append(current)
            current.paragraphs.append(text)
            continue

        if element.name in {"ul", "ol"}:
            items = [
                _clean_text(item.get_text(" ", strip=True))
                for item in element.find_all("li", recursive=False)
            ]
            items = [item for item in items if item]
            if not items:
                continue
            if current is None:
                current = Section(heading=None, level=0)
                sections.append(current)
            current.lists.append(items)
            continue

        if element.name == "table":
            table = _parse_table(element)
            if not table.headers and not table.rows:
                continue
            if current is None:
                current = Section(heading=None, level=0)
                sections.append(current)
            current.tables.append(table)

    return sections


def _image_context(image: Tag) -> str:
    parent = image.find_parent(["figure", "p", "li", "td"])
    parts: list[str] = []
    if isinstance(parent, Tag):
        if parent.name in {"figure", "p", "li", "td"}:
            previous = parent.find_previous_sibling()
            following = parent.find_next_sibling()
            if isinstance(previous, Tag):
                parts.append(_clean_text(previous.get_text(" ", strip=True)))
            parts.append(_clean_text(parent.get_text(" ", strip=True)))
            if isinstance(following, Tag):
                parts.append(_clean_text(following.get_text(" ", strip=True)))
        else:
            parts.append(_clean_text(parent.get_text(" ", strip=True)))

    context = _clean_text(" ".join(part for part in parts if part))
    if not context:
        previous = image.find_previous(string=True)
        following = image.find_next(string=True)
        context = _clean_text(f"{previous or ''} {following or ''}")
    if not context:
        heading = image.find_previous(list(_HEADINGS))
        if isinstance(heading, Tag):
            context = _clean_text(heading.get_text(" ", strip=True))
    return context[:600]


def _parse_images(root: Tag, base_url: str) -> list[ImageRef]:
    images: dict[str, ImageRef] = {}
    for image in root.find_all("img"):
        source = image.get("src") or image.get("data-src")
        if not source and image.get("srcset"):
            source = str(image["srcset"]).split(",")[0].strip().split(" ")[0]
        if not source or str(source).startswith("data:"):
            continue
        url = urljoin(base_url, str(source).strip())
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or url in images:
            continue
        images[url] = ImageRef(
            url=url,
            alt=_clean_text(image.get("alt", "")),
            context=_image_context(image),
            width=_int_attr(image, "width"),
            height=_int_attr(image, "height"),
        )
    return list(images.values())


def _build_content(title: str, sections: list[Section]) -> str:
    body = "\n\n".join(section.to_markdown() for section in sections)
    return f"{title}\n\n{body}".strip()


def parse_article(html: str, url: str) -> ParsedArticle:
    """Parse an article page into clean, structured content."""
    soup = BeautifulSoup(html, "html.parser")
    _remove_boilerplate(soup)
    root = _article_root(soup)
    title = _extract_title(soup, root)
    sections = _parse_sections(root, title)
    content = _build_content(title, sections)
    images = _parse_images(root, url)
    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return ParsedArticle(
        url=url,
        title=title,
        sections=sections,
        images=images,
        content=content,
        content_hash=content_hash,
    )
