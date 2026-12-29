# EFHC Bridge: VPS-local worker (experimental)

Restricted execution boundary, not a replacement installer, updater,
runtime, release pipeline, hosting API or SSH shell. PUBLIC source-only
experiment. Real VPS, credentials, SSH, systemd, SFX signing, artifact
staging, Docker and production deployment are NOT exercised by tests.

## Protocol

Separately provisioned forced SSH command: efhc-bridge-gateway.
One UTF-8 JSON object (max 4096 bytes), through EOF, on stdin.
Gateway reading is bounded to 10 seconds. Duplicate keys, noncanonical IDs,
unknown fields/commands, wrong target and changed requests for an existing
operation ID are rejected. stdout is one safe JSON response; errors are
a generic nonzero exit and fixed stderr marker, never raw logs.

Submit example for update:

    {"command":"submit","request":{"operation_id":"11111111111111111111111111111111","target_id":"example-vps","action":"update","release_sha":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","artifact_sha256":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}}

Diagnosis omits both SHA fields. Status is only journal readback:

    {"command":"status","operation_id":"11111111111111111111111111111111","target_id":"example-vps"}

operation_id: 32 lowercase hex. target_id: 1–64 ASCII characters, first
alphanumeric, remainder alphanumeric, underscore, hyphen or dot. Target
must exactly match independently provisioned target. Allowed actions:
install, update, diagnose. No arbitrary path, shell, argv, URLs, host address,
rollback, backup, reboot, DNS, environment, token or credential fields.

Responses contain operation_id, target_id, action, status, requested release_sha
and artifact_sha256 for mutations, and only optional observed_release_sha,
observed_version, health_ok and error_code. NOT_FOUND contains operation_id,
target_id, status only. States:
- PENDING: durable claim saved, fixed detached job submitted.
- RUNNING: single local execution claim acquired.
- SUCCEEDED: exact qualified source/version and healthy service readback for a
  mutation; completed read-only diagnosis for diagnose (health_ok may be false).
- FAILED: mutation never started (precheck), or diagnosis failed.
- RECONCILE_REQUIRED: uncertain launch, interruption, post-start failure, or
  unproven readback. No automatic retry, rollback, new mutation or replay.
- NOT_FOUND: status for an operation absent from the local journal.

## Exact source identity

release_sha means the canonical inner ZIP RELEASE_METADATA.json source_commit
which the signed SFX binds; it is not an arbitrary PUBLIC branch, outer SFX
repository commit, or backend projection pin. The existing public sources are
the authority: release_package.py builds and verifies inner metadata;
sfx_manifest.py sets release_sha to that metadata while keeping public_sha and
backend_sha separate. sfx_entry.sh --inspect verifies the ZIP and prints its
exact VERSION and source. efhc-update status calls active_release, verifies the
retained package and prints the same SOURCE. Worker requires the requested
artifact outer SHA-256, authenticates detached signature, checks inner source
before mutation, and confirms exact observed source/version afterward.
Different identity fails closed; worker does not invent an installed SHA or
pretend to verify a PUBLIC/backend projection SHA from status output.

## Independent local provisioning (design, NOT performed)

One trusted service identity per VPS, initially root because the existing
canonical installer requires it. Local operator-owned paths, not request
parameters. The worker resides outside release directories so application
updates cannot overwrite it. Production setup requires separate review:

- /opt/efhc-bridge/vps_worker.py: separately provisioned trusted source,
  root-owned, not group/world writable. Python 3.11+.
- /etc/efhc-bridge/worker.json: strict local JSON, root-owned mode 0600.
  Fields: target_id, state_dir, inbox_dir, release_home, verifier, keyring,
  fingerprint, optional install_env_file. All paths absolute. State, inbox and
  release home disjoint; verifier/keyring/configuration pins outside all three.
  Fingerprint is independently confirmed uppercase full 40-hex GPG fingerprint.
  No token, key bytes or env contents in JSON.
- Root-controlled mode 0700 state and inbox directories, trusted ancestors.
  Persistent state belongs to VPS and must not be reset by release updates.
- Independently obtained public sfx_verify.py and binary trusted GPG keyring,
  outside every staged package; not group/world writable. Install ENV file
  separate root-controlled 0600; contents never returned/logged/accepted
  over gateway.
- Pre-stage artifact out of band, not via API: inbox_dir/outer-artifact-SHA256/
  contains exactly one safe basename ending .run, its basename.run.sha256
  (canonical SHA256, two spaces, basename, newline), and basename.run.sig.
  Owner-only regular files; digest directory owner-only, no symlink.
  Independently establish trust pin and expected canonical source from
  approved release evidence.

Dedicated SSH key must be restricted to independently provisioned
forced-command wrapper; no port, agent or X11 forwarding, PTY, user rc, or
interactive shell. Wrapper checks SSH_ORIGINAL_COMMAND equals exactly
efhc-bridge-gateway and execs only the fixed gateway
(/usr/bin/python3 -I /opt/efhc-bridge/vps_worker.py), no caller arguments.
If escalation is required, dedicated service identity's sudoers entry must
authorize only that exact no-argument worker invocation, not Python generally,
shells, scripts from inbox, environment preservation or wildcards. Local
worker jobs run in trusted systemd context; --run-local inaccessible via forced
command. Wrapper, key policy and sudoers require separate host qualification.
None were created/exercised here.

## Canonical command delegation

Per operation copy bounded regular artifact+checksum+signature into a private
temporary directory in state. Compute actual SHA-256 of exact snapshot,
require requested digest/exact sidecar, and use independently provisioned
verifier and keyring. Never execute unsigned .run and never download artifact
or key from a requested network location.

Fixed argv, no shell or caller environment:
1. /usr/bin/python3 -I TRUSTED_VERIFIER inspect SNAPSHOT.run --checksum
   SNAPSHOT.run.sha256 --signature SNAPSHOT.run.sig --keyring TRUSTED_KEYRING
   --fingerprint TRUSTED_FINGERPRINT
   verifies SFX and inner source/version before mutation.
2. First install: same independent verifier with apply instead of inspect
   plus --env-file LOCAL_OWNER_ENV. Existing active current rejected.
   Canonical authenticated SFX delegates to install_server.sh/install_release.sh;
   no separate setup logic here.
3. Update: RELEASE_HOME/bin/efhc-update update --from SNAPSHOT.run followed
   by same four trusted flags, never replacement ENV. Stable updater must
   point to canonical current scripts/release/efhc-update. Canonical engine
   owns migrations/topology, backup, transition and recovery constraints.
   No duplicate backup or rollback logic.
4. Readback RELEASE_HOME/bin/efhc-update status requires one version/source,
   exactly matching inspected signed inner candidate; all five runtime
   services (db, backend, scheduler, frontend, proxy) running healthy,
   migrate exited, no unresolved update state. Canonical install/update
   must also exit successfully; their own HTTPS/runtime checks remain
   intact. Exit zero alone or signed artifact alone is not deployed success.
5. Diagnosis uses only canonical efhc-update diagnose, captures bounded safe
   computed fields, makes no release operation. Raw output/paths/secrets
   not exposed.

Subprocess environment fixed PATH, C.UTF-8, HOME and configured
EFHC_RELEASE_HOME. Verifier and status output bounded to 64 KiB; mutation
stdout/stderr discarded. Commands have fixed timeouts. Timeout after mutation
could already have committed; treated as uncertain.

## Durable reservation and recovery

State lock serializes journal read/write; second execution flock covers
actual detached job. Private temp-file, fsync, atomic rename and directory
fsync save journal before fixed systemd-run. Initialization marker prevents
silent loss of journal from recreating empty replayable ledger. Operation ID
bound to canonical exact request hash: same request gets prior status;
changed payload rejected. New operations blocked while PENDING, RUNNING or
RECONCILE_REQUIRED. Journal bounded 4096 ops/8 MiB; capacity exhaustion
refuses new work, no deletion/unsafe reuse of old IDs.

Fixed local transient systemd unit starts one worker for durable ID.
PENDING to RUNNING claim once; already RUNNING/terminal never starts again.
Crash between journal and launch, launch failure, interrupted job cannot imply
no mutation occurred. PENDING older than 180s and RUNNING older than 9000s
become RECONCILE_REQUIRED on gateway inspection. State blocks target until
independently authorized operator recovery; do not edit/delete journal,
remove marker or start another send on ambiguity. Inspect actual local unit
and canonical release/update state, prove source/version/health independently.
Operator recovery, durable off-host state backup, retention and disaster
recovery are separately reviewed work; no automatic reset exists.

Actual host readiness (systemd launch, sudo/forced-command enforcement, signed
candidate, canonical installer, real health, reboot/SSH loss, and storage
durability) remains unproven until separately authorized isolated host
qualification. Unit tests use synthetic local fakes only:
python3 -m unittest bridge.test_vps_worker -v.
