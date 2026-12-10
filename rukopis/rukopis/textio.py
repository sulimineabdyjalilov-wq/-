"""Чтение текста из файлов: .txt, .docx, .pdf, .md, .rtf(упрощённо)."""
import os
import re


def read_text(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".docx":
        try:
            import docx
        except ImportError as e:
            raise RuntimeError("Для .docx установите: pip install python-docx") from e
        d = docx.Document(path)
        return "\n".join(p.text for p in d.paragraphs)
    if ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as e:
            raise RuntimeError("Для .pdf установите: pip install pypdf") from e
        r = PdfReader(path)
        return "\n".join((pg.extract_text() or "") for pg in r.pages)
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp1251", "utf-16"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", "replace")
    if ext == ".rtf":
        text = re.sub(r"\\'([0-9a-f]{2})", lambda m: bytes([int(m.group(1), 16)]).decode("cp1251"), text)
        text = re.sub(r"\\par[d]?", "\n", text)
        text = re.sub(r"\{\\[^{}]*\}|\\[a-z]+-?\d* ?|[{}]", "", text)
    return text
