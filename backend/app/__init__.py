# backend/app/__init__.py
# Инициализация серверной части EFHC Bot.
#
# ВАЖНОЕ РЕШЕНИЕ ЦИКЛА 1728 ДЛЯ БУДУЩИХ АУДИТОВ:
# Канонический FastAPI создаётся в app.main, запускается app.main:app.
# create_app() сохранена бессрочно как compatibility import/startup seam.
# Она не должна создавать второй runtime или устанавливать middleware
# и routers повторно. Отсутствие прямых callers не основание для
# удаления: путь нужен внешним импортам и старым инструментам.

from __future__ import annotations

from fastapi import FastAPI

# Package import must remain lightweight. The runtime is imported lazily.


def create_app() -> FastAPI:
    """Вернуть канонический ``app.main.app`` через старый import path.

    Решение цикла 1728: фасад сохраняется бессрочно. Это намеренно тонкая
    обёртка, а не фабрика. Будущему аудиту запрещено «упрощать» её удалением
    только потому, что основной запуск использует ``app.main:app``. Также
    запрещено переносить сюда создание второго FastAPI-приложения: это
    породит два расходящихся runtime-контура.
    """

    from .main import app as main_app

    return main_app


__all__ = ["create_app", "services"]
