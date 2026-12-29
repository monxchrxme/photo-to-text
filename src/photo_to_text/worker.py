"""Одна очередь распознавания. Новый документ отменяет результаты старой сессии."""

from dataclasses import dataclass, field
from threading import Event

from PIL import Image
from PySide6.QtCore import QObject, Signal, Slot

from .document import Page
from .layout import Box
from .models import Reader, load_reader
from .review import Row


@dataclass(eq=False)
class Job:
    image: Image.Image
    tasks: list[tuple[str, Row, Box]]
    stopped: Event = field(default_factory=Event)

    @classmethod
    def pending(cls, page: Page, names: list[str]) -> "Job":
        tasks = [
            (name, row, row.box) for name in names for row in page.rows if name not in row.answers
        ]
        return cls(page.working, tasks)


class ReaderWorker(QObject):
    progress = Signal(object, str, int)
    answer = Signal(object, object, str, object)
    finished = Signal(object)

    def __init__(self):
        super().__init__()
        self._readers: dict[str, Reader] = {}

    @Slot()
    def release(self):
        # Загрузка и освобождение моделей проходят в одном потоке.
        self._readers.clear()

    @Slot(object)
    def run(self, job: Job):
        # Снимок координат отделён от редактируемых пользователем полей.
        try:
            active = None
            reader = None
            for i, (name, row, coords) in enumerate(job.tasks):
                if job.stopped.is_set():
                    break
                self.progress.emit(job, name, i)
                if name != active:
                    reader = None
                    active = name
                    try:
                        if name not in self._readers:
                            self._readers[name] = load_reader(name)
                        reader = self._readers[name]
                    except Exception:
                        # Сообщения библиотек могут содержать пути и распознанный текст.
                        pass
                if job.stopped.is_set():
                    break
                answer = None
                if reader:
                    try:
                        answer = reader(job.image.crop(coords))
                    except Exception:
                        pass
                if not job.stopped.is_set():
                    self.answer.emit(job, row, name, answer)
        finally:
            self.finished.emit(job)
