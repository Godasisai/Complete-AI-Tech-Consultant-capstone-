"""HTML article parser extracting clean structure, tables, lists, and screenshot context."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

from bs4 import BeautifulSoup, NavigableString, Tag

IGNORED_IMAGE_PATTERNS = ("countdownmail.com", "spacer.gif", "pixel.gif", "logo.svg")


@dataclass
class ExtractedImage:
    """Screenshot or diagram found inside an article body with surrounding text."""

    image_url: str
    alt_text: str
    nearby_text: str
    position_index: int


@dataclass
class ParsedArticle:
    """Normalized article representation independent of raw HTML."""

    url: str
    title: str
    category: str
    folder: str
    markdown_body: str
    content_hash: str
    images: list[ExtractedImage] = field(default_factory=list)


def _clean_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _is_valid_article_image(src: str) -> bool:
    if not src or src.startswith("data:image/svg"):
        return False
    lower = src.lower()
    return not any(pat in lower for pat in IGNORED_IMAGE_PATTERNS)


def _table_to_markdown(table: Tag) -> str:
    rows: list[list[str]] = []
    for tr in table.find_all("tr"):
        cells = [_clean_whitespace(c.get_text(" ", strip=True)) for c in tr.find_all(["th", "td"])]
        if any(cells):
            rows.append(cells)
    if not rows:
        return ""
    col_count = max(len(r) for r in rows)
    normalized = [r + [""] * (col_count - len(r)) for r in rows]
    header = "| " + " | ".join(normalized[0]) + " |"
    sep = "| " + " | ".join(["---"] * col_count) + " |"
    body = ["| " + " | ".join(r) + " |" for r in normalized[1:]]
    return "\n".join([header, sep, *body])


def parse_article_html(html: str, url: str) -> ParsedArticle:
    """Extract clean article metadata, structured markdown, and contextualized images from HTML."""
    soup = BeautifulSoup(html, "lxml")

    # 1. Extract category & folder from Freshdesk/BD breadcrumbs
    category = ""
    folder = ""
    breadcrumb = soup.select_one(".breadcrumb")
    if breadcrumb:
        links = [_clean_whitespace(a.get_text(" ", strip=True)) for a in breadcrumb.find_all("a")]
        if len(links) >= 2:
            category = links[1].replace("Section:", "").strip()
        if len(links) >= 3:
            folder = links[2].strip()

    # 2. Locate main article body container (falls back to <main> or <body> for generic HTML)
    container = (
        soup.select_one("article#article-body")
        or soup.select_one(".article-body")
        or soup.select_one("main")
        or soup.body
        or soup
    )

    # Remove noise tags inside container if any
    for noise in container.select("script, style, nav, footer, .article-footer-content, .the-article-link"):
        noise.decompose()

    # 3. Extract title
    title_el = container.select_one("h1.post-title, h1, h2") or soup.select_one("h1.post-title, title")
    title = _clean_whitespace(title_el.get_text(" ", strip=True)) if title_el else url.rsplit("/", 1)[-1]
    title = title.split("|")[0].strip()

    # 4. Walk structural blocks to preserve headings, lists, tables, and exact screenshot placement
    lines: list[str] = []
    images: list[ExtractedImage] = []
    recent_context: list[str] = []

    def push_context(text: str) -> None:
        cleaned = _clean_whitespace(text)
        if cleaned:
            recent_context.append(cleaned)
            if len(recent_context) > 3:
                recent_context.pop(0)

    def handle_img(img_tag: Tag, local_text: str = "") -> str | None:
        src = (img_tag.get("src") or img_tag.get("data-src") or "").strip()
        full_src = urljoin(url, src)
        if not _is_valid_article_image(full_src):
            return None
        idx = len(images)
        alt = _clean_whitespace(img_tag.get("alt") or "")
        ctx_parts = recent_context[-2:]
        if local_text:
            ctx_parts = [*ctx_parts, local_text]
        nearby = " | ".join(p for p in ctx_parts if p) or title
        images.append(
            ExtractedImage(
                image_url=full_src,
                alt_text=alt,
                nearby_text=nearby[:500],
                position_index=idx,
            )
        )
        return f"[SCREENSHOT #{idx + 1}: {alt or 'UI screenshot'}]"

    for elem in container.descendants:
        if isinstance(elem, NavigableString):
            continue
        if not isinstance(elem, Tag):
            continue

        # Skip the duplicate post-title element we already extracted
        if elem == title_el:
            continue

        name = elem.name.lower()
        # Only process leaf/block elements directly to avoid double-counting nested tags
        if name in ("h1", "h2", "h3", "h4"):
            text = _clean_whitespace(elem.get_text(" ", strip=True))
            if text:
                level = min(4, int(name[1]) + 1)
                lines.append(f"\n{'#' * level} {text}\n")
                push_context(text)
        elif name == "p":
            # Avoid nested <p> inside <li> or <td>
            if elem.find_parent(["li", "td", "th"]):
                continue
            p_text = _clean_whitespace(elem.get_text(" ", strip=True))
            parts: list[str] = []
            for child in elem.children:
                if isinstance(child, Tag) and child.name == "img":
                    marker = handle_img(child, p_text)
                    if marker:
                        parts.append(marker)
                elif isinstance(child, Tag):
                    for nested_img in child.find_all("img"):
                        marker = handle_img(nested_img, p_text)
                        if marker:
                            parts.append(marker)
                    t = _clean_whitespace(child.get_text(" ", strip=True))
                    if t:
                        parts.append(t)
                else:
                    t = _clean_whitespace(str(child))
                    if t:
                        parts.append(t)
            joined = " ".join(parts).strip()
            if joined:
                lines.append(joined)
                push_context(joined)
        elif name in ("ul", "ol"):
            if elem.find_parent(["ul", "ol", "td", "th"]):
                continue
            for i, li in enumerate(elem.find_all("li", recursive=False), start=1):
                li_text = _clean_whitespace(li.get_text(" ", strip=True))
                for nested_img in li.find_all("img"):
                    marker = handle_img(nested_img, li_text)
                    if marker:
                        lines.append(marker)
                if li_text:
                    prefix = f"{i}." if name == "ol" else "-"
                    lines.append(f"{prefix} {li_text}")
                    push_context(li_text)
        elif name == "table":
            md_table = _table_to_markdown(elem)
            if md_table:
                lines.append(f"\n{md_table}\n")
                push_context(md_table[:200])
        elif name == "img" and not elem.find_parent(["p", "li"]):
            marker = handle_img(elem)
            if marker:
                lines.append(marker)

    markdown_body = "\n".join(lines).strip()
    if not markdown_body:
        markdown_body = _clean_whitespace(container.get_text(" ", strip=True))

    hash_input = f"{title}\n{markdown_body}\n" + "\n".join(img.image_url for img in images)
    content_hash = hashlib.sha256(hash_input.encode("utf-8")).hexdigest()

    return ParsedArticle(
        url=url,
        title=title,
        category=category,
        folder=folder,
        markdown_body=markdown_body,
        content_hash=content_hash,
        images=images,
    )
