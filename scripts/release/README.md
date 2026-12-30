# Portable release operations

**PostgreSQL minimum supported major: 19.** The qualified baseline is the exact stable image pinned in Compose. Higher stable major versions require compatibility, migration and lifecycle qualification; do not use a floating latest tag or prerelease. A pre-19 database or archived recovery image is a migration source only, not a supported new target.

Use the checked-out sources of an approved release to build the complete ZIP and its SHA-256 sidecar.

```sh
python3 scripts/release/release_package.py build /path/to/output
```

Obtain the ZIP and checksum through a trusted distribution channel. Use Docker Engine with Compose plugin, Python 3.11 or later, curl, GnuPG and flock. Set `EFHC_RELEASE_HOME` to a protected directory outside any source checkout. The default is `/opt/efhc`.

- Prepare an Ubuntu 24.04 host with `sudo scripts/release/install_server.sh`. The installer checks an existing Docker Engine and uses the signed Docker apt repository for a fresh installation. Add `--initialize-backup-key` only for a first installation where you intend to create a new key. Supply the original key when preparing a recovery host.
- Install with `scripts/release/install_release.sh RELEASE.zip RELEASE.zip.sha256 OWNER_ENV_FILE`. Keep the configuration file at mode `0600` and fill the values in `.env.example`.
- Supply a separately provisioned backup key through `EFHC_BACKUP_KEY_FILE` or `shared/backup.key` under the release home. Keep a copy separate from the encrypted backups. The scripts leave key provisioning to the operator.
- Create an encrypted recovery backup with `scripts/release/backup_postgres.sh`. Store the artifact and its SHA-256 sidecar together. The script retains the latest ten completed local backup generations.
- On a new standard VPS installation and standard recovery at `/opt/efhc`, storage-enabled releases prepare a separate root-owned metric directory for the exact Compose project and automatically enable the two-minute `efhc-storage-metric.timer`. The backend receives only a read-only bind of that directory at `/run/efhc-storage`; PostgreSQL volume data and Docker socket are never mounted into the backend. A missing or unproven volume leaves the metric unavailable. Custom release homes do not start the default home's timer.
- On the default Ubuntu release home, install the daily backup and monthly restore-drill timers with `sudo /opt/efhc/current/scripts/release/install_backup_timer.sh --confirm-schedule`. The timers use the protected `/opt/efhc/shared/backup.key` and catch up after downtime. Obtain off-host copies of the encrypted artifact and its checksum through SSH or SFTP.
- Run the database drill on demand with `scripts/release/restore_drill.sh`. It authenticates the latest completed generation, restores the dump into a temporary internal PostgreSQL instance and validates the schema from the exact archived release. It removes the temporary database, network and volume after the verdict.
- Update with `scripts/release/update.sh --commit RELEASE.zip RELEASE.zip.sha256`. This path accepts the next version in the same release line with identical migration files and Compose topology. It verifies a pre-update encrypted backup before starting the candidate, preserves the PostgreSQL volume and records the outcome in `update.state`.
- Roll back the application with `scripts/release/rollback_release.sh --confirm-app-only`. The script checks the previous release against the existing schema and retains current database data.
- Recover with `scripts/release/restore_postgres.sh --confirm-empty-target BACKUP.tar.gz.enc BACKUP.tar.gz.enc.sha256` on the replacement host. The supplied key decrypts the original configuration, exact release package and PostgreSQL dump. Recovery requires a new Compose PostgreSQL volume and activates the verified release after database, application and HTTPS checks succeed.

PostgreSQL 19 fresh installations and isolated restore drills mount the persistent volume at `/var/lib/postgresql` (image PGDATA is `/var/lib/postgresql/19/docker`). Do not attach an existing pre-18 volume to this layout or replace the database image in an installed stack. Major upgrades require a separately qualified logical dump/restore or pg_upgrade, a verified independent backup, and an isolated target with reconciliation before cutover. The existing unchanged-Compose update and rollback guards intentionally reject this topology change. An old archived release backup is restored using its matching original release; it is not an automatic cross-major upgrade.

Keep the active Compose project name stable during updates. For a full replacement-stack recovery on a shared isolated test host, choose a separate project and release ports 80 and 443 first. The recovery procedure uses the hostnames in the recovered configuration.

To move the application and API to different project hostnames, arrange DNS and HTTPS prerequisites first. Run `scripts/release/change_domain.sh --apply APP_DOMAIN API_DOMAIN` from the active release. The command updates the protected release environment, restarts the application services and verifies both HTTPS hosts and the TON Connect manifest. If a health check fails, it restores the previous configuration. For an interrupted operation, `shared/domain-change.pending` points to the protected staging directory for operator recovery. A host migration that retains the same hostnames uses the DNS cutover.

After checking the new public API route, run `scripts/release/set_telegram_webhook.sh --apply` separately. It verifies the secret against the real API route with an invalid update that exits before database writes, registers the canonical webhook and reads it back from Telegram. Existing queued updates are kept. Manage BotFather settings and DNS records separately.

## SFX entry point (infrastructure)

The future authenticated SFX wrapper delegates to `scripts/release/sfx_entry.sh` rather than maintaining a second installer or updater. The inner canonical ZIP and checksum are checked before dispatch. The default `--inspect` is read-only; `--apply --env-file OWNER_ENV_FILE` selects a first install, and `--apply` on an existing managed installation uses its current update engine. An exact already-installed package is a no-op; different bytes for the same VERSION, pending state, and non-sequential versions are rejected. Host preparation and external signature verification are separate prerequisites; this entry point alone does not establish publisher authenticity. Do not execute an unverified SFX. No official SFX artifact is produced by this script.

Check the distributed configuration template against the current Settings and Compose names with `python3 scripts/release/check_env_template.py`. Deployment-specific domains and bot bindings remain unset in the template; actual first-install configuration and credentials are supplied on the target host.

SFX deployment preflight runs before first managed installation and before a version-changing update. Mandatory operator bindings must be literal, single-line ENV assignments (single-quoted values can contain literal dollar signs; do not interpolate required bindings). The remaining configuration and derived URLs/DSNs are resolved by the existing Compose engine. Production requires real distinct hostnames, certificate contact, protected secrets, bot identity and HTTPS Mini App return target, TON mainnet and required provider bindings. The local/stage fixture exception requires both local hostnames and real funds disabled. Preflight prints invalid field names only, not their values; no automatic ENV modification. DNS/ACME/Telegram verification remains a separate deployment-time action.

## SFX — подготовка сервера и проверка подлинности

Первый запуск с production ENV вызывает существующий `install_server.sh --initialize-backup-key`, затем `install_release.sh` и штатный deploy. Требуются Ubuntu 24.04 и root, а также отдельно сохранённая копия backup key. Уже подготовленный изолированный .localhost stage/CI runner использует существующий Docker и fixture key; это не доказательство холодной установки Ubuntu. Повторная установка поверх обнаруженных данных запрещена. `sfx_entry.sh --help` и `--inspect` не изменяют сервер.

До исполнения .run используйте независимо полученный доверенный `sfx_verify.py`, бинарный публичный GPG keyring и подтверждённый полный fingerprint. Не получайте доверенный ключ только из самого пакета. Пример (имена кандидатов условные):

```sh
python3 sfx_verify.py verify candidate.run --checksum candidate.run.sha256 --signature candidate.run.sig --keyring trusted.gpg --fingerprint FULL_FINGERPRINT
sudo python3 sfx_verify.py apply candidate.run --checksum candidate.run.sha256 --signature candidate.run.sig --keyring trusted.gpg --fingerprint FULL_FINGERPRINT --env-file /root/efhc.env
```

Верификатор создаёт приватную копию, проверяет SHA-256 и detached signature через GnuPG, затем только при явном inspect/apply запускает Makeself --check и передаёт аргументы после разделителя --. `sfx_manifest.py` связывает внутренний ZIP, VERSION, source SHA, public/backend pins и UPDATE_POLICY. Фактический Makeself stage и проверка этого контракта на собранной поставке — следующий этап упаковки; пока .run не выпускается.

После чистой установки `/opt/efhc/bin/efhc-update` ссылается на текущий канонический релиз. `status` и `diagnose` выводят безопасные метаданные и состояние сервисов; `check --from` проверяет локальный подписанный кандидат без установки, `update --from` явно применяет, `rollback --confirm-app-only` вызывает штатный откат приложения. Удалённый approved channel, production signing key и автоматическое применение не активированы. Ключ и fingerprint поставляются отдельно. Восстановление CLI на replacement host квалифицируется в recovery iteration.

## Неномерная сборка для Codex (05 → 06)

Только чистый pinned checkout EFHC-Project/EFHC, доверенный Makeself 2.5.0 (из проверенного дистрибутива или upstream release), Python 3.11+, Git, GnuPG. Установите инструмент отдельно; сборщик не скачивает исполняемые файлы и не использует Docker. Из корня checkout:

```sh
python3 scripts/release/build_sfx.py --expected-sha "$(git rev-parse HEAD)" --output /absolute/new/output --makeself makeself
```

Используйте SHA из Архива, а не случайный текущий HEAD. Каталог output должен быть новым, вне checkout. Выход: неномерной .run, detached .sha256/.sig, TEST-trusted.gpg, TEST-fingerprint.txt, SFX_MANIFEST.json, canonical ZIP и его SHA, отдельно sfx_verify.py, PACKAGING_EVIDENCE.json. Закрытый одноразовый ключ генерируется только во временной папке; не поставляется. Fingerprint тестовой подписи сверять с независимо полученным evidence. Не использовать тестовый keyring как production trust. Поставка проверяется до исполнения, пробно распаковывается, сравнивается inventory и запускается только --inspect. Реальная установка/обновление и recovery остаются Codex 06–07. Для A/B создать два disposable checkout/worktree с последовательными VERSION, не менять main; каждый кандидат подписан собственным временным ключом. При отсутствии среды фиксировать NOT_BUILT, не выдумывать размер или хеш.

Read-only updater check теперь проверяет совместимость версии, миграций и Compose через тот же canonical validator. --inspect не требует установленного EFHC. --check требует активный managed EFHC. Внешний .run передаёт команды после --, только после независимой проверки подписи. Реальное применение остаётся явным --apply.

Read-only host preflight `host_preflight.py` runs before first managed installation and version-changing update. It checks known source staging/retention disk and inode requirements, CPU/RAM inventory, production Ubuntu/architecture/root/systemd/time, local Docker/Compose (when installed), first-install ports and HTTPS dependency endpoints. Existing production updates include an estimate derived from active application image sizes, database size and retained package. It does not claim guaranteed cold image/build capacity or real DNS/ACME/public TLS/Telegram readiness; these require actual sizing and deployment evidence. The isolated local fixture avoids production network/clock/port checks. No arbitrary VPS hardware minimum or new ENV setting is introduced. The existing disposable CI verifies the inner setup/manifest (without Makeself) and changed Compose/migration rejection without touching installed state. Full signed outer .run execution remains Codex 06.

The storage-enabled Compose baseline is intended for a new installation. The existing app-only update and rollback guards still reject any changed Compose bytes under `NO_DATABASE_CHANGE`; installing this baseline over an older running package requires a separately approved topology migration. Disposable local Compose qualification prepares the root-owned per-project metric bind source before startup and does not enable production systemd units.
