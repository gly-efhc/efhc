from app.routes import referrals_routes


def test_referral_bind_route_is_not_exposed() -> None:
    paths = {
        getattr(route, "path", "")
        for route in referrals_routes.router.routes
    }
    assert "/bind" not in paths
    assert "/attach" not in paths
    assert not hasattr(referrals_routes, "bind_referral_code")
    assert not hasattr(referrals_routes, "attach_referral_code")


def test_only_verified_referral_entry_accepts_post() -> None:
    methods_by_path = {
        getattr(route, "path", ""): set(getattr(route, "methods", set()))
        for route in referrals_routes.router.routes
    }
    assert methods_by_path
    assert {path for path, methods in methods_by_path.items() if "POST" in methods} == {"/referrals/entry"}


def test_referral_entry_request_cannot_choose_invitee() -> None:
    from pydantic import ValidationError
    import pytest

    with pytest.raises(ValidationError):
        referrals_routes.ReferralEntryIn.model_validate({
            "referral_start_param": "ref_SAMPLE",
            "global_id": "0000000042",
        })
