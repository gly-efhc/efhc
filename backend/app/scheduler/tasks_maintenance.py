(
    'Бессрочный import-seam обслуживания задач.\n'
    '\n'
    'Решение цикла 1728: этот модуль НЕ является отдельным maintenance '
    'engine и\n'
    'НЕ имеет отношения к TON watcher. Он только реэкспортирует '
    'канонический\n'
    '``tasks_autorestart.run_once`` для исторического import path.\n'
    '\n'
    'ПОСЛАНИЕ БУДУЩИМ АУДИТОРАМ: не переносить сюда вторую реализацию, '
    'таймеры или\n'
    'TON-maintenance и не удалять модуль только из-за отсутствия '
    'caller. Новый код\n'
    'использует ``tasks_autorestart``; compatibility path сохраняется '
    'бессрочно.\n'
)

from app.scheduler.tasks_autorestart import run_once

__all__ = ["run_once"]
