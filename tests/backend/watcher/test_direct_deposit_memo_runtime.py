from app.integrations.ton_memo import build_deposit_memo
from app.services.watcher_service import _parse_memo


def test_direct_open_memo_is_recognized_by_watcher_parser() -> None:
    memo = build_deposit_memo(123456789)

    kind, params = _parse_memo(memo)

    assert kind == "simple_efhc"
    assert params == {"tg_id": 123456789}


def test_canonical_direct_deposit_memo_is_not_bad() -> None:
    kind, params = _parse_memo("EFHC:123456789")

    assert kind != "bad"
    assert params["tg_id"] == 123456789


def test_legacy_direct_deposit_memo_still_has_safe_path() -> None:
    kind, params = _parse_memo("EFHC123456789")

    assert kind == "simple_efhc"
    assert params == {"tg_id": 123456789}


def test_credited_journal_projection_does_not_replace_native_transport() -> None:
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    watcher = (root / "backend/app/services/watcher_service.py").read_text()
    persistence = (root / "backend/app/crud/watcher_crud.py").read_text()
    admin = (root / "backend/app/crud/admin/admin_deposit_read_crud.py").read_text()
    assert 'credited_global_id=owner.global_id' in watcher
    assert 'credited_global_id=bound_global_id' in watcher
    assert 'credited_efhc=amt' in watcher
    assert 'credited_efhc=direct_amount' in watcher
    assert '"amount": str(d8(tx.amount))' in watcher
    assert 'resolved_global_id = COALESCE' in persistence
    assert "meta ->> 'credited_efhc'" in admin
