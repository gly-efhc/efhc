from __future__ import annotations

from typing import Any

from app.contracts.ads_task_policy import AdTaskActivationError
from app.core.errors_core import TelegramTaskActivationError
from app.core.logging_core import get_logger
from app.identity.partner_task_attempt import PartnerTaskActivationError
from app.identity.task_visit_attempt import WebsiteVisitActivationError
from app.schemas.admin.admin_tasks_api_schemas import (
    TaskCreate,
    TaskOut,
    TaskUpdate,
)
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)


class TaskOperationError(Exception):
    def __init__(self, *, status_code: int, detail: Any):
        super().__init__(str(detail))
        self.status_code = status_code
        self.detail = detail


async def create_task_admin_operation(
    db: AsyncSession, *, payload: TaskCreate, operation: Any
) -> TaskOut:
    try:
        data = payload.model_dump()
        obj = await operation(db, data)
        return TaskOut(**obj)
    except (
        TelegramTaskActivationError,
        WebsiteVisitActivationError,
        PartnerTaskActivationError,
        AdTaskActivationError,
    ):
        await db.rollback()
        raise
    except (HTTPException, TaskOperationError):
        raise
    except IntegrityError as e:
        await db.rollback()
        raise TaskOperationError(
            status_code=409,
            detail=(
                'Код задания уже существует или нарушено ограничение БД'
            ),
        ) from e
    except ValueError as e:
        await db.rollback()
        raise TaskOperationError(
            status_code=400,
            detail=str(e),
        ) from e
    except Exception as e:
        logger.exception("admin_create_task failed: %s", e)
        raise TaskOperationError(
            status_code=503,
            detail="Временная ошибка создания задания",
        ) from e


async def update_task_admin_operation(
    db: AsyncSession,
    *,
    task_id: int,
    payload: TaskUpdate,
    operation: Any,
    blocked_error: Any,
) -> TaskOut:
    try:
        patch = payload.model_dump(exclude_unset=True)
        obj = await operation(db, int(task_id), dict(patch))
        if not obj:
            raise TaskOperationError(
                status_code=404,
                detail="Задание не найдено",
            )
        return TaskOut(**obj)
    except (
        TelegramTaskActivationError,
        WebsiteVisitActivationError,
        PartnerTaskActivationError,
        AdTaskActivationError,
    ):
        await db.rollback()
        raise
    except (HTTPException, TaskOperationError):
        raise
    except blocked_error as e:
        await db.rollback()
        raise TaskOperationError(
            status_code=409,
            detail={
                "error": "TASK_CODE_CHANGE_BLOCKED",
                "message": (
                    
                        'Нельзя менять code задания после появления '
                        'истории. Создайте новое задание или сначала '
                        'деактивируйте текущее.'
                    
                ),
                "details": {"blockers": e.blockers},
            },
        ) from e
    except IntegrityError as e:
        await db.rollback()
        raise TaskOperationError(
            status_code=409,
            detail=(
                'Код задания уже существует или нарушено ограничение БД'
            ),
        ) from e
    except Exception as e:
        logger.exception("admin_update_task failed: %s", e)
        raise TaskOperationError(
            status_code=503,
            detail="Временная ошибка обновления задания",
        ) from e


async def delete_task_admin_operation(
    db: AsyncSession,
    *,
    task_id: int,
    operation: Any,
    blocked_error: Any,
) -> None:
    try:
        ok = await operation(db, int(task_id))
        if not ok:
            raise TaskOperationError(
                status_code=404,
                detail="Задание не найдено",
            )
        return None
    except (HTTPException, TaskOperationError):
        raise
    except blocked_error as e:
        await db.rollback()
        raise TaskOperationError(
            status_code=409,
            detail={
                "error": "TASK_DELETE_BLOCKED",
                "message": (
                    "Удаление запрещено: у задания есть история. "
                    "Используйте деактивацию, чтобы сохранить аудит."
                ),
                "details": {"blockers": e.blockers},
            },
        ) from e
    except Exception as e:
        logger.exception("admin_delete_task failed: %s", e)
        raise TaskOperationError(
            status_code=503,
            detail="Временная ошибка удаления задания",
        ) from e


# ----------------------------------------------------------------------
# Витрина заявок по заданию (просмотр)
# ----------------------------------------------------------------------
