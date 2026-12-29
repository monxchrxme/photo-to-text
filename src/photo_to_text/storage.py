"""Запись из памяти в выбранную папку с заменой только после успешной сборки."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO


def file_version(path: Path) -> tuple[int, int, int, int] | None:
    """Замечаем перемещение, замену или редактирование сессии из другого окна."""
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


@contextmanager
def atomic_writer(path: Path) -> Iterator[BinaryIO]:
    # Временный файл создаётся в той же файловой системе, на macOS с правами 0600.
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
