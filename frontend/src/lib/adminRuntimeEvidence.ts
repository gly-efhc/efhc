type RuntimeObject = Record<string, unknown>;

export type AdminRuntimeAlert = {
  id: string | null;
  severity: string | null;
  value: number | null;
};

export type AdminRuntimeEvidence = {
  reportedOk: boolean | null;
  generatedAt: string | null;
  uptimeSec: number | null;
  totalRequests: number | null;
  sampleCount: number | null;
  recent4xx: number | null;
  recent5xx: number | null;
  latencyP50: number | null;
  latencyP95: number | null;
  latencyP99: number | null;
  latencyMax: number | null;
  environment: string | null;
  buildSha: string | null;
  imageDigest: string | null;
  alerts: AdminRuntimeAlert[] | null;
};

function record(value: unknown): RuntimeObject {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as RuntimeObject : {};
}

function count(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
    ? value : null;
}

function measure(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value : null;
}

function text(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== ""
    && value !== "unavailable" ? value : null;
}

export function normalizeAdminRuntimeEvidence(value: unknown): AdminRuntimeEvidence {
  const raw = record(value);
  const metrics = record(raw.request_metrics);
  const deployment = record(raw.deployment);
  const latency = record(metrics.latency_ms);
  const sampleCount = count(metrics.sample_count);
  const hasSamples = sampleCount !== null && sampleCount > 0;
  const generatedAt = text(raw.generated_at);
  return {
    reportedOk: typeof raw.ok === "boolean" ? raw.ok : null,
    generatedAt: generatedAt && Number.isFinite(Date.parse(generatedAt))
      ? generatedAt : null,
    uptimeSec: measure(metrics.uptime_sec),
    totalRequests: count(metrics.total_requests),
    sampleCount,
    recent4xx: hasSamples ? count(metrics.recent_4xx) : null,
    recent5xx: hasSamples ? count(metrics.recent_5xx) : null,
    latencyP50: hasSamples ? measure(latency.p50) : null,
    latencyP95: hasSamples ? measure(latency.p95) : null,
    latencyP99: hasSamples ? measure(latency.p99) : null,
    latencyMax: hasSamples ? measure(latency.max) : null,
    environment: text(deployment.environment),
    buildSha: text(deployment.build_sha),
    imageDigest: text(deployment.image_digest),
    alerts: Array.isArray(raw.alerts) ? raw.alerts.map(item => {
      const alert = record(item);
      return {
        id: text(alert.id),
        severity: text(alert.severity),
        value: measure(alert.value),
      };
    }) : null,
  };
}

export function formatRuntimeCount(value: number | null): string {
  return value === null ? "—" : value.toLocaleString("ru-RU");
}

export function formatRuntimeLatency(value: number | null): string {
  return value === null ? "—"
    : `${value.toLocaleString("ru-RU", {maximumFractionDigits: 2})} мс`;
}

export function formatRuntimeUptime(value: number | null): string {
  if (value === null) return "—";
  const seconds = Math.floor(value);
  if (seconds < 60) return `${seconds} с`;
  const minutes = Math.floor(seconds / 60);
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor(minutes / 60) % 24;
  return [days ? `${days} дн.` : "", hours ? `${hours} ч` : "",
    `${minutes % 60} мин.`].filter(Boolean).join(" ");
}

type InstalledBuild = { mode?: string; version?: string | null; series?: string | null };

function validSfxSeries(value: unknown): value is string {
  return typeof value === "string" && /^0[0-9]{3}$/.test(value) && value !== "0000";
}

function sfxSemVer(value: unknown): value is string {
  return typeof value === "string" && value !== "0.0.0"
    && /^(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})$/.test(value);
}

export function formatAdminInstalledVersion(
  build: InstalledBuild | null | undefined, target: unknown, loading: boolean, targetSeries: unknown,
): string {
  if (loading) return "…";
  // The beta target is never an installed RELEASE version.
  if (build?.mode === "test") {
    // The signed package series remains separate from semantic versioning.
    const validSeries = validSfxSeries(targetSeries);
    return sfxSemVer(target) && validSeries ? `${target}.${targetSeries.slice(1)} β` : "—";
  }
  if (build?.mode !== "sfx" || !sfxSemVer(build.version)) return "—";
  return validSfxSeries(build.series) ? `${build.version}.${build.series.slice(1)}` : build.version;
}
