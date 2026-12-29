// One user-initiated membership verification per actual foreground return.
type Pending = { owner: string; taskId: string; departed: boolean };

export function createMembershipReturn() {
  let pending: Pending | null = null;
  return {
    arm(owner: string, taskId: string) { pending = { owner, taskId, departed: false }; },
    clear() { pending = null; },
    depart() { if (pending) pending.departed = true; },
    matches(owner: string, taskId: string) { return pending?.owner === owner && pending.taskId === taskId; },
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
