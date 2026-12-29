(
    'Бессрочный фасад исторических импортов базы данных EFHC.\n\n'
    'Каноническая реализация находится в ``app.core.database_core``.\n'
    '\nРешение цикла 1728 для будущих аудитов:\n- этот модуль '
    'намеренно НЕ создаёт второй engine или session factory;\n- '
    '``get_engine`` и ``get_session_factory`` должны оставаться '
    'точными\n  реэкспортами канонической реализации;\n- отсутствие '
    'текущего caller не является доказательством, что import path\n  '
    'можно удалить: он сохранён как постоянный compatibility '
    'contract;\n- новый код должен импортировать канонический модуль '
    'напрямую, но cleanup\n  не имеет права удалять этот фасад без '
    'отдельного решения пользователя и\n  полного delete-proof.\n'
)

from __future__ import annotations

from app.core.database_core import get_engine, get_session_factory

__all__ = ["get_engine", "get_session_factory"]
