import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "backend/app/bot/handlers/start_handlers.py"


def test_start_referral_payload_parser_preserves_invalid_payload():
    src = SRC.read_text(encoding="utf-8")
    assert "def _extract_start_payload" in src
    assert "split(maxsplit=1)" in src
    assert "payload = parts[1].strip()" in src
    assert "normalize_referral_start_param" not in src


def test_start_referral_is_atomic_with_first_user_creation():
    src = SRC.read_text(encoding="utf-8")
    handler, = [
        node
        for node in ast.parse(src).body
        if isinstance(node, ast.AsyncFunctionDef)
        and node.name == "cmd_start"
    ]
    payload, = [
        node
        for node in ast.walk(handler)
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "payload"
            for target in node.targets
        )
    ]
    extract, = [
        node
        for node in ast.walk(payload.value)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_extract_start_payload"
    ]
    assert ast.dump(extract, include_attributes=False) == ast.dump(
        ast.parse("_extract_start_payload(message)", mode="eval").body,
        include_attributes=False,
    )
    awaits = [
        node
        for node in ast.walk(handler)
        if isinstance(node, ast.Await)
        and isinstance(node.value, ast.Call)
    ]
    onboard = [
        node
        for node in awaits
        if isinstance(node.value.func, ast.Name)
        and node.value.func.id
        == "onboard_user_at_first_creation_in_transaction"
    ]
    assert len(onboard) == 2
    entry, = [
        node
        for node in awaits
        if isinstance(node.value.func, ast.Attribute)
        and isinstance(node.value.func.value, ast.Name)
        and node.value.func.value.id == "message"
        and node.value.func.attr == "answer_animation"
    ]
    for node in onboard:
        assert payload.lineno < node.lineno < entry.lineno
        assert [ast.unparse(arg) for arg in node.value.args] == ["db"]
        keywords = {
            kw.arg: ast.unparse(kw.value) for kw in node.value.keywords
        }
        assert keywords["start_param"] == "payload"
        assert keywords["tg_id"] == "tg_id"
        assert keywords["telegram_profile"] == "telegram_profile"
    assert "required_channel_id" not in src
    assert "is_subscribed" not in src
    assert "await ensure_user" not in src
    assert "attach_referral_code_for_user" not in src


def test_invalid_referral_no_longer_blocks_normal_entry():
    src = SRC.read_text(encoding="utf-8")
    assert "except ReferralOnboardingRejected" not in src
    assert "deferred_referral = None" in src
    assert "kb_start_entry(referral_start_param=deferred_referral)" in src
    assert src.index("await onboard_user_at_first_creation_in_transaction") < src.index(
        "await message.answer_animation"
    )


def test_missing_social_name_defers_registration_and_preserves_referral():
    src = SRC.read_text(encoding="utf-8")
    assert "if username is not None:" in src
    assert "TelegramProfileFields.from_verified" in src
    assert "username = telegram_profile.display_name" in src
    assert "telegram_profile=telegram_profile" in src
    assert "allow_registration=False" in src
    assert 'result.reason == "registration_deferred_with_referral"' in src
    assert "deferred_referral = payload" in src
    assert "kb_start_entry(referral_start_param=deferred_referral)" in src
