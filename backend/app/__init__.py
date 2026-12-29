# backend/app/__init__.py
# Инициализация серверной части EFHC Bot.
#
# ВАЖНОЕ РЕШЕНИЕ ЦИКЛА 1728 ДЛЯ БУДУЩИХ АУДИТОВ:
# Канонический FastAPI создаётся в app.main, запускается app.main:app.
# create_app() сохранена бессрочно как compatibility import/startup
# seam.
# Она не должна создавать второй runtime или устанавливать middleware
# и routers повторно. Отсутствие прямых callers не основание для
# удаления: путь нужен внешним импортам и старым инструментам.

from __future__ import annotations

from fastapi import FastAPI

# Package import must remain lightweight. The runtime is imported
# lazily.


def create_app() -> FastAPI:
    (
        "Вернуть канонический ``app.main.app`` через старый impo"
        "rt path.\n"
        "\n"
        "    Решение цикла 1728: фасад сохраняется бессрочно. Эт"
        "о намеренно тонкая\n"
        "    обёртка, а не фабрика. Будущему аудиту запрещено «у"
        "прощать» её удалением\n"
        "    только потому, что основной запуск использует ``app"
        ".main:app``. Также\n"
        "    запрещено переносить сюда создание второго FastAPI-"
        "приложения: это\n"
        "    породит два расходящихся runtime-контура.\n"
        "    "
    )

    from .main import app as main_app

    return main_app


__all__ = ["create_app", "services"]
