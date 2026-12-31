# backend/app/routes/admin_tasks_routes.py
# ======================================================================
# Админские HTTP-ручки блока «Задания» (Tasks) EFHC Bot.
#
# Назначение:
# - CRUD заданий.
# - Просмотр пользовательских заявок (submissions) с курсорами.
# - Модерация заявок (approve/reject) с безопасной выплатой через банк.
#
# Канон:
# - Денежные операции требуют Idempotency-Key.
# - Денежные эффекты выполняет только банк (transactions_service).
# - Пагинация без OFFSET: только курсоры encode_cursor/decode_cursor.
# - ETag для кэша списков.
# ======================================================================

from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Annotated, Any

from app.core.logging_core import get_logger
from app.deps import (
    d8,
    decode_cursor_or_400,
    get_db,
    make_etag,
    require_admin,
    require_admin_write,
)
from app.schemas.admin.admin_tasks_api_schemas import (
    PaginatedSubmissions,
    PaginatedTasks,
    SubmissionModerateIn,
    SubmissionOut,
    TaskCreate,
    TaskOut,
    TasksRefreshOut,
    TaskUpdate,
)
from app.schemas.id_schemas import ApiLifetimeId
from app.services.admin import (
    admin_task_operations_service as task_operations,
)
from app.utils.cursor_codec import encode_cursor
from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Response,
    status,
)
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
router = APIRouter(
    prefix="/admin/tasks",
    tags=["admin:tasks"],
    dependencies=[Depends(require_admin)],
)

force_tasks_sync: (
    Callable[[AsyncSession], Awaitable[dict[str, Any]]] | None
)
try:
    from app.services.admin.admin_tasks_service import (
        force_tasks_sync as _force_tasks_sync,
    )

    force_tasks_sync = _force_tasks_sync
except Exception:
    force_tasks_sync = None


def _etag_payload(payload: dict[str, Any]) -> str:
    """ETag хелпер для ответов (детерминированный)."""
    return str(make_etag(payload))


# ----------------------------------------------------------------------
# «Мягкие» импорты сервисов.
# Если сервис недоступен/не импортируется — возвращаем 503.
# ----------------------------------------------------------------------
TaskCodeChangeBlockedError: Any = RuntimeError
TaskDeleteBlockedError: Any = RuntimeError

admin_create_task: (
    Callable[[AsyncSession, dict[str, Any]], Awaitable[dict[str, Any]]]
    | None
)
admin_update_task: (
    Callable[
        [AsyncSession, int, dict[str, Any]],
        Awaitable[dict[str, Any] | None],
    ]
    | None
)
admin_delete_task: Callable[[AsyncSession, int], Awaitable[bool]] | None
admin_get_task: (
    Callable[[AsyncSession, int], Awaitable[dict[str, Any] | None]]
    | None
)
admin_list_tasks: Callable[..., Awaitable[dict[str, Any]]] | None
admin_list_submissions: Callable[..., Awaitable[dict[str, Any]]] | None
moderate_submission_and_pay: (
    Callable[..., Awaitable[dict[str, Any]]] | None
)

try:
    from app.services.tasks_service import (  # type: ignore
        TaskCodeChangeBlockedError as _TaskCodeChangeBlockedError,
    )
    from app.services.tasks_service import (
        TaskDeleteBlockedError as _TaskDeleteBlockedError,
    )
    from app.services.tasks_service import (
        admin_create_task as _admin_create_task,
    )
    from app.services.tasks_service import (
        admin_delete_task as _admin_delete_task,
    )
    from app.services.tasks_service import (
        admin_get_task as _admin_get_task,
    )
    from app.services.tasks_service import (
        admin_list_submissions as _admin_list_submissions,
    )
    from app.services.tasks_service import (
        admin_list_tasks as _admin_list_tasks,
    )
    from app.services.tasks_service import (
        admin_update_task as _admin_update_task,
    )
    from app.services.tasks_service import (
        moderate_submission_and_pay as _moderate_submission_and_pay,
    )

    TaskCodeChangeBlockedError = _TaskCodeChangeBlockedError
    TaskDeleteBlockedError = _TaskDeleteBlockedError
    admin_create_task = _admin_create_task
    admin_update_task = _admin_update_task
    admin_delete_task = _admin_delete_task
    admin_get_task = _admin_get_task
    admin_list_tasks = _admin_list_tasks
    admin_list_submissions = _admin_list_submissions
    moderate_submission_and_pay = _moderate_submission_and_pay
    _TASK_SVC_AVAILABLE = True
except Exception:
    admin_create_task = None
    admin_update_task = None
    admin_delete_task = None
    admin_get_task = None
    admin_list_tasks = None
    admin_list_submissions = None
    moderate_submission_and_pay = None
    _TASK_SVC_AVAILABLE = False


# ----------------------------------------------------------------------
# DTO импортируются из app/schemas/admin.
# ----------------------------------------------------------------------


# The RELEASE Next proxy normalizes a trailing slash before forwarding.
# Both spellings must resolve locally; never redirect to an internal host.
@router.post(
    "",
    response_model=TaskOut,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
)
@router.post(
    "/",
    response_model=TaskOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_task_admin(
    payload: TaskCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    _write_auth: Annotated[Any, Depends(require_admin_write)],
) -> TaskOut:
    """Создать задание (денег не трогает)."""
    if not _TASK_SVC_AVAILABLE or admin_create_task is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="tasks_service недоступен",
        )
    try:
        return await task_operations.create_task_admin_operation(
            db, payload=payload, operation=admin_create_task
        )
    except task_operations.TaskOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.get(
    "",
    response_model=PaginatedTasks,
    include_in_schema=False,
)
@router.get(
    "/",
    response_model=PaginatedTasks,
)
async def list_tasks_admin(
    response: Response,
    limit: int = 50,
    cursor: str | None = None,
    q: Annotated[
        str | None,
        Query(description="Поиск по названию"),
    ] = None,
    active: Annotated[
        bool | None,
        Query(description="Фильтр по активности"),
    ] = None,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PaginatedTasks:
    """Список заданий с курсорами + ETag."""
    if not _TASK_SVC_AVAILABLE or admin_list_tasks is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="tasks_service недоступен",
        )

    after: dict[str, Any] | None = None
    if cursor:
        after = decode_cursor_or_400(cursor)

    try:
        data = await admin_list_tasks(
            db,
            limit=int(limit),
            after=after,
            q=q,
            active=active,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("admin_list_tasks failed: %s", e)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Временная ошибка списка заданий",
        ) from e

    items_raw: list[dict[str, Any]] = list(data.get("items") or [])
    items = [TaskOut(**it) for it in items_raw]
    next_after = data.get("next_after")

    next_cursor: str | None
    if next_after:
        next_cursor = encode_cursor({"after_id": int(next_after)})
    else:
        next_cursor = None

    body = PaginatedTasks(items=items, next_cursor=next_cursor)

    try:
        response.headers["ETag"] = _etag_payload(
            body.model_dump(mode="json")
        )
    except Exception:
        logger.warning("ETag compute failed", exc_info=True)

    return body


# ADMIN_UI_CONNECTED: detail-route используется canonical Tasks Editor
# для просмотра и редактирования выбранного задания.
@router.get(
    "/{task_id}",
    response_model=TaskOut,
)
async def get_task_admin(
    task_id: ApiLifetimeId,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TaskOut:
    """Получить задание по ID."""
    if not _TASK_SVC_AVAILABLE or admin_get_task is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="tasks_service недоступен",
        )
    try:
        obj = await admin_get_task(db, int(task_id))
        if not obj:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Задание не найдено",
            )
        return TaskOut(**obj)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("admin_get_task failed: %s", e)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Временная ошибка получения задания",
        ) from e


@router.patch(
    "/{task_id}",
    response_model=TaskOut,
)
async def update_task_admin(
    task_id: ApiLifetimeId,
    payload: TaskUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    _write_auth: Annotated[Any, Depends(require_admin_write)],
) -> TaskOut:
    """Обновить поля задания (без выплат)."""
    if not _TASK_SVC_AVAILABLE or admin_update_task is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="tasks_service недоступен",
        )
    try:
        return await task_operations.update_task_admin_operation(
            db,
            task_id=task_id,
            payload=payload,
            operation=admin_update_task,
            blocked_error=TaskCodeChangeBlockedError,
        )
    except task_operations.TaskOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.delete(
    "/{task_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_task_admin(
    task_id: ApiLifetimeId,
    db: Annotated[AsyncSession, Depends(get_db)],
    _write_auth: Annotated[Any, Depends(require_admin_write)],
) -> None:
    (
        'Удалить только новое задание без submissions или '
        'runtime-истории.'
    )
    if not _TASK_SVC_AVAILABLE or admin_delete_task is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="tasks_service недоступен",
        )
    try:
        return await task_operations.delete_task_admin_operation(
            db,
            task_id=task_id,
            operation=admin_delete_task,
            blocked_error=TaskDeleteBlockedError,
        )
    except task_operations.TaskOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.get(
    "/{task_id}/subs",
    response_model=PaginatedSubmissions,
)
async def list_task_submissions_admin(
    response: Response,
    task_id: ApiLifetimeId,
    limit: int = 50,
    cursor: str | None = None,
    status_filter: Annotated[
        str | None,
        Query(alias="status", description="PENDING/APPROVED/REJECTED"),
    ] = None,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PaginatedSubmissions:
    """Список заявок по конкретному заданию (курсоры + ETag)."""
    if not _TASK_SVC_AVAILABLE or admin_list_submissions is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="tasks_service недоступен",
        )

    after: dict[str, Any] | None = None
    if cursor:
        after = decode_cursor_or_400(cursor)

    try:
        data = await admin_list_submissions(
            db,
            task_id=int(task_id),
            limit=int(limit),
            after=after,
            status=status_filter,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("admin_list_submissions failed: %s", e)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Временная ошибка списка заявок",
        ) from e

    items_raw: list[dict[str, Any]] = list(data.get("items") or [])
    items = [SubmissionOut(**it) for it in items_raw]
    next_after = data.get("next_after")

    next_cursor: str | None
    if next_after:
        next_cursor = encode_cursor({"after_id": int(next_after)})
    else:
        next_cursor = None

    body = PaginatedSubmissions(items=items, next_cursor=next_cursor)

    try:
        response.headers["ETag"] = _etag_payload(
            body.model_dump(mode="json")
        )
    except Exception:
        logger.warning("ETag compute failed", exc_info=True)

    return body


@router.post(
    "/refresh-statuses",
    response_model=TasksRefreshOut,
)
async def refresh_task_statuses_admin(
    db: Annotated[AsyncSession, Depends(get_db)],
    _write_auth: Annotated[Any, Depends(require_admin_write)],
) -> TasksRefreshOut:
    """Запустить безопасное обслуживание idempotency-locks заданий."""
    if force_tasks_sync is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="admin_tasks_service недоступен",
        )
    try:
        result = await force_tasks_sync(db)
        return TasksRefreshOut(**result)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("refresh_task_statuses_admin failed: %s", e)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Временная ошибка обслуживания задач",
        ) from e


# ----------------------------------------------------------------------
# Модерация заявки (approve/reject) + ВЫПЛАТА бонуса (денежная операция)
# ----------------------------------------------------------------------


@router.post(
    "/submissions/{submission_id}/moderate",
    response_model=SubmissionOut,
)
async def moderate_submission_admin(
    submission_id: ApiLifetimeId,
    payload: SubmissionModerateIn,
    idempotency_key: Annotated[
        str | None,
        Header(alias="Idempotency-Key"),
    ] = None,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    auth: Annotated[Any, Depends(require_admin_write)],
) -> SubmissionOut:
    """Модерация заявки.

    - approve=True: выплата бонуса через банк идемпотентно.
    - approve=False: отклонение без денежных последствий.

    Требование: Idempotency-Key обязателен для денежных операций.
    """
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=("Idempotency-Key обязателен для денежных операций"),
        )

    if not _TASK_SVC_AVAILABLE or moderate_submission_and_pay is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="tasks_service недоступен",
        )

    try:
        override: Decimal | None
        if payload.bonus_override_efhc:
            override = d8(payload.bonus_override_efhc)
        else:
            override = None

        sub = await moderate_submission_and_pay(
            db=db,
            submission_id=int(submission_id),
            approve=bool(payload.approve),
            moderator_global_id=int(auth.global_id),
            moderator_note=(payload.moderator_note or None),
            bonus_override_efhc=override,
            idempotency_key=idempotency_key.strip(),
        )
        return SubmissionOut(**sub)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("moderate_submission_and_pay failed: %s", e)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Временная ошибка модерации",
        ) from e
