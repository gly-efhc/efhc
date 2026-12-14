from app.services.rank_avatar_service import display_rank_avatar
from app.services.profile_avatar_service import META_KEY


def saved(selection):
    return {META_KEY: {"preference": {"schemaVersion": 1, "selection": selection,
            "fallbackIcon": "EI-07"}, "revision": 1, "updatedAt": None}}


def test_rank_avatar_defaults_and_system_selection():
    assert display_rank_avatar(None, []).system_id == "avatar-01"
    assert display_rank_avatar(saved({"kind": "system", "systemId": "avatar-02"}), []).system_id == "avatar-02"
    assert display_rank_avatar(saved({"kind": "system", "systemId": "avatar-09"}), []).system_id == "avatar-01"


def test_rank_selected_photo_projection_has_no_identity_metadata():
    selection = {"kind": "url", "url": "https://example.com/avatar.png",
                 "crop": {"x": 25, "y": 75, "zoom": 150}}
    display = display_rank_avatar(saved(selection), []).model_dump()
    assert display["src"] == selection["url"]
    assert display["crop"] == selection["crop"]
    assert set(display) == {"kind", "system_id", "src", "crop"}
    assert display_rank_avatar(saved({"kind": "provider", "identityId": "123"}), []).kind == "system"
