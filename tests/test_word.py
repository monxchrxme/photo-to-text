from io import BytesIO
from zipfile import ZipFile

import pytest

pytest.importorskip("docx")
pytest.importorskip("msoffcrypto")

from docx import Document
from msoffcrypto import OfficeFile
from msoffcrypto.exceptions import InvalidKeyError

from photo_to_text.word import document_bytes, save_docx

LINES = ["1. Тест  I0l   $&<A>  ", "2. кириллица А\tLatin A", "", "3. строка\nпометка"]


def test_plain_docx_preserves_values_and_order(tmp_path):
    out = tmp_path / "result.docx"
    save_docx(out, LINES)
    doc = Document(out)
    assert [p.text for p in doc.paragraphs] == LINES
    assert doc.core_properties.author == ""
    with ZipFile(out) as z:
        assert not any(key.startswith("word/media/") for key in z.namelist())


def test_protected_docx_roundtrip_and_wrong_password(tmp_path):
    out = tmp_path / "result.docx"
    save_docx(out, LINES, "Вымышленный тест! 321")
    locked = OfficeFile(BytesIO(out.read_bytes()))
    assert locked.is_encrypted()
    with pytest.raises(InvalidKeyError):
        locked.load_key(password="wrong", verify_password=True)
    locked.load_key(password="Вымышленный тест! 321", verify_password=True)
    plain = BytesIO()
    locked.decrypt(plain, verify_integrity=True)
    assert [p.text for p in Document(plain).paragraphs] == LINES
    assert list(tmp_path.iterdir()) == [out]


def test_export_failure_preserves_existing_file(tmp_path, monkeypatch):
    out = tmp_path / "result.docx"
    out.write_bytes(b"existing")
    with pytest.raises(ValueError):
        save_docx(out, LINES, "")

    def fail(*args):
        raise OSError("read only")

    monkeypatch.setattr("photo_to_text.storage.os.replace", fail)
    with pytest.raises(OSError):
        save_docx(out, LINES)
    assert out.read_bytes() == b"existing"
    assert list(tmp_path.iterdir()) == [out]
    with pytest.raises(ValueError):
        document_bytes(["", "  "])
