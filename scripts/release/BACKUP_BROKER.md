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


## Optional Google Drive off-site encrypted copies

This is a separate OWNER-authorized capability, not part of automatic SFX
installation. The local daily timer, verified full backup, database-only
downloads and last-10 retention remain unchanged. The Drive worker has its
own unprivileged host UID and local root-only Unix socket. The existing
backup broker remains AF_UNIX-only and relays only the fixed Drive owner
commands from the exact authenticated backend peer. No Docker/DB/recovery key
or release.env is available to the Drive worker.

Google setup requires the OWNER's own Google Cloud project, enabled Drive
API, External OAuth consent in production (Testing refresh tokens expire
after seven days), and a Web application OAuth client with the exact
registered HTTPS API callback `/api/backup-drive/oauth-callback` on the
verified project domain. The only requested scope is
`https://www.googleapis.com/auth/drive.file`. Configure the homepage,
privacy and verified domain as Google requires. Never paste a client secret,
refresh token, OAuth code or recovery key into ChatGPT, GitHub, release.env,
database, or a recovery archive.

Only after signed SFX and separate OWNER approval, from the active release:

1. `sudo /opt/efhc/current/scripts/release/install_backup_drive.sh --prepare`
2. In a private interactive SSH terminal, run
   `sudo -u efhc-drive /usr/bin/python3 /opt/efhc/current/scripts/release/backup_drive_daemon.py --configure`.
   Enter the confirmed OWNER Global ID, Google OAuth web client ID, hidden
   client secret and exact registered HTTPS callback. Configuration and
   refresh state are encrypted with the worker's independent GPG key.
3. `sudo /opt/efhc/current/scripts/release/install_backup_drive.sh --enable`
   This verifies the exact active signed base backup/broker units and installs
   only the signed optional Drive spool drop-ins; it does not replace the
   canonical units or change the backup timer. The broker drains an active
   backup then restarts through its existing systemd policy using a root-only
   PID/start-time marker. If it cannot become idle, setup fails closed and
   removes only its own newly installed drop-ins. The enable marker appears
   only after the exact effective unit access and active worker are verified.
4. Open Admin Backup, authorize Google Drive in the external browser,
   personally consent with the intended Google account, return to EFHC
   and confirm the exact displayed account. The callback does not grant
   EFHC authentication or an Admin session.

The worker stores its config/state, independent key and disposable encrypted
spool in `/var/lib/efhc-drive`, outside the recovery archive and database.
Only complete canonical generated ciphertext and matching sidecar are
queued. The local routine performs its existing GPG verification first.
A root-only spool copy checks source ownership/mode, exact SHA-256 and
size, and keeps a 1 GiB free-disk reserve. Network failures, quota or
missing credentials never fail local backup creation. A failed spool handoff
leaves a visible persistent root-owned status marker rather than
silently reporting success. No independent polling or backup schedule is
added; the worker attempts pending copies on startup or verified generation
handoff, and immediately after confirmed connection. Confirmation also seeds exactly
the newest already verified local generation, if one exists; never exports
the entire retained history. Older generations require separate explicit
verified export approval.

The owner folder is app-created, pinned to the verified Google permission
identity and owner-only ACL. The encrypted artifact and canonical checksum
sidecar use pre-generated persisted Drive IDs; retries verify existing
remote object identity, size, parent, SHA-256 and ACL rather than create
duplicates. A confirmed receipt is durable before the disposable spool
copy is removed. The UI's total saved is historical, not a live folder
count. No Drive deletion, trash, automatic expiry, public sharing or
remote overwrite is available. Manually deleted files with a historical
receipt are not recreated. The worker's local encrypted state has an
explicit bounded capacity; if exhausted, further remote work fails
actionably without deleting old receipts or affecting local backup.
Disconnect revokes the grant, retains all copies and historical receipts;
changing Google storage account requires separate OWNER approval.

TEST uses the same coordinator with a deliberately synthetic in-memory
provider and the existing synthetic encrypted backup adapter; real Google
authorization and storage are not enabled in TEST. This does not qualify
physical OAuth consent, server installation, actual off-site delivery or
restoration. Those are separate verified steps after real owner consent
and credential setup.


The host loads the exact shared stdlib coordinator directly from the active signed
release, without importing FastAPI or installing another host dependency.
The signed optional drop-in grants the existing root backup service and
root broker write access only to `/var/lib/efhc-drive/inbox` and
`/var/lib/efhc-drive/status`. Config/state/key remain explicitly inaccessible
in these service sandboxes, and the broker retains AF_UNIX only. The exact
base unit SHA256 values are pinned in `backup_drive_migrate_units.sh`;
any existing unexpected drop-in, unit digest or FragmentPath is a setup
blocker. No existing base unit is replaced and the timer is not restarted.
The same exact signed drop-in SHA is verified before installation into both
unit directories; a failed setup does not create the host enable marker.
