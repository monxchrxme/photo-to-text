"""Экспорт только окончательного текста. До записи DOCX собирается в памяти."""

import os
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from docx import Document
from docx.shared import Inches, Pt
from msoffcrypto.format.ooxml import OOXMLFile


def document_bytes(lines: list[str], password: str | None = None) -> bytes:
    if not any(s.strip() for s in lines):
        raise ValueError("Нет текста для сохранения")
    doc = Document()
    section = doc.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.left_margin = section.right_margin = Inches(1)
    section.top_margin = section.bottom_margin = Inches(1)
    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(12)
    style.paragraph_format.line_spacing = 1.1
    style.paragraph_format.space_before = Pt(0)
    style.paragraph_format.space_after = Pt(6)
    props = doc.core_properties
    props.author = props.last_modified_by = props.comments = ""
    for line in lines:
        # Номер уже входит в текст строки. Не добавляем второй номер списка.
        doc.add_paragraph(line)
    plain = BytesIO()
    doc.save(plain)
    if password is None:
        return plain.getvalue()
    if not password:
        raise ValueError("Пустой пароль")
    plain.seek(0)
    encrypted = BytesIO()
    OOXMLFile(plain).encrypt(password, encrypted)
    # При ошибке никогда не переходим на незашифрованный файл.
    encrypted.seek(0)
    check = OOXMLFile(encrypted)
    check.load_key(password=password, verify_password=True)
    restored = BytesIO()
    check.decrypt(restored, verify_integrity=True)
    if restored.getvalue() != plain.getvalue():
        raise ValueError("Ошибка проверки документа")
    return encrypted.getvalue()


def save_docx(path: Path, lines: list[str], password: str | None = None) -> None:
    if path.suffix.lower() != ".docx":
        raise ValueError("Нужно расширение .docx")
    payload = document_bytes(lines, password)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(payload)
            stream.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
