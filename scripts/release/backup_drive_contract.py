"""Load the exact shared stdlib Drive coordinator on a host without FastAPI.

The TEST adapter imports the same file normally from the backend package.
The host uses only the signed active release's fixed source path; no plugin,
user path, arbitrary import or duplicate implementation is permitted.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

_SOURCE = Path(__file__).resolve().parents[2] / "backend/app/services/admin/backup_drive_worker.py"
_NAME = "_efhc_backup_drive_contract"

if _SOURCE.is_symlink() or not _SOURCE.is_file():
    raise RuntimeError("DRIVE_CONTRACT_SOURCE_UNAVAILABLE")

if _NAME not in sys.modules:
    _spec = importlib.util.spec_from_file_location(_NAME, _SOURCE)
    if _spec is None or _spec.loader is None:
        raise RuntimeError("DRIVE_CONTRACT_SOURCE_UNAVAILABLE")
    _module = importlib.util.module_from_spec(_spec)
    sys.modules[_NAME] = _module
    _spec.loader.exec_module(_module)
else:
    _module = sys.modules[_NAME]
    if Path(str(getattr(_module, "__file__", ""))) != _SOURCE:
        raise RuntimeError("DRIVE_CONTRACT_SOURCE_UNAVAILABLE")

BackupDriveWorker = _module.BackupDriveWorker
DriveError = _module.DriveError
EncryptedStateStore = _module.EncryptedStateStore
OAuthClient = _module.OAuthClient
SealedArtifact = _module.SealedArtifact
