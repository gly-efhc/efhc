// One user-initiated external task verification per actual foreground return.
type Pending = { owner: string; taskId: string; departed: boolean; ticket?: string };

export function createMembershipReturn() {
  let pending: Pending | null = null;
  return {
    arm(owner: string, taskId: string, ticket?: string) { pending = { owner, taskId, departed: false, ticket }; },
    clear() { pending = null; },
    depart() { if (pending) pending.departed = true; },
    matches(owner: string, taskId: string) { return pending?.owner === owner && pending.taskId === taskId; },
    takeExplicit(owner: string, taskId: string): Pending | null {
      if (!pending || pending.owner !== owner || pending.taskId !== taskId) return null;
      const result = pending;
      pending = null;
      return result;
    },
    take(owner: string | null, foreground: boolean): Pending | null {
      if (pending && pending.owner !== owner) pending = null;
      if (!pending || !foreground || !pending.departed) return null;
      const result = pending;
      pending = null;
      return result;
    },
  };
}

export function membershipTargetUrl(target: string): string | null {
  const raw = target.trim();
  if (/^@[A-Za-z0-9_]{4,}$/.test(raw)) return `https://t.me/${raw.slice(1)}`;
  try {
    const url = new URL(raw);
    if (!["https:", "http:"].includes(url.protocol) ||
      !["t.me", "www.t.me"].includes(url.hostname) || url.username || url.password || url.port ||
      !/^\/[A-Za-z0-9_]{4,}(?:\/.*)?$/.test(url.pathname)) return null;
    url.protocol = "https:";
    return url.toString();
  } catch { return null; }
}

export function readWebsiteVisitAttempt(progress: Record<string, unknown> | null | undefined, now = Date.now()): string | null {
  const attempt = progress?.website_visit;
  if (!attempt || typeof attempt !== "object" || Array.isArray(attempt)) return null;
  const { ticket, expires_at } = attempt as Record<string, unknown>;
  if (typeof ticket !== "string" || !/^[A-Za-z0-9_.-]{1,2048}$/.test(ticket) ||
    typeof expires_at !== "string" || !(Date.parse(expires_at) > now)) return null;
  return ticket;
}

export function websiteVisitOpenUrl(origin: string, ticket: string): string {
  const parsed = new URL(origin);
  if (!["https:", "http:"].includes(parsed.protocol) || parsed.username || parsed.password ||
    !/^[A-Za-z0-9_.-]{1,2048}$/.test(ticket)) throw new Error("INVALID_WEBSITE_ATTEMPT");
  const url = new URL("/api/tasks/visit/open", parsed.origin);
  url.hash = ticket;
  return url.toString();
}


export function createOwnerTaskRun() {
  type Run = { owner: string; code: string };
  let active: Run | null = null;
  return {
    start(owner: string, code: string): Run | null {
      if (active?.owner === owner) return null;
      active = {owner, code};
      return active;
    },
    isCurrent(run: Run, owner: string | null): boolean { return active === run && run.owner === owner; },
    finish(run: Run): void { if (active === run) active = null; },
  };
}

export function partnerLaunchTarget(target: string, launch: string, kind: string): URL {
  const configured = new URL(target), url = new URL(launch);
  if (configured.protocol !== "https:" || url.protocol !== "https:" ||
      configured.username || configured.password || url.username || url.password ||
      configured.origin !== url.origin || configured.pathname !== url.pathname || configured.hash !== url.hash) {
    throw new Error("INVALID_PARTNER_TARGET");
  }
  const telegram = ["t.me", "www.t.me"].includes(url.hostname);
  const key = kind === "partner_bot" ? "start" : telegram ? "startapp" : "efhc_attempt";
  if (kind === "partner_bot" && !telegram) throw new Error("INVALID_PARTNER_TARGET");
  const values = url.searchParams.getAll(key);
  if (configured.searchParams.has(key) || values.length !== 1 ||
      !/^a[1-9][0-9]{0,18}_[A-Za-z0-9_-]{43}$/.test(values[0])) throw new Error("INVALID_PARTNER_TARGET");
  const remaining = new URLSearchParams(url.search);
  remaining.delete(key);
  if (remaining.toString() !== configured.searchParams.toString()) throw new Error("INVALID_PARTNER_TARGET");
  return url;
}
