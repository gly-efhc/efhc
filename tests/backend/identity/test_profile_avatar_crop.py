import pytest
from pydantic import ValidationError
from app.schemas.profile_avatar_api_schemas import AvatarEnvelope, AvatarUpdate
from app.services.profile_avatar_service import _read_saved


def payload(selection):
    return {"preference": {"schemaVersion": 1, "selection": selection,
                           "fallbackIcon": "EI-07"}, "expectedRevision": 2}


@pytest.mark.parametrize("selection", [
    {"kind": "url", "url": "https://example.com/photo.png"},
    {"kind": "provider", "identityId": "42"},
])
def test_legacy_preference_and_crop_roundtrip(selection):
    legacy = AvatarUpdate.model_validate(payload(selection))
    assert legacy.model_dump(mode="json", exclude_unset=True) == payload(selection)
    edited = {**selection, "crop": {"x": 0, "y": 100, "zoom": 250}}
    update = AvatarUpdate.model_validate(payload(edited))
    envelope = AvatarEnvelope(preference=update.preference, revision=3, updatedAt=None)
    stored = envelope.model_dump(mode="json", exclude_unset=True)
    assert stored["preference"]["selection"] == edited
    assert _read_saved(stored) == envelope


@pytest.mark.parametrize("crop", [
    {"x": -1, "y": 0, "zoom": 100}, {"x": 0, "y": 101, "zoom": 100},
    {"x": 0, "y": 0, "zoom": 99}, {"x": 0, "y": 0, "zoom": 301},
    {"x": "50", "y": 0, "zoom": 100}, {"x": 0, "y": 0, "zoom": 100, "url": "x"},
])
def test_crop_rejects_invalid_bounds_and_fields(crop):
    with pytest.raises(ValidationError):
        AvatarUpdate.model_validate(payload({"kind": "provider", "identityId": "42", "crop": crop}))


def test_icon_cannot_store_photo_crop():
    with pytest.raises(ValidationError):
        AvatarUpdate.model_validate(payload({"kind": "icon", "crop": {"x": 0, "y": 0, "zoom": 100}}))


def test_old_client_keeps_original_strict_shape_without_mutating_crop():
    from app.routes.profile_avatar_routes import _avatar_for_client

    selection = {"kind": "url", "url": "https://example.com/photo.png",
                 "crop": {"x": 25, "y": 75, "zoom": 150}}
    update = AvatarUpdate.model_validate(payload(selection))
    envelope = AvatarEnvelope(preference=update.preference, revision=3, updatedAt=None)
    old = _avatar_for_client(envelope, False).model_dump(mode="json", exclude_unset=True)
    new = _avatar_for_client(envelope, True).model_dump(mode="json", exclude_unset=True)
    assert "crop" not in old["preference"]["selection"]
    assert new["preference"]["selection"] == selection
    assert old["revision"] == new["revision"] == 3


def test_new_default_is_project_logo_and_legacy_photo_is_preserved():
    from app.services.profile_avatar_service import _default_preference, AVAILABLE_SYSTEM_AVATARS
    assert _default_preference([]).selection.systemId == "avatar-01"
    assert AVAILABLE_SYSTEM_AVATARS == {"avatar-01", "avatar-02"}
    selection = {"kind": "url", "url": "https://example.com/photo.png"}
    update = AvatarUpdate.model_validate(payload(selection))
    envelope = AvatarEnvelope(preference=update.preference, revision=3, updatedAt=None)
    assert _read_saved(envelope.model_dump(mode="json", exclude_unset=True)) == envelope


def test_saved_url_slot_keeps_crop_when_switching_and_legacy_shape_is_unchanged():
    from app.routes.profile_avatar_routes import _avatar_for_client
    from app.services.profile_avatar_service import _saved_url_after_update
    from app.schemas.profile_avatar_api_schemas import SystemChoice
    selection = {"kind": "url", "url": "https://example.com/avatar.png",
                 "crop": {"x": 21, "y": 78, "zoom": 175}}
    url_pref = AvatarUpdate.model_validate(payload(selection)).preference
    previous = AvatarEnvelope(preference=url_pref, revision=3, updatedAt=None)
    system = SystemChoice(kind="system", systemId="avatar-01")
    saved = _saved_url_after_update(previous, system, retain_saved_url=True, remove_saved_url=False)
    assert saved.model_dump(mode="json") == selection
    switched = AvatarEnvelope(preference=url_pref.model_copy(update={"selection": system}),
                              revision=4, updatedAt=None, savedUrl=saved)
    restored = _read_saved(switched.model_dump(mode="json", exclude_unset=True))
    assert restored == switched
    assert _saved_url_after_update(restored, system, retain_saved_url=True, remove_saved_url=False) == saved
    assert _saved_url_after_update(restored, system, retain_saved_url=True, remove_saved_url=True) is None
    assert _saved_url_after_update(previous, system, retain_saved_url=False, remove_saved_url=False) is None
    for include_crop in (False, True):
        assert "savedUrl" not in _avatar_for_client(restored, include_crop).model_dump(mode="json", exclude_unset=True)
    assert _avatar_for_client(restored, True, True).savedUrl == saved
