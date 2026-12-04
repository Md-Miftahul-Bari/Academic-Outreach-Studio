"""CV parsing and metadata extraction (PDF, DOCX, TXT/MD) with zero-dependency fallbacks."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path


def extract_text_from_docx(path: Path) -> str:
    try:
        import docx  # type: ignore

        doc = docx.Document(str(path))
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                row_text = " | ".join(c.text.strip() for c in row.cells if c.text.strip())
                if row_text:
                    parts.append(row_text)
        return "\n".join(parts).strip()
    except ImportError:
        pass

    # Standard-library fallback: .docx is a ZIP archive containing word/document.xml
    with zipfile.ZipFile(path, "r") as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    paragraphs: list[str] = []
    for p_elem in root.iter():
        if p_elem.tag.endswith("}p"):
            texts = [t.text for t in p_elem.iter() if t.tag.endswith("}t") and t.text]
            line = "".join(texts).strip()
            if line:
                paragraphs.append(line)
    return "\n".join(paragraphs).strip()


def extract_text_from_pdf(path: Path) -> tuple[str, str]:
    """Returns (extracted_text, warning_message)."""
    # 1. pypdf
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(str(path))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
        text = "\n\n".join(p for p in pages if p).strip()
        if text:
            return text, ""
    except ImportError:
        pass
    except Exception as exc:
        return "", f"PDF extraction error with pypdf: {exc}"

    # 2. PyPDF2 fallback
    try:
        from PyPDF2 import PdfReader  # type: ignore

        reader = PdfReader(str(path))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
        text = "\n\n".join(p for p in pages if p).strip()
        if text:
            return text, ""
    except ImportError:
        pass
    except Exception:
        pass

    # 3. pdfplumber fallback
    try:
        import pdfplumber  # type: ignore

        with pdfplumber.open(str(path)) as pdf:
            pages = [(page.extract_text() or "").strip() for page in pdf.pages]
        text = "\n\n".join(p for p in pages if p).strip()
        if text:
            return text, ""
    except ImportError:
        pass
    except Exception:
        pass

    # 4. PyMuPDF (fitz) fallback
    try:
        import fitz  # type: ignore

        doc = fitz.open(str(path))
        pages = [page.get_text().strip() for page in doc]
        text = "\n\n".join(p for p in pages if p).strip()
        if text:
            return text, ""
    except ImportError:
        pass
    except Exception:
        pass

    return (
        "",
        "CV PDF saved for email attachment, but no PDF text reader (pypdf) is installed. "
        "Run 'pip install -r requirements.txt' or paste your CV text into the box below.",
    )


def parse_cv_file(path: Path) -> tuple[str, str]:
    """Extracts readable text from a CV file (.pdf, .docx, .txt, .md)."""
    if not path.is_file():
        return "", f"File not found: {path}"

    ext = path.suffix.lower()
    if ext in {".txt", ".md"}:
        try:
            return path.read_text(encoding="utf-8-sig").strip(), ""
        except UnicodeDecodeError:
            return path.read_text(encoding="gb18030", errors="replace").strip(), ""
    if ext == ".docx":
        try:
            return extract_text_from_docx(path), ""
        except Exception as exc:
            return "", f"Failed to read DOCX: {exc}"
    if ext == ".pdf":
        return extract_text_from_pdf(path)

    return "", f"Unsupported CV text format '{ext}' (file saved for attachment; paste text below)."


def infer_sender_profile(cv_text: str) -> dict[str, str]:
    """Best-effort extraction of sender name, email, phone, links, and key highlights from CV text."""
    lines = [ln.strip() for ln in cv_text.splitlines() if ln.strip()]
    name = ""
    if lines:
        first = lines[0]
        if len(first) <= 60 and "@" not in first and "http" not in first.lower():
            name = re.sub(r"\s+", " ", first).strip()

    emails = re.findall(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", cv_text)
    email = emails[0] if emails else ""

    phone_match = re.search(r"(\+\d{1,3}[\s\-]?\d[\d\s\-]{7,15}\d)", cv_text)
    phone = phone_match.group(1).strip() if phone_match else ""

    github_match = re.search(r"(https?://(?:www\.)?github\.com/[^\s,|;]+|github\.com/[^\s,|;]+)", cv_text, re.I)
    github = github_match.group(1).strip() if github_match else ""
    if github and not github.lower().startswith("http"):
        github = "https://" + github

    orcid_match = re.search(r"\b(\d{4}-\d{4}-\d{4}-\d{3}[0-9X])\b", cv_text)
    orcid = orcid_match.group(1) if orcid_match else ""

    return {
        "name": name,
        "email": email,
        "phone": phone,
        "github": github,
        "orcid": orcid,
    }
