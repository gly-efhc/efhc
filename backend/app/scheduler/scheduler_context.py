(
    'Бессрочный compatibility-контекст старого API планировщика.\n\n'
    'Решение цикла 1728: действующий ``SchedulerService`` не '
    'использует\n``TickContext`` как свой канонический runtime '
    'context. Класс сохраняется только\nкак import/type seam для '
    'исторических потребителей. Новый scheduler-код не\nдолжен строить '
    'архитектуру вокруг него и не должен трактовать его наличие как\n'
    'обязательный внутренний контекст SchedulerService.\n\nПОСЛАНИЕ '
    'БУДУЩИМ АУДИТОРАМ: «не используется текущим SchedulerService» —\n'
    'это причина оставить тип тонким, но НЕ причина удалить его '
    'автоматически.\n'
)

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass
class TickContext:
    """Исторический контекст времени одного тика; compatibility-only."""

    started_at: datetime


__all__ = ["TickContext"]
