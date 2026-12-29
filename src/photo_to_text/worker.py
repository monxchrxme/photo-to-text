"""Одна очередь распознавания. Новый документ отменяет результаты старой сессии."""

from dataclasses import dataclass, field
from threading import Event

from PIL import Image
from PySide6.QtCore import QObject, Signal, Slot

from .models import load_reader
from .review import Box, Row


@dataclass(eq=False)
class Job:
    image: Image.Image
    tasks: list[tuple[str, Row, Box]]
    stopped: Event = field(default_factory=Event)


class ReaderWorker(QObject):
    progress = Signal(object, str, int)
    answer = Signal(object, object, str, object)
    finished = Signal(object)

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
                        reader = load_reader(name)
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
                self.answer.emit(job, row, name, answer)
        finally:
            self.finished.emit(job)
