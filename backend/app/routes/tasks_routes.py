from __future__ import annotations

import base64
import hashlib
from typing import Annotated, Any
from urllib.parse import parse_qs

from app.core.errors_core import EFHCError
from app.core.logging_core import get_logger
from app.deps import d8, get_db, make_etag
from app.identity.auth_context import AuthContext
from app.identity.auth_dependencies import require_auth_context
from app.identity.auth_provider import AuthProvider
from app.identity.nonfinancial_owner import NonFinancialReadOwner
from app.identity.nonfinancial_read_dependency import (
    get_nonfinancial_read_owner,
)
from app.identity.partner_task_attempt import partner_failure
from app.identity.task_visit_attempt import website_visit_failure
from app.schemas.tasks_api_schemas import (
    ClaimIn,
    ClaimOut,
    CursorPage,
    PartnerTaskCallbackIn,
    PartnerTaskCallbackOut,
    PartnerTaskStartIn,
    PartnerTaskStartOut,
    TaskEarningsOut,
    TaskItem,
    UserTaskItem,
    UserTasksPage,
)
from app.services.tasks_service import (
    claim_task_bonus,
    confirm_partner_task,
    get_task_bonus_earned_total,
    list_tasks_catalog,
    list_user_tasks,
    record_website_visit_redirect,
    start_partner_task,
)
from app.utils.cursor_codec import decode_cursor, encode_cursor
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    Response,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
router = APIRouter(prefix="/tasks", tags=["tasks"])


def _read_bonus_efhc(row: dict[str, Any]) -> str:
    """Read canonical bonus amount with bounded fallback."""
    value = row.get("bonus_efhc")
    return format(d8(value or 0), "f")


def _clamp_limit(limit: int) -> int:
    if limit < 1:
        return 1
    if limit > 100:
        return 100
    return limit


def _decode_after_id(cursor: str | None) -> int | None:
    if not cursor:
        return None
    try:
        payload = decode_cursor(cursor)
        return int(payload["after_id"])
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail="Некорректный cursor",
        ) from exc


@router.get(
    "/catalog",
    response_model=CursorPage,
    summary="Каталог активных заданий",
)
async def get_tasks_catalog(
    response: Response,
    cursor: str | None = None,
    limit: int = 50,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CursorPage:
    limit = _clamp_limit(limit)
    after_id = _decode_after_id(cursor)

    try:
        items_raw, next_after_id = await list_tasks_catalog(
            db,
            after_id=after_id,
            limit=limit,
        )
    except Exception as exc:
        logger.warning("tasks.catalog failed: %s", exc)
        raise HTTPException(
            status_code=500,
            detail="Временная ошибка. Повторите попытку.",
        ) from exc

    items: list[TaskItem] = []
    for it in items_raw:
        items.append(
            TaskItem(
                id=int(it["id"]),
                code=str(it["code"]),
                title=str(it["title"]),
                description=(
                    it.get("description")
                    if it.get("description") is not None
                    else None
                ),
                bonus_efhc=_read_bonus_efhc(it),
                is_active=bool(it.get("is_active", True)),
                kind=(it.get("kind") or it.get("type") or None),
                meta=(it.get("meta") or None),
            )
        )

    next_cursor = (
        encode_cursor({"after_id": int(next_after_id)})
        if next_after_id
        else None
    )
    etag = make_etag(
        {
            "items": [it.model_dump() for it in items],
            "next_cursor": next_cursor,
        }
    )
    response.headers["ETag"] = etag

    return CursorPage(
        items=items,
        next_cursor=next_cursor,
        etag=etag,
    )


async def _build_user_tasks_page(
    response: Response,
    owner: NonFinancialReadOwner,
    cursor: str | None,
    limit: int,
    db: AsyncSession,
    visit_context: AuthContext | None = None,
) -> UserTasksPage:
    limit = _clamp_limit(limit)
    after_id = _decode_after_id(cursor)

    try:
        items_raw, next_after_id = await list_user_tasks(
            db,
            global_id=owner.global_id,
            after_id=after_id,
            limit=limit,
            visit_context=visit_context,
        )
    except Exception as exc:
        logger.warning(
            "tasks.my failed global_id=%s: %s",
            owner.global_id,
            exc,
        )
        raise HTTPException(
            status_code=500,
            detail="Временная ошибка. Повторите попытку.",
        ) from exc

    items: list[UserTaskItem] = []
    for it in items_raw:
        next_available = it.get("next_available_at")
        items.append(
            UserTaskItem(
                id=int(it["id"]) if it.get("id") else None,
                task_id=int(it["task_id"]),
                status=str(it["status"]),
                progress=(
                    it.get("progress")
                    if it.get("progress") is not None
                    else None
                ),
                bonus_efhc=_read_bonus_efhc(it),
                can_claim=bool(it.get("can_claim", False)),
                next_available_at=(
                    next_available.isoformat()
                    if next_available is not None
                    and getattr(
                        next_available,
                        "isoformat",
                        None,
                    )
                    else (
                        str(it.get("next_available_at"))
                        if it.get("next_available_at") is not None
                        else None
                    )
                ),
            )
        )

    next_cursor = (
        encode_cursor({"after_id": int(next_after_id)})
        if next_after_id
        else None
    )
    etag = make_etag(
        {
            "items": [it.model_dump() for it in items],
            "next_cursor": next_cursor,
            "global_id": f"{int(owner.global_id):010d}",
        }
    )
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "no-store"

    return UserTasksPage(
        items=items,
        next_cursor=next_cursor,
        etag=etag,
    )


async def _claim_for_user(
    owner: NonFinancialReadOwner,
    payload: ClaimIn,
    db: AsyncSession,
    idempotency_key: str,
    visit_context: AuthContext | None = None,
) -> ClaimOut:
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Idempotency-Key header is strictly required by canon "
                "for monetary operations."
            ),
        )

    try:
        result = await claim_task_bonus(
            db,
            global_id=owner.global_id,
            task_id=int(payload.task_id),
            idempotency_key=idempotency_key.strip(),
            website_ticket=payload.website_ticket,
            visit_context=visit_context,
        )
    except (EFHCError, HTTPException):
        raise
    except Exception as exc:
        logger.error(
            "tasks.claim failed global_id=%s task_id=%s: %s",
            owner.global_id,
            payload.task_id,
            exc,
        )
        raise HTTPException(
            status_code=500,
            detail="Временная ошибка. Повторите попытку.",
        ) from exc

    return ClaimOut(
        ok=bool(result.ok),
        global_id=f"{int(result.global_id):010d}",
        task_id=int(payload.task_id),
        bonus_efhc=str(d8(getattr(result, "bonus_efhc", None))),
        bonus_balance=str(d8(result.user_bonus_balance)),
        main_balance=str(d8(result.user__main__balance)),
        detail=result.detail or "ok",
    )


@router.get(
    "/earnings/me",
    response_model=TaskEarningsOut,
    summary="Суммарно заработано EFHCb по заданиям и рекламе",
)
async def get_my_task_earnings(
    db: Annotated[AsyncSession, Depends(get_db)],
    owner: Annotated[
        NonFinancialReadOwner,
        Depends(get_nonfinancial_read_owner),
    ],
) -> TaskEarningsOut:
    total = await get_task_bonus_earned_total(
        db,
        global_id=owner.global_id,
    )
    return TaskEarningsOut(
        total_bonus_earned=format(d8(total), "f"),
        bonus_asset="EFHCb",
        includes_ads=True,
    )


@router.get(
    "/my",
    response_model=UserTasksPage,
    summary="Мои задания и статусы",
)
async def get_my_tasks(
    response: Response,
    cursor: str | None = None,
    limit: int = 50,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    owner: Annotated[
        NonFinancialReadOwner,
        Depends(get_nonfinancial_read_owner),
    ],
    context: Annotated[AuthContext, Depends(require_auth_context)],
) -> UserTasksPage:
    return await _build_user_tasks_page(
        response=response,
        owner=owner,
        cursor=cursor,
        limit=limit,
        db=db,
        visit_context=context,
    )


# The capability is in the URL fragment, never in access-log paths or
# Referer.
# GET alone renders a no-write landing page; only its scoped POST issues
# a 303.
_VISIT_OPEN_SCRIPT = """
(() => {
  const ticket = location.hash.slice(1);
  history.replaceState(null, "", location.pathname);
  if (!/^[A-Za-z0-9_.-]{1,2048}$/.test(ticket)) return;
  const form = document.createElement("form");
  form.method = "post";
  form.action = "./redirect";
  const field = document.createElement("input");
  field.type = "hidden";
  field.name = "ticket";
  field.value = ticket;
  form.appendChild(field);
  document.body.appendChild(form);
  form.submit();
})();
""".strip()
_VISIT_OPEN_SCRIPT_HASH = base64.b64encode(
    hashlib.sha256(_VISIT_OPEN_SCRIPT.encode()).digest()
).decode()
_VISIT_REDIRECT_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
}


@router.get("/visit/open", response_class=HTMLResponse)
async def open_website_visit() -> HTMLResponse:
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8><title>EFHC</title>"
        "<p>EFHC</p><script>" + _VISIT_OPEN_SCRIPT + "</script>",
        headers={
            **_VISIT_REDIRECT_HEADERS,
            "Content-Security-Policy": (
                
                    "default-src 'none'; base-uri 'none'; object-src "
                    "'none'; frame-ancestors 'none'; script-src "
                    "'sha256-"
                    f"""{_VISIT_OPEN_SCRIPT_HASH}"""
                    "'; form-action 'self' https: http:"
                
            ),
        },
    )


@router.post(
    "/visit/redirect", response_class=RedirectResponse, status_code=303
)
async def redirect_website_visit(
    request: Request,
    db: Annotated[
        AsyncSession,
        Depends(get_db),
    ],
) -> RedirectResponse:
    # The browser POST has no authority over reward, owner, task or
    # target.
    # The short-lived signed ticket is the only input; GET/preload never
    # pays.
    raw = await request.body()
    if (
        len(raw) > 4096
        or request.headers.get("content-type", "")
        .split(";", 1)[0]
        .strip()
        != "application/x-www-form-urlencoded"
    ):
        raise website_visit_failure()
    try:
        fields = parse_qs(
            raw.decode("ascii"), strict_parsing=True, max_num_fields=1
        )
        values = fields.get("ticket", [])
        if len(values) != 1:
            raise ValueError
    except (UnicodeDecodeError, ValueError):
        raise website_visit_failure() from None
    target = await record_website_visit_redirect(db, ticket=values[0])
    return RedirectResponse(
        target, status_code=303, headers=_VISIT_REDIRECT_HEADERS
    )


@router.post(
    "/claim",
    response_model=ClaimOut,
    summary="Получить бонус за задание",
)
async def post_claim_my_task(
    payload: ClaimIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    owner: Annotated[
        NonFinancialReadOwner,
        Depends(get_nonfinancial_read_owner),
    ],
    context: Annotated[AuthContext, Depends(require_auth_context)],
) -> ClaimOut:
    claim_ik = (
        f"task-claim:G{int(owner.global_id):010d}:"
        f"{int(payload.task_id)}"
    )
    return await _claim_for_user(
        owner=owner,
        payload=payload,
        db=db,
        idempotency_key=claim_ik,
        visit_context=context,
    )


@router.post("/partner/start", response_model=PartnerTaskStartOut)
async def post_partner_task_start(
    payload: PartnerTaskStartIn,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    owner: Annotated[
        NonFinancialReadOwner, Depends(get_nonfinancial_read_owner)
    ],
    context: Annotated[AuthContext, Depends(require_auth_context)],
) -> PartnerTaskStartOut:
    if (
        context.provider is AuthProvider.MOCK
        or context.global_id.value != owner.global_id
        or not context.session_id
    ):
        raise partner_failure()
    result = await start_partner_task(
        db, global_id=owner.global_id, task_id=int(payload.task_id)
    )
    response.headers["Cache-Control"] = "no-store"
    return PartnerTaskStartOut(**result)


@router.post(
    "/partner/callback",
    response_model=PartnerTaskCallbackOut,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": PartnerTaskCallbackIn.model_json_schema()
                },
            },
        }
    },
)
async def post_partner_task_callback(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PartnerTaskCallbackOut:
    # Never reflect untrusted signature/attempt in a generic validation
    # response.
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip()
        != "application/json"
    ):
        raise partner_failure()
    length = request.headers.get("content-length")
    if length is not None and (
        not length.isdecimal() or len(length) > 4 or int(length) > 4096
    ):
        raise partner_failure()
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 4096:
            raise partner_failure()
        raw.extend(chunk)
    try:
        payload = PartnerTaskCallbackIn.model_validate_json(raw)
    except PydanticValidationError:
        raise partner_failure() from None
    # No browser/owner identity or monetary fields from partner input.
    # Only a live stored attempt and its configured Ed25519 signature
    # can pay.
    result = await confirm_partner_task(
        db,
        token=payload.attempt,
        partner_id=payload.partner_id,
        event=payload.event,
        timestamp=payload.timestamp,
        telegram_subject=payload.telegram_subject,
        signature=payload.signature,
    )
    response.headers["Cache-Control"] = "no-store"
    return PartnerTaskCallbackOut(**result)
