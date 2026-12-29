import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_process_update_passes_db_into_dispatcher_feed_update():
    src = read("backend/app/bot/bot.py")
    fn = src.split("async def process_update", 1)[1]
    assert "dp.feed_update(bot, update, db=db)" in fn
    assert "feed_raw_update" not in fn


def test_telegram_webhook_uses_process_update_with_route_db():
    src = read("backend/app/routes/system_routes.py")
    fn = src.split("async def telegram_webhook", 1)[1]
    handler, = [
        node
        for node in ast.parse(src).body
        if isinstance(node, ast.AsyncFunctionDef)
        and node.name == "telegram_webhook"
    ]
    route_call, = [
        node
        for node in ast.walk(handler)
        if isinstance(node, ast.Await)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name)
        and node.value.func.id == "process_verified_update"
    ]
    expected = ast.parse(
        "await process_verified_update("
        "db, payload=payload, register_event=register_event)",
        mode="eval",
    ).body
    assert ast.dump(route_call, include_attributes=False) == ast.dump(
        expected, include_attributes=False
    )
    service = read("backend/app/services/telegram_webhook_service.py")
    use_case, = [
        node
        for node in ast.parse(service).body
        if isinstance(node, ast.AsyncFunctionDef)
        and node.name == "process_verified_update"
    ]
    service_call, = [
        node
        for node in ast.walk(use_case)
        if isinstance(node, ast.Await)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name)
        and node.value.func.id == "process_update"
    ]
    expected = ast.parse(
        "await process_update(db=db, payload=payload)", mode="eval"
    ).body
    assert ast.dump(service_call, include_attributes=False) == ast.dump(
        expected, include_attributes=False
    )
    assert "feed_raw_update" not in fn + service
    assert "dp.bot" not in fn + service


def test_dispatcher_registers_middlewares():
    src = read("backend/app/bot/bot.py")
    fn = src.split("def get_dispatcher", 1)[1]
    fn = fn.split("async def process_update", 1)[0]
    assert "DBSessionMiddleware()" in fn
    assert "UpdateIdempotencyMiddleware()" in fn
    assert "SubscriptionProbeMiddleware()" not in fn
