# -*- coding: utf-8 -*-
"""Text utilities: normalization and chunking."""


def normalize_text(text: str) -> str:
    """Normalize whitespace and line breaks in text."""
    if not text:
        return ""
    # Replace Windows/Mac line endings
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Collapse multiple blank lines
    lines = text.split("\n")
    cleaned: list[str] = []
    prev_blank = False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            if not prev_blank:
                cleaned.append("")
            prev_blank = True
        else:
            cleaned.append(stripped)
            prev_blank = False
    return "\n".join(cleaned).strip()


def chunk_text(text: str, max_chars: int = 12000, overlap: int = 500) -> list[str]:
    """Split text into chunks of approximately *max_chars* with *overlap*.

    Uses a simple character-based approach. For production a token-aware
    splitter could be substituted, but this is sufficient for the prototype.
    """
    if not text or len(text) <= max_chars:
        return [text] if text else []

    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = start + max_chars
        chunk = text[start:end]
        chunks.append(chunk)
        start = end - overlap
    return chunks
