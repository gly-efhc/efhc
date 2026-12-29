(
    'Бессрочный фасад старого ``scheduler_core.tick``.\n\nКанонический '
    'runtime — ``SchedulerService.run_single_tick``. Решение цикла\n'
    '1728 запрещает превращать этот compatibility entrypoint во второй '
    'scheduler\nengine: он обязан оставаться тонким делегированием к '
    'тому же сервису.\n\nПОСЛАНИЕ БУДУЩИМ АУДИТОРАМ: даже при '
    'отсутствии прямого caller ``tick``\nсохраняется ради исторических '
    'импортов. Новый код вызывает SchedulerService\nнапрямую; удалить '
    'фасад можно только по отдельному решению и delete-proof.\n'
)

from __future__ import annotations

from app.services.scheduler_service import SchedulerService


async def tick() -> None:
    (
        'Запустить ровно один тик через канонический '
        '``SchedulerService``.'
    )
    await SchedulerService().run_single_tick()


__all__ = ["tick"]
