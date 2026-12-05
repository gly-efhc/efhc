# Portable release operations

Use the checked-out sources of an approved release to build the complete ZIP and its SHA-256 sidecar.

```sh
python3 scripts/release/release_package.py build /path/to/output
```

Obtain the ZIP and checksum through a trusted distribution channel. Use Docker Engine with Compose plugin, Python 3.11 or later, curl, GnuPG and flock. Set `EFHC_RELEASE_HOME` to a protected directory outside any source checkout. The default is `/opt/efhc`.

- Install with `scripts/release/install_release.sh RELEASE.zip RELEASE.zip.sha256 OWNER_ENV_FILE`. Keep the configuration file at mode `0600` and fill the values in `.env.example`.
- Supply a separately provisioned backup key through `EFHC_BACKUP_KEY_FILE` or `shared/backup.key` under the release home. Keep a copy separate from the encrypted backups. The scripts leave key provisioning to the operator.
- Create an encrypted recovery backup with `scripts/release/backup_postgres.sh`. Store the artifact and its SHA-256 sidecar together. The script retains the latest ten completed local backup generations.
- Update with `scripts/release/update.sh --commit RELEASE.zip RELEASE.zip.sha256`. This path accepts the next version in the same release line with identical migration files and Compose topology. It verifies a pre-update encrypted backup before starting the candidate, preserves the PostgreSQL volume and records the outcome in `update.state`.
- Roll back the application with `scripts/release/rollback_release.sh --confirm-app-only`. The script checks the previous release against the existing schema and retains current database data.
- Recover with `scripts/release/restore_postgres.sh --confirm-empty-target BACKUP.tar.gz.enc BACKUP.tar.gz.enc.sha256` on the replacement host. The supplied key decrypts the original configuration, exact release package and PostgreSQL dump. Recovery requires a new Compose PostgreSQL volume and activates the verified release after database, application and HTTPS checks succeed.

Keep the active Compose project name stable during updates. On a shared isolated test host, choose a separate project for a recovery drill and release ports 80 and 443 before starting the recovery stack. The recovery procedure uses the hostnames in the recovered configuration.
