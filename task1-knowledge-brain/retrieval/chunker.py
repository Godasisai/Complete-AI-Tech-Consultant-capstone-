"""Structure-aware and fixed-size document chunkers with image context linking."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field


@dataclass
class ChunkRecord:
    """Single searchable chunk linked to its parent article, section, and screenshots."""

    id: str
    article_id: int
    article_title: str
    url: str
    section_heading: str
    chunk_index: int
    content: str
    image_refs: list[dict] = field(default_factory=list)
    token_count: int = 0

    def to_embedding_text(self) -> str:
        """Build enriched text for indexing, combining article metadata, body, and screenshot descriptions."""
        parts = [f"Article: {self.article_title}"]
        if self.section_heading:
            parts.append(f"Section: {self.section_heading}")
        parts.append(self.content)
        for img in self.image_refs:
            desc = img.get("vision_description") or ""
            if desc:
                parts.append(f"[Screenshot info: {desc}]")
        return "\n".join(parts)


_SCREENSHOT_MARKER_RE = re.compile(r"\[SCREENSHOT #(\d+):[^\]]*\]")
_HEADING_RE = re.compile(r"^(#{2,4})\s+(.+)$")


def _estimate_tokens(text: str) -> int:
    return max(1, int(len(text.split()) * 1.3))


def _attach_images_for_text(text: str, images_by_pos: dict[int, dict]) -> list[dict]:
    refs: list[dict] = []
    seen: set[int] = set()
    for match in _SCREENSHOT_MARKER_RE.finditer(text):
        pos_one_based = int(match.group(1))
        pos_zero = pos_one_based - 1
        if pos_zero in images_by_pos and pos_zero not in seen:
            seen.add(pos_zero)
            refs.append(images_by_pos[pos_zero])
    return refs


def _make_chunk_id(article_id: int, strategy: str, idx: int, content: str) -> str:
    digest = hashlib.sha256(f"{article_id}:{strategy}:{idx}:{content[:120]}".encode("utf-8")).hexdigest()[:16]
    return f"art{article_id}_{idx}_{digest}"


def chunk_article(
    article_id: int,
    article_title: str,
    url: str,
    markdown_body: str,
    images: list[dict] | None = None,
    *,
    strategy: str = "semantic",
    max_words: int = 240,
    overlap_words: int = 40,
) -> list[ChunkRecord]:
    """Split an article into searchable chunks while preserving headings, tables, and screenshot links."""
    images_by_pos = {int(img.get("position_index", i)): img for i, img in enumerate(images or [])}

    if strategy == "fixed":
        return _chunk_fixed(
            article_id, article_title, url, markdown_body, images_by_pos, max_words=max_words, overlap_words=overlap_words
        )

    # Split into heading-bounded sections first
    sections: list[tuple[str, list[str]]] = []
    current_heading = "Overview"
    current_lines: list[str] = []

    for line in markdown_body.splitlines():
        m = _HEADING_RE.match(line.strip())
        if m:
            if current_lines and any(l.strip() for l in current_lines):
                sections.append((current_heading, current_lines))
            current_heading = m.group(2).strip()
            current_lines = []
        else:
            current_lines.append(line)

    if current_lines and any(l.strip() for l in current_lines):
        sections.append((current_heading, current_lines))

    if not sections:
        sections = [("Overview", [markdown_body])]

    chunks: list[ChunkRecord] = []
    chunk_idx = 0

    for heading, sec_lines in sections:
        # Group lines into logical blocks so Markdown tables and list steps stay together where possible
        blocks: list[str] = []
        buf: list[str] = []
        in_table = False

        for line in sec_lines:
            stripped = line.strip()
            is_table_line = stripped.startswith("|") and stripped.endswith("|")
            if is_table_line:
                if not in_table and buf:
                    blocks.append("\n".join(buf))
                    buf = []
                in_table = True
                buf.append(line)
            else:
                if in_table:
                    blocks.append("\n".join(buf))
                    buf = []
                    in_table = False
                if not stripped and buf:
                    blocks.append("\n".join(buf))
                    buf = []
                elif stripped:
                    buf.append(line)
        if buf:
            blocks.append("\n".join(buf))

        # Pack blocks up to max_words with overlap from previous block when splitting a long section
        current_blocks: list[str] = []
        current_words = 0

        for blk in blocks:
            blk_words = len(blk.split())
            if current_blocks and current_words + blk_words > max_words:
                text = "\n".join(current_blocks).strip()
                chunks.append(
                    ChunkRecord(
                        id=_make_chunk_id(article_id, strategy, chunk_idx, text),
                        article_id=article_id,
                        article_title=article_title,
                        url=url,
                        section_heading=heading,
                        chunk_index=chunk_idx,
                        content=text,
                        image_refs=_attach_images_for_text(text, images_by_pos),
                        token_count=_estimate_tokens(text),
                    )
                )
                chunk_idx += 1
                # Carry trailing overlap words from last block
                tail_words = current_blocks[-1].split()[-overlap_words:]
                overlap_str = " ".join(tail_words) if tail_words else ""
                current_blocks = [overlap_str, blk] if overlap_str else [blk]
                current_words = sum(len(b.split()) for b in current_blocks)
            else:
                current_blocks.append(blk)
                current_words += blk_words

        if current_blocks:
            text = "\n".join(current_blocks).strip()
            chunks.append(
                ChunkRecord(
                    id=_make_chunk_id(article_id, strategy, chunk_idx, text),
                    article_id=article_id,
                    article_title=article_title,
                    url=url,
                    section_heading=heading,
                    chunk_index=chunk_idx,
                    content=text,
                    image_refs=_attach_images_for_text(text, images_by_pos),
                    token_count=_estimate_tokens(text),
                )
            )
            chunk_idx += 1

    # If an article had images that weren't matched inside markers (e.g., empty body), attach to first chunk
    if chunks and images_by_pos and not any(c.image_refs for c in chunks):
        chunks[0].image_refs = list(images_by_pos.values())

    return chunks


def _chunk_fixed(
    article_id: int,
    article_title: str,
    url: str,
    markdown_body: str,
    images_by_pos: dict[int, dict],
    *,
    max_words: int,
    overlap_words: int,
) -> list[ChunkRecord]:
    words = markdown_body.split()
    if not words:
        return []
    step = max(1, max_words - overlap_words)
    chunks: list[ChunkRecord] = []
    for idx, start in enumerate(range(0, len(words), step)):
        text = " ".join(words[start : start + max_words])
        chunks.append(
            ChunkRecord(
                id=_make_chunk_id(article_id, "fixed", idx, text),
                article_id=article_id,
                article_title=article_title,
                url=url,
                section_heading="Fixed Window",
                chunk_index=idx,
                content=text,
                image_refs=_attach_images_for_text(text, images_by_pos),
                token_count=_estimate_tokens(text),
            )
        )
    return chunks


def serialize_image_refs(refs: list[dict]) -> str:
    return json.dumps(refs, ensure_ascii=False)
