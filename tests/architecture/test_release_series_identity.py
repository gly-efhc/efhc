import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/release"))
import release_package as release


def test_baked_series_and_source_identity():
    source = "a" * 40
    files = {release.SERIES_MARKER: b"0006\n",
             release.SOURCE_MARKER: (source + "\n").encode("ascii")}
    metadata = release.package_metadata(files, source, "1.0.2")
    assert release.release_id(metadata) == "1.0.2.0006"
    assert release.package_name("1.0.2", "0006") == "EFHC_Bot_v1_0_2_0006.zip"
    assert release.package_name("1.0.2") == "EFHC_Bot_v1_0_2.zip"
    for series in (b"006\n", b"0000\n", b"1000\n", b"0006", b"0006\n\n"):
        with pytest.raises(ValueError):
            release.package_metadata({**files, release.SERIES_MARKER: series}, source, "1.0.2")
    with pytest.raises(ValueError):
        release.package_metadata({**files, release.SOURCE_MARKER: b"wrong\n"}, source, "1.0.2")


def test_legacy_predecessor_requires_exact_retained_package(tmp_path, monkeypatch):
    package = tmp_path / "prior.zip"
    package.write_bytes(b"verified synthetic prior release")
    checksum = tmp_path / "prior.zip.sha256"
    old = {"source_commit": "a" * 40, "version": "1.0.2"}
    new = {"source_commit": "b" * 40, "version": "1.0.2", "series": "0006"}
    predecessor = {
        **old, "series": "0005", "zip_sha256": hashlib.sha256(package.read_bytes()).hexdigest(),
        "manifest_sha256": "c" * 64, "signer_fingerprint": "D" * 40,
    }
    monkeypatch.setattr(release, "verify", lambda *_: (old, {}))
    with pytest.raises(ValueError, match="predecessor"):
        release.verify_series_transition(old, new, package, checksum)
    eligible = {**new, "legacy_predecessor": predecessor}
    release.verify_series_transition(old, eligible, package, checksum)
    with pytest.raises(ValueError, match="retained"):
        release.verify_series_transition(old, eligible, None, None)
    with pytest.raises(ValueError, match="increase"):
        release.verify_series_transition(old, {**eligible, "series": "0005"}, package, checksum)
    package.write_bytes(b"wrong predecessor")
    with pytest.raises(ValueError, match="attested"):
        release.verify_series_transition(old, eligible, package, checksum)


def test_attested_future_series_monotonic_and_semver_compatible(tmp_path, monkeypatch):
    package = tmp_path / "prior.zip"
    checksum = tmp_path / "prior.zip.sha256"
    old = {"source_commit": "a" * 40, "version": "1.0.2", "series": "0006"}
    target = {"source_commit": "b" * 40, "version": "1.0.2", "series": "0007"}
    monkeypatch.setattr(release, "verify", lambda *_: (old, {}))
    release.verify_series_transition(old, target, package, checksum)
    release.verify_series_transition(old, {**target, "version": "1.0.3"}, package, checksum)
    for bad in ({**target, "series": "0006"}, {**target, "series": "0005"},
                {**target, "version": "1.0.1"}, {**target, "version": "1.0.9"},
                {"source_commit": "b" * 40, "version": "1.0.3"}):
        with pytest.raises(ValueError):
            release.verify_series_transition(old, bad, package, checksum)


def test_legacy_sequential_compatibility_preserved():
    assert release.is_next_version("175.48", "175.49")
    assert not release.is_next_version("175.48", "175.48")
    assert not release.is_next_version("175.48", "175.50")
    assert release.is_next_version("1.0.2", "1.0.3")
    assert not release.is_next_version("1.0.2", "1.0.2")


def test_signed_series_engine_selection_does_not_change_database_policy():
    scripts = Path(release.__file__).parent
    wrapper = (scripts / "sfx_entry.sh").read_text()
    engine = (scripts / "update.sh").read_text()
    guard = 'if [[ "$policy" == ADDITIVE_APPROVED_TABLES || "$target_release_id" =~'
    assert guard in wrapper and guard in engine
    assert wrapper.index('--previous-package "$active_package"') < wrapper.index(guard)
    assert wrapper.index(guard) < wrapper.index('verify "$package" "$checksum" --extract "$signed_engine/release"')
    assert 'if "$candidate_engine"; then' in wrapper  # keep extracted package alive through child exit
    assert engine.index(guard) < engine.index('if [[ "$policy" == ADDITIVE_APPROVED_TABLES ]]; then\n  additive=true')
