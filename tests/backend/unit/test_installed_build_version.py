from types import SimpleNamespace

from app.routes import system_routes


def test_installed_build_uses_runtime_version_and_identifies_test(monkeypatch):
    monkeypatch.setattr(
        system_routes, "get_settings",
        lambda: SimpleNamespace(APP_VERSION="1.0.2", env_normalized="prod"),
    )
    monkeypatch.setenv("EFHC_PACKAGE_KIND", "sfx")
    monkeypatch.delenv("EFHC_DEMO_ENABLED", raising=False)
    monkeypatch.setenv("BUILD_SHA", "a" * 40)
    assert system_routes.installed_build_metadata() == {
        "mode": "sfx", "version": "1.0.2", "revision": "a" * 40,
    }
    monkeypatch.setenv("EFHC_DEMO_ENABLED", "true")
    monkeypatch.setenv("RENDER_GIT_COMMIT", "b" * 40)
    assert system_routes.installed_build_metadata() == {
        "mode": "test", "version": None, "revision": "b" * 40,
    }
    monkeypatch.delenv("EFHC_DEMO_ENABLED")
    monkeypatch.delenv("EFHC_PACKAGE_KIND")
    assert system_routes.installed_build_metadata()["mode"] == "unknown"


def test_unqualified_package_version_is_never_displayed(monkeypatch):
    monkeypatch.setattr(
        system_routes, "get_settings",
        lambda: SimpleNamespace(APP_VERSION="0.0.0", env_normalized="prod"),
    )
    monkeypatch.setenv("EFHC_PACKAGE_KIND", "sfx")
    monkeypatch.delenv("EFHC_DEMO_ENABLED", raising=False)
    monkeypatch.setenv("BUILD_SHA", "not-a-revision")
    assert system_routes.installed_build_metadata() == {
        "mode": "unknown", "version": None, "revision": None,
    }
