"""OWNER minimums: permit qualified stable upgrades and forbid downgrades."""
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[3]
FLOORS = {
    "backend/requirements.txt": {
        "fastapi": "0.170.1",
        "pydantic": "2.14.4",
        "pydantic-settings": "2.16.4",
        "orjson": "3.13.0",
        "uvicorn": "0.58.0",
        "uvloop": "0.24.0",
        "sqlalchemy": "2.1.10",
        "greenlet": "3.5.6",
        "asyncpg": "0.32.0",
        "psycopg2-binary": "2.9.13",
        "alembic": "1.20.1",
        "httpx": "0.29.0",
        "tenacity": "9.2.1",
        "pytonapi": "2.3.0",
        "toncenter": "0.4.0",
        "aiogram": "3.34.0",
        "openpyxl": "3.1.5",
        "python-dotenv": "1.2.5",
        "pyjwt": "2.15.1",
        "cryptography": "51.0.1",
        "pyyaml": "6.0.5"
    },
    "requirements-dev.txt": {
        "ruff": "0.17.8",
        "mypy": "2.5.0",
        "types-psycopg2": "2.9.21.20261226",
        "types-openpyxl": "3.1.5.20261229",
        "python-json-logger": "4.2.0",
        "pytest": "9.2.0",
        "pytest-asyncio": "1.5.0",
        "httpx": "0.29.0",
        "requests": "2.34.2",
        "bandit": "1.9.4",
        "httpx2": "2.18.2",
        "httpcore2": "2.18.2"
    },
    "requirements-test.txt": {
        "pytest": "9.2.0",
        "pytest-asyncio": "1.5.0",
        "freezegun": "1.5.5",
        "psycopg": "3.3.11",
        "alembic": "1.20.1",
        "pyjwt": "2.15.1",
        "requests": "2.34.2",
        "httpx2": "2.18.2",
        "httpcore2": "2.18.2"
    }
}

def _requirements(path):
    return {
        canonicalize_name(req.name): req
        for line in (ROOT / path).read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
        for req in [Requirement(line.strip())]
    }


def test_direct_python_dependency_minimums_and_runtime_lock():
    lock = _requirements("backend/requirements.lock")
    for path, floors in FLOORS.items():
        actual = _requirements(path)
        assert set(actual) == set(floors), path
        for name, minimum in floors.items():
            specs = list(actual[name].specifier)
            assert len(specs) == 1 and specs[0].operator in {">=", "=="}, name
            candidate = Version(specs[0].version)
            assert not candidate.is_prerelease and not candidate.is_devrelease
            assert candidate >= Version(minimum), (name, candidate, minimum)
            if path == "backend/requirements.txt":
                locked = list(lock[name].specifier)
                assert len(locked) == 1 and locked[0].operator == "=="
                assert Version(locked[0].version) >= candidate, name
                assert not Version(locked[0].version).is_prerelease
