# Bridge control plane v1

This isolated standard-library HTTP control plane provides only install, update and read-only diagnose. It is not a release artifact, deployment authorization, provider adapter or production service. No network or credential operations occur in its tests.

Run locally only after configuring a trusted HTTPS ingress, distinct secret bearer token, dedicated SSH key, known-host pin obtained independently, fixed target ID/host/port and restricted remote identity. Configuration is supplied through `BRIDGE_TARGET_ID`, `BRIDGE_BEARER_TOKEN`, `BRIDGE_SSH_HOST`, `BRIDGE_SSH_USER`, optional `BRIDGE_SSH_PORT`, `BRIDGE_IDENTITY_FILE`, `BRIDGE_KNOWN_HOSTS`, and `PORT`. Secret values must not be committed or logged. The listener is plain HTTP for a trusted TLS-terminating ingress only; never expose it without the ingress. Limit inbound connection rate and size at ingress.

- `GET /health`: minimal local liveness, does not contact VPS or claim production readiness.
- `POST /v1/operations`: Bearer authorization, exact JSON request operation_id (32 lowercase hex), target_id (fixed target), action (install/update/diagnose), and release_sha (40 lowercase hex) + artifact_sha256 (64 lowercase hex) for install/update only. Operation ID belongs to one immutable request; no supplied host, path, command or secret.
- `GET /v1/operations/<operation_id>`: same authentication and fixed target; query same ID after an uncertain outcome. Request never retransmits automatically.

The SSH transport uses pinned known-host checking, no agent/config forwarding, bounded JSON and timeout. It invokes only fixed command `efhc-bridge-v1`, which must be independently installed as a restricted forced command on the target. The target worker owns durable operation identity, authorization, replay protection, artifact verification and execution state. The control plane cannot claim a successful update solely from SSH exit status. It requires safe response fields, matching identity/release SHA and positive health before claiming SUCCEEDED. An uncertain transport returns RECONCILE_REQUIRED and the original ID. Never treat this as permission to retry the mutation with a new ID.

On a real installation, the artifact and ENV must already be securely provisioned by the operator through an independent trusted channel; this component does not transfer any credentials or install packages itself. No standalone rollback, restore, shell, VPS lifecycle, or automatic release selection. Separate explicit authorization is required for those operations and for any production activation.

Tests: `python -m unittest bridge.test_control_plane` (fake transport and in-memory HTTP request streams). No public or private key, external service, container, or production resource is used.
