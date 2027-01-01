# Managed encrypted backup broker

This optional host service is enabled only after the OWNER accepts the
PUBLIC verification and authorizes installation of a signed SFX. The
existing Compose contract and its read-only backend storage bind are unchanged.
The current VPS and existing daily backup schedule are not modified by
this source change. Provision/restart the service from the active verified
managed release. An already provisioned broker denies the new backend until its
old init PID/cgroup identity is stale and any active backup completes; it then
exits and systemd restarts the wrapper, deriving the new exact identity again.
If any identity cannot be verified, it stays unavailable. To rebind manually,
run sudo systemctl restart efhc-backup-broker.service after verified runtime
activation. For the first verified SFX install and 1.0.1 upgrades that had no
broker, invoke sudo /opt/efhc/current/scripts/release/install_backup_broker.sh
--enable after activation and the storage mount are ready; this requires OWNER
approval. Rollback to code without the broker must disable the obsolete unit
only as part of an approved rollback plan. The explicit installer is install_backup_broker.sh --enable.

The service is root-only, opens one Unix socket in the root-controlled
storage directory (0660, mapped backend GID), and accepts only the exact
non-root backend host UID/GID and Docker cgroup. It exposes no shell, Docker
socket, filesystem path arguments, raw database content or restore command.
There is no network listener. The backend receives ciphertext only.
The existing host backup key stays root-private and is not downloaded.

Full backup generations use the existing authenticated GPG recovery bundle
and existing daily 03:10 UTC timer. The existing retention of 10 remains.
Manual creation uses the existing managed lock. Database-only jobs derive
from a verified full backup and produce an encrypted gzip tar with exactly
postgres.dump, metadata.json and MANIFEST.sha256. Metadata contains
format EFHC_DB_BACKUP, source version, PostgreSQL major, source backup
ID and ISO UTC creation time. The database major comes from pg_restore,
not an unverified image tag. The manifest lists the dump then metadata.
The unique derivative expires after one hour; persistent job metadata
expires after 48 hours, with bounded count. Incomplete jobs fail on
restart, are not automatically retried, and private export work is removed.
Manual full creation checks available disk headroom before invoking the
existing backup routine; no retained backups are removed to free space.

HTTP over Unix socket:
- GET /backup/status: available and active_job (job metadata or null)
- GET /backup/backups: items of id, created_at, size_bytes, sha256
- POST /backup/jobs: canonical UUID request_id, kind full/database,
  backup_id null (create full) or an existing full backup basename
- GET /backup/jobs/{id}: durable job metadata
- HEAD or GET /backup/backups/{id}/full
- HEAD or GET /backup/jobs/{id}/download

POST returns the same job for identical requests, rejects conflicting
reuse, and does not restart an interrupted job. Ready files expose exact
filename, checksum and length; HEAD/GET verify the encrypted artifact.
Full backup downloads retain the recovery basename. Database jobs return
efhc-database-{request_id}.tar.gz.enc. Imports are a separate new-server
setup operation, not a backup broker operation.

Portable runtime verifies the actual unprivileged backend's read-only
mount, no Docker socket, successful credential/cgroup-bound request and
rejection of a wrong-UID request. Unit fixtures separately exercise job
idempotency, paths, restart cleanup, and encrypted derivation.
