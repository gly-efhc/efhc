/* EFHC GitHub Pages: single Serwist Service Worker.
 * Serwist alone owns install, precache revision cleanup, runtime cache writes,
 * expiration, CACHE_URLS prefetch and waiting/activation lifecycle.
 * Explicit OWNER-requested public runtime purge is one-shot and scoped.
 * No EFHC periodic GC, LRU, cache index, or second engine.
 */
import {
  Serwist, CacheFirst, NetworkFirst, NetworkOnly,
  StaleWhileRevalidate, ExpirationPlugin, CacheExpiration,
} from "serwist";

const CONFIG = __EFHC_BUILD_CONFIG__;
const BASE = __EFHC_BASE_PATH__;
const expected = new Set(CONFIG.precache || []);
const inScope = url => url.origin === self.location.origin &&
  (url.pathname === BASE || url.pathname.startsWith(BASE + "/"));
const scoped = path => BASE + "/" + path.replace(/^\/+/, "");
const isHtml = path => path.endsWith(".html");
const isLocale = path => /\/(?:locale|faq)\/[^/]+\.json$/i.test(path);
const isMedia = path => /\.(?:png|jpe?g|svg|ico|webp|avif|mp3)$/i.test(path);
const isSensitive = path => /\/(?:api|auth|wallet|connect|tonconnect)(?:\/|$)/i.test(path);

// NO_SERWIST_NATIVE_EQUIVALENT: a success HTTP status alone cannot establish
// that a static Next.js document belongs to this compiled JavaScript build.
// Keep this tiny Serwist strategy plugin; it is NOT a cache manager.
const correctHtml = async response => Boolean(response?.ok) &&
  (await response.clone().text()).includes(
    'name="efhc-build-id" content="' + CONFIG.build_id + '"'
  );
// Explicit purge must not race writes scheduled by these native public
// strategies. This state is per active worker and exists only in memory.
let runtimeWriteEpoch = 0;
let runtimePurgeActive = false;
let runtimePurgeQueue = Promise.resolve();
const admittedRuntimeWrites = new Set();

function runtimeWriteGate(allowOpaque = false) {
  return {
    handlerWillStart({state}) {
      state.epoch = runtimeWriteEpoch;
      state.startedDuringPurge = runtimePurgeActive;
    },
    cacheWillUpdate({response,state}) {
      if (runtimePurgeActive || state.startedDuringPurge ||
          state.epoch !== runtimeWriteEpoch) return null;
      // Retain each strategy's Serwist default cacheability criteria.
      if (response.status !== 200 && !(allowOpaque && response.status === 0)) return null;
      if (!state.write) {
        let complete;
        const done = new Promise(resolve => { complete = resolve; });
        state.write = {done,complete};
        admittedRuntimeWrites.add(done);
      }
      return response;
    },
    handlerDidComplete({state}) {
      if (!state.write) return;
      admittedRuntimeWrites.delete(state.write.done);
      state.write.complete();
    },
  };
}

async function drainAdmittedRuntimeWrites() {
  if (admittedRuntimeWrites.size === 0) return;
  let timer;
  try {
    await Promise.race([
      Promise.all(admittedRuntimeWrites),
      new Promise((_,reject) => {
        timer = setTimeout(() => reject(Error("EFHC_RUNTIME_PURGE_WRITE_DRAIN")),1500);
      }),
    ]);
  } finally { clearTimeout(timer); }
}

function withPublicRuntimePurge(action) {
  const operation = runtimePurgeQueue.then(async () => {
    runtimePurgeActive = true;
    runtimeWriteEpoch += 1;
    try {
      await drainAdmittedRuntimeWrites();
      return await action();
    } finally { runtimePurgeActive = false; }
  });
  runtimePurgeQueue = operation.catch(() => {});
  return operation;
}

const htmlGuard = {
  async fetchDidSucceed({response}) {
    if (!(await correctHtml(response))) throw Error("EFHC_HTML_GENERATION_MISMATCH");
    return response;
  },
  async cachedResponseWillBeUsed({cachedResponse}) {
    return await correctHtml(cachedResponse) ? cachedResponse : null;
  },
};

const publicPages = new NetworkFirst({
  cacheName:"efhc-serwist-pages",
  networkTimeoutSeconds:2,
  plugins:[htmlGuard,runtimeWriteGate(true)],
});
const publicAssets = new CacheFirst({
  cacheName:"efhc-serwist-assets",
  plugins:[new ExpirationPlugin({maxEntries:900,purgeOnQuotaError:true}),runtimeWriteGate()],
});
const publicLocale = new StaleWhileRevalidate({
  cacheName:"efhc-serwist-locale",
  plugins:[new ExpirationPlugin({maxEntries:48,maxAgeSeconds:180*24*3600,purgeOnQuotaError:true}),runtimeWriteGate(true)],
});
const publicMedia = new CacheFirst({
  cacheName:"efhc-serwist-media",
  plugins:[new ExpirationPlugin({maxEntries:120,maxAgeSeconds:30*24*3600,purgeOnQuotaError:true}),runtimeWriteGate()],
});
const networkOnly = new NetworkOnly();
let resetNavigationNonce = null;

const sw = new Serwist({
  precacheEntries:self.__SW_MANIFEST,
  skipWaiting:false,
  clientsClaim:true,
  navigationPreload:false,
  disableDevLogs:true,
  precacheOptions:{
    directoryIndex:"index.html",
    ignoreURLParametersMatching:[/^utm_/,/^fbclid$/],
    cleanupOutdatedCaches:true,
    concurrency:4,
  },
  runtimeCaching:[
    // Explicit reset handoff: if an unregistered predecessor still handles
    // this navigation, serve only the online document, never its old HTML.
    {matcher:({request,url}) => request.mode==="navigate" && inScope(url) &&
      url.pathname===scoped("") && resetNavigationNonce!==null &&
      url.searchParams.get("efhc-reset")===resetNavigationNonce,
      handler:async ({url}) => {
        resetNavigationNonce=null;
        const response=await fetch(url.href,{cache:"no-store",credentials:"same-origin"});
        if (!response.ok || !inScope(new URL(response.url))) return Response.error();
        const headers=new Headers(response.headers);
        headers.delete("content-length"); headers.delete("content-encoding");
        return new Response(response.body,{status:response.status,statusText:response.statusText,headers});
      }},
    // Private authentication and financial requests are always network-only.
    {matcher:({request,url,sameOrigin}) => sameOrigin &&
      request.method==="GET" && isSensitive(url.pathname),handler:networkOnly},
    {matcher:({request,url,sameOrigin}) => sameOrigin &&
      request.method==="GET" && url.pathname===scoped("pwa-build.json"),handler:networkOnly},
    {matcher:({request,url,sameOrigin}) => sameOrigin &&
      request.mode==="navigate" && inScope(url) && !isSensitive(url.pathname),
      handler:async ({event,url}) => {
        // Pages Router exports /route/index.html; Serwist still owns caching.
        const pathname=url.pathname.endsWith(".html") ? url.pathname :
          (url.pathname.endsWith("/")?url.pathname:url.pathname+"/")+"index.html";
        if (!expected.has(pathname))
          return (await sw.matchPrecache(scoped("offline.html"))) || Response.error();
        const request = new Request(new URL(pathname,url.origin), {
          credentials:"same-origin",cache:"no-store",
        });
        const navigationDocument = response => {
          if (!response.redirected) return response;
          // Sites canonicalizes /index.html to /. Navigation uses manual
          // redirects, so returning a previously followed redirect is a
          // browser network error even when its final HTTP status is 200.
          const finalUrl=new URL(response.url);
          if (finalUrl.origin!==url.origin || !pathname.endsWith("/index.html") ||
              finalUrl.pathname!==pathname.slice(0,-"index.html".length))
            throw Error("EFHC_UNEXPECTED_HTML_REDIRECT");
          const headers=new Headers(response.headers);
          // Fetch already decoded these bytes; do not copy transfer metadata.
          headers.delete("content-length");
          headers.delete("content-encoding");
          return new Response(response.body,{status:response.status,statusText:response.statusText,headers});
        };
        try {return navigationDocument(await publicPages.handle({event,request}));}
        catch {
          // A public HTML navigation with nontracking query parameters can
          // miss Serwist's initial precache URL match and the runtime bucket.
          // Recover only the already-admitted, query-free export pathname
          // through Serwist's own current-generation precache lookup.
          try {
            const precached=await sw.matchPrecache(pathname);
            if (await correctHtml(precached)) return navigationDocument(precached);
          } catch {/* Missing, stale or unsafe document: use the offline shell. */}
          return (await sw.matchPrecache(scoped("offline.html"))) || Response.error();
        }
      }},
    {matcher:({request,url,sameOrigin}) => sameOrigin &&
      request.method==="GET" && inScope(url) && expected.has(url.pathname) &&
      isHtml(url.pathname),handler:publicPages},
    {matcher:({request,url,sameOrigin}) => sameOrigin &&
      request.method==="GET" && inScope(url) && isLocale(url.pathname),
      handler:publicLocale},
    {matcher:({request,url,sameOrigin}) => sameOrigin &&
      request.method==="GET" && inScope(url) && isMedia(url.pathname),
      handler:publicMedia},
    {matcher:({request,url,sameOrigin}) => sameOrigin &&
      request.method==="GET" && inScope(url) &&
      (/\/_next\/static\//.test(url.pathname) ||
       /\.[a-f0-9]{16}\.css$/i.test(url.pathname) ||
       (expected.has(url.pathname) && !isHtml(url.pathname))),
      handler:publicAssets},
  ],
});

// Native Serwist handles SKIP_WAITING, CACHE_URLS, precache revisions, and
// activation; the historical bootstrap bridge below is the sole exception.
sw.addEventListeners();

// One-time migration from the retired, pre-Serwist EFHC cache names.
// Serwist cannot cleanup arbitrary old names through precache revisioning.
// This runs only at native worker activation, after the predecessor has
// released control. Never fetch/replay/serve old assets from these caches.
const legacyCacheName = name =>
  /^efhc-pwa-/.test(name) ||
  /^efhc-public-pages(?:-|$)/.test(name) ||
  /^efhc-static-assets(?:-|$)/.test(name) ||
  /^efhc-public-media(?:-|$)/.test(name) ||
  /^efhc-public-translations(?:-|$)/.test(name);
const retireLegacyOnce = async () => {
  for (const name of await caches.keys()) {
    if (!legacyCacheName(name)) continue;
    const cache = await caches.open(name);
    const entries = await cache.keys();
    // A cache containing foreign or unproven URLs is not ours to delete.
    if (!entries.length || !entries.every(req => {
      try {return inScope(new URL(req.url));}
      catch {return false;}
    })) continue;
    await caches.delete(name);
  }
};
self.addEventListener("activate", event => {
  event.waitUntil(retireLegacyOnce());
});

// NO_SERWIST_NATIVE_EQUIVALENT: Serwist has no command for an explicit
// user-requested purge of just its runtime buckets. Keep precache and all
// owner-scoped storage untouched; never add periodic EFHC garbage collection.
const publicRuntimeCaches = Object.freeze([
  "efhc-serwist-pages",
  "efhc-serwist-assets",
  "efhc-serwist-locale",
  "efhc-serwist-media",
]);
const scopedClient = client => {
  try {return inScope(new URL(client.url));}
  catch {return false;}
};
const clientIsIdle = (client,purpose) => new Promise(resolve => {
  const channel = new MessageChannel();
  let finished = false;
  const finish = safe => {
    if (finished) return;
    finished = true;
    clearTimeout(timeout);
    channel.port1.close();
    resolve(safe);
  };
  const timeout = setTimeout(() => finish(false), 2500);
  channel.port1.onmessage = event => finish(event.data?.safe === true);
  try {client.postMessage({type:"EFHC_PWA_CLIENT_SAFE",purpose},[channel.port2]);}
  catch {finish(false);}
});
const allClientsIdle = async (sourceId,purpose) => {
  const clients = (await self.clients.matchAll({
    type:"window",includeUncontrolled:true,
  })).filter(scopedClient);
  // A legacy/unresponsive tab never authorizes a modern upgrade or purge.
  if (!clients.some(client => client.id === sourceId)) return false;
  return (await Promise.all(clients.map(client =>
    clientIsIdle(client,purpose)))).every(Boolean);
};

// Transitional bridge for the historical bootstrap. It cannot initiate a cache
// purge or override a concurrent scope client. The current protocol is below.
const historicalBootstrap = (event, type) => {
  const source = event.source;
  if (source?.type !== "window" || !source.id || !scopedClient(source)) return;
  if (type === "GET_ACTIVE_BUILD") {
    event.ports?.[0]?.postMessage({type:"ACTIVE_BUILD",buildId:CONFIG.build_id});
    return;
  }
  if (event.data.buildId !== CONFIG.build_id ||
      event.data.efhcSafeToActivate !== true) return;
  event.waitUntil((async () => {
    const clients = (await self.clients.matchAll({
      type:"window",includeUncontrolled:true,
    })).filter(scopedClient);
    if (clients.length !== 1 || clients[0].id !== source.id ||
        clients[0].visibilityState !== "visible" ||
        self.registration.waiting?.state !== "installed") return;
    await self.skipWaiting();
  })());
};

self.addEventListener("message", event => {
  const type = event.data?.type;
  if (type === "GET_ACTIVE_BUILD" || type === "ACTIVATE_WHEN_SAFE") {
    historicalBootstrap(event,type);
    return;
  }
  // New OWNER contract: an explicit reset can discard all EFHC public
  // generations, but only with a usable online release and no peer copies.
  if (type === "EFHC_PWA_FULL_RESET") {
    const source=event.source, reply=event.ports?.[0], nonce=event.data?.nonce;
    if (!source?.id || source.type!=="window" || !scopedClient(source) || !reply ||
        typeof nonce!=="string" || !/^[a-f0-9]{32}$/.test(nonce)) return;
    event.waitUntil((async()=>{
      const resetBlocker = async () => {
        const clients=(await self.clients.matchAll({type:"window",includeUncontrolled:true})).filter(scopedClient);
        if (clients.length!==1 || clients[0].id!==source.id) return "other-window";
        if (self.registration.installing) return "installing";
        return (await clientIsIdle(source,"maintenance")) ? null : "busy";
      };
      let blocker=await resetBlocker();
      if (blocker) { reply.postMessage({status:blocker}); return; }
      const manifestResponse=await fetch(scoped("pwa-build.json"),{cache:"no-store"});
      if (!manifestResponse.ok) throw Error("EFHC_RESET_MANIFEST");
      const manifest=await manifestResponse.json();
      const freshUrl=new URL(scoped(""),self.location.origin);
      freshUrl.searchParams.set("efhc-reset",nonce);
      const online=await fetch(freshUrl.href,{cache:"no-store",credentials:"same-origin"});
      if (!online.ok || !inScope(new URL(online.url)) || typeof manifest.build_id!=="string" ||
          !/^[a-zA-Z0-9_-]+$/.test(manifest.build_id) ||
          !(await online.text()).includes('name="efhc-build-id" content="'+manifest.build_id+'"')) {
        throw Error("EFHC_RESET_ONLINE_GENERATION");
      }
      blocker=await resetBlocker();
      if (blocker) { reply.postMessage({status:blocker}); return; }
      await withPublicRuntimePurge(async()=>{
        const native=sw.precacheStrategy.cacheName;
        for (const name of await caches.keys()) {
          if (name!==native && !publicRuntimeCaches.includes(name) && !legacyCacheName(name)) continue;
          const cache=await caches.open(name);
          const entries=await cache.keys();
          if (!entries.every(req=>inScope(new URL(req.url)))) throw Error("EFHC_RESET_FOREIGN_CACHE");
          if (publicRuntimeCaches.includes(name) && name!=="efhc-serwist-pages") {
            await new CacheExpiration(name,{maxEntries:1}).delete();
          }
          await caches.delete(name);
        }
      });
      resetNavigationNonce=nonce;
      reply.postMessage({status:"reset-ready"});
    })().catch(error=>reply.postMessage({status:
      error?.message === "EFHC_RESET_ONLINE_GENERATION" || error?.message === "EFHC_RESET_MANIFEST"
        ? "release-check" : "failed",
    })));
    return;
  }
  const emergency = type === "EFHC_PWA_EMERGENCY_CLEAR_CACHE";
  if (!emergency && type !== "EFHC_PWA_CHECK_CLIENTS" &&
      type !== "EFHC_PWA_CLEAR_PUBLIC_CACHE") return;
  const source = event.source;
  const reply = event.ports?.[0];
  if (!source?.id || source.type !== "window" || !scopedClient(source) || !reply) return;
  event.waitUntil((async () => {
    const purpose = type === "EFHC_PWA_CLEAR_PUBLIC_CACHE"
      ? "maintenance" : "upgrade";
    if (!emergency && !(await allClientsIdle(source.id,purpose))) {
      reply.postMessage({safe:false,status:"busy"});
      return;
    }
    if (type === "EFHC_PWA_CHECK_CLIENTS") {
      reply.postMessage({safe:true});
      return;
    }
    const result = await withPublicRuntimePurge(async () => {
      // Never touch the Serwist precache or another application's cache.
      const names = await caches.keys();
      let cleared = 0;
      for (const name of publicRuntimeCaches) {
        if (!names.includes(name)) continue;
        // Serwist's native expiration class removes persistent cache metadata.
        if (name !== "efhc-serwist-pages") {
          await new CacheExpiration(name,{maxEntries:1}).delete();
        }
        if (await caches.delete(name)) cleared++;
      }
      // Only the active generation's canonical offline page entries. Leave
      // successor revision keys, critical shared JS/CSS, and a neutral offline
      // fallback intact so open app copies can keep rendering safely.
      const precacheName = sw.precacheStrategy.cacheName;
      const offlinePageKeys = emergency
        ? (CONFIG.precache_critical || [])
            .filter(path => isHtml(path) && path !== scoped("offline.html") &&
              inScope(new URL(path,self.location.origin)))
            .map(path => sw.getPrecacheKeyForUrl(path))
            .filter(Boolean)
        : [];
      if (offlinePageKeys.length && names.includes(precacheName)) {
        const nativeCache = await caches.open(precacheName);
        for (const key of offlinePageKeys) {
          if (await nativeCache.delete(key)) cleared++;
        }
      }
      // Native read/expiration may transiently open an empty named cache.
      // Remove only such an empty shell once; do not erase unverified records
      // that could belong to a newly activated worker.
      for (const name of await caches.keys()) {
        if (!publicRuntimeCaches.includes(name)) continue;
        const cache = await caches.open(name);
        if (!(await cache.keys()).length) await caches.delete(name);
      }
      const remaining = await caches.keys();
      const offlinePagesRemain = offlinePageKeys.length > 0 && remaining.includes(precacheName) &&
        (await Promise.all(offlinePageKeys.map(key => caches.match(key,{cacheName:precacheName})))).some(Boolean);
      if (offlinePagesRemain || publicRuntimeCaches.some(name => remaining.includes(name))) {
        return {status:"failed"};
      }
      return {status:cleared ? "cleared" : "empty",count:cleared};
    });
    reply.postMessage(result);
  })().catch(() => reply.postMessage({safe:false,status:"failed"})));
});
