"""Document parser — extracts plain text from DOCX, TXT, MD files."""

import os
from pathlib import Path

from src.config.config_manager import ConfigManager
from src.utils.logger import get_logger


class DocumentParseError(Exception):
    """Raised when document parsing fails."""


class DocumentParser:
    """Multi-format document parser.

    Supports DOCX (via python-docx), TXT, and Markdown out of the box.
    PDF support is optional and can be enabled by installing PyMuPDF.
    """

    def __init__(self, config: ConfigManager | None = None) -> None:
        self.config = config or ConfigManager()
        self.logger = get_logger("document_parser")
        self.supported: set[str] = {f".{f}" for f in self.config.supported_formats}

    def parse(self, file_path: str) -> str:
        """Read file and return plain text content (paragraphs + tables)."""
        if not os.path.exists(file_path):
            raise DocumentParseError(f"File not found: {file_path}")

        ext = Path(file_path).suffix.lower()
        if ext not in self.supported:
            raise DocumentParseError(
                f"Unsupported format '{ext}'. Supported: {self.supported}"
            )

        self.logger.info("Parsing document: %s (%s)", file_path, ext)

        if ext == ".docx":
            text = self._parse_docx(file_path)
        elif ext == ".pdf":
            text = self._parse_pdf(file_path)
        else:  # .txt, .md
            text = self._parse_text(file_path)

        if not text.strip():
            raise DocumentParseError(f"Parsed document is empty: {file_path}")

        self.logger.info("Document parsed: %d characters", len(text))
        return text

    # ------------------------------------------------------------------ #
    #  format-specific parsers                                           #
    # ------------------------------------------------------------------ #
    def _parse_docx(self, file_path: str) -> str:
        """Extract text from DOCX including paragraphs and tables."""
        from docx import Document  # type: ignore

        doc = Document(file_path)
        parts: list[str] = []

        for para in doc.paragraphs:
            text = para.text.strip()
            if text:
                parts.append(text)

        for i, table in enumerate(doc.tables):
            parts.append(f"\n[Table {i + 1}]")
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells]
                parts.append(" | ".join(cells))

        return "\n".join(parts)

    def _parse_pdf(self, file_path: str) -> str:
        """Extract text from PDF (requires PyMuPDF)."""
        try:
            import fitz  # type: ignore  # noqa: F401
        except ImportError:
            raise DocumentParseError(
                "PDF parsing requires PyMuPDF (fitz). Install with: pip install PyMuPDF"
            )
        doc = fitz.open(file_path)
        parts = []
        for page in doc:
            parts.append(page.get_text())
        return "\n".join(parts)

    def _parse_text(self, file_path: str) -> str:
        """Read plain text / Markdown files."""
        with open(file_path, "r", encoding="utf-8") as f:
            return f.read()

    def get_document_name(self, file_path: str) -> str:
        """Return the base file name without extension."""
        return Path(file_path).stem
