// Independent research fixture. Runs the unmodified SDK and the protocol
// crypto implementation from the project's existing lockfile. Every HTTP
// endpoint is a local disposable loopback peer; no signing or broadcast.
import test from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { once } from "node:events";
import { setTimeout as sleep } from "node:timers/promises";
import { TonConnect, CHAIN, UserRejectsError } from "@tonconnect/sdk";
import { SessionCrypto } from "@tonconnect/protocol";
import { Address, beginCell } from "@ton/core";

const storage = () => {
  const values = new Map();
  return {
    async getItem(key) { return values.get(key) ?? null; },
    async setItem(key, value) { values.set(key, value); },
    async removeItem(key) { values.delete(key); },
  };
};

async function until(check, description) {
  const limit = Date.now() + 5000;
  while (!check()) {
    if (Date.now() >= limit) throw new Error("Timeout: " + description);
    await sleep(20);
  }
}

const rawAddress = (n) => "0:" + n.toString(16).padStart(64, "0");
const recipient = Address.parseRaw(rawAddress(100)).toString();
const bytes = (hex) => Buffer.from(hex, "hex");
const fixtureStateInit = beginCell().endCell().toBoc().toString("base64");

test("five independent official HTTP TonConnect sessions restore and route a declined request to the selected account", {
  timeout: 60000,
}, async (t) => {
  const streams = new Map();
  const sockets = new Set();
  const peers = new Map();
  const requests = [];
  const errors = [];
  const connectors = [];
  let origin;
  let eventId = 0;

  function walletEvent(peer, message) {
    const stream = streams.get(peer.clientId);
    if (!stream) throw new Error("Missing SDK SSE connection");
    const ciphertext = peer.crypto.encrypt(
      JSON.stringify(message), bytes(peer.clientId)
    );
    const envelope = {
      from: peer.crypto.sessionId,
      message: Buffer.from(ciphertext).toString("base64"),
    };
    stream.write("id: " + (++eventId) + "\ndata: " +
      JSON.stringify(envelope) + "\n\n");
  }

  // SDK endpoint only: no real bridge, no chain API and no private SDK fields.
  const server = createServer(async (req, res) => {
    try {
      const url = new URL(req.url, origin);
      if (url.pathname === "/wallets.json") {
        res.setHeader("Content-Type", "application/json");
        res.end(JSON.stringify([{
          app_name: "loopback_fixture",
          name: "Loopback fixture",
          image: origin + "/icon.png",
          about_url: origin + "/about",
          universal_url: "https://fixture.invalid/connect",
          bridge: [{ type: "sse", url: origin + "/bridge" }],
          platforms: ["linux", "browser"],
        }]));
        return;
      }
      if (url.pathname === "/bridge/events" && req.method === "GET") {
        const id = url.searchParams.get("client_id");
        assert.match(id, /^[0-9a-f]{64}$/);
        res.writeHead(200, {
          "Content-Type": "text/event-stream",
          "Cache-Control": "no-cache",
          Connection: "keep-alive",
        });
        res.flushHeaders();
        streams.set(id, res);
        res.on("close", () => {
          if (streams.get(id) === res) streams.delete(id);
        });
        res.write(": fixture ready\n\n");
        return;
      }
      if (url.pathname === "/bridge/message" && req.method === "POST") {
        const from = url.searchParams.get("client_id");
        const to = url.searchParams.get("to");
        const peer = peers.get(from);
        assert.ok(peer, "no request to unknown dApp session");
        assert.equal(to, peer.crypto.sessionId, "exact wallet session");
        const chunks = [];
        for await (const chunk of req) chunks.push(chunk);
        const ciphertext = Buffer.from(Buffer.concat(chunks).toString(), "base64");
        const request = JSON.parse(peer.crypto.decrypt(ciphertext, bytes(from)));
        assert.equal(request.method, "sendTransaction");
        const payload = JSON.parse(request.params[0]);
        assert.equal(payload.network, CHAIN.MAINNET);
        assert.equal(Address.parse(payload.from).toRawString(), peer.address);
        assert.equal(payload.messages.length, 1);
        assert.equal(payload.messages[0].address, recipient);
        assert.equal(payload.messages[0].amount, "1");
        requests.push({ clientId: from, address: peer.address, id: request.id });
        // Every request is refused. No signing, BOC or transfer occurs.
        res.writeHead(200);
        res.end();
        walletEvent(peer, {
          id: request.id,
          error: { code: 300, message: "Synthetic user rejection" },
        });
        return;
      }
      res.writeHead(404);
      res.end();
    } catch (error) {
      errors.push(error);
      if (!res.headersSent) res.writeHead(400);
      res.end();
    }
  });
  server.on("connection", socket => {
    sockets.add(socket);
    socket.on("close", () => sockets.delete(socket));
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  origin = "http://127.0.0.1:" + server.address().port;
  const heartbeat = setInterval(() => {
    for (const stream of streams.values()) {
      stream.write("event: message\ndata: heartbeat\n\n");
    }
  }, 500);
  t.after(async () => {
    clearInterval(heartbeat);
    for (const connector of connectors) {
      // Local transport pause, NOT wallet disconnect and NOT storage clear.
      // The fixture destroys sockets as a final process-local cleanup.
      try { connector.pauseConnection(); } catch {}
    }
    for (const socket of sockets) socket.destroy();
    await new Promise(resolve => server.close(resolve));
  });

  const stores = Array.from({ length: 5 }, storage);
  const makeConnector = (store) => {
    const connector = new TonConnect({
      manifestUrl: "https://fixture.invalid/tonconnect-manifest.json",
      storage: store,
      walletsListSource: origin + "/wallets.json",
      analytics: { mode: "off" },
      disableAutoPauseConnection: true,
    });
    connectors.push(connector);
    connector.setConnectionNetwork(CHAIN.MAINNET);
    connector.onStatusChange(() => {}, error => errors.push(error));
    return connector;
  };

  // Exercise the exact browser-only guard and actual official SDK link
  // generation. The universal link is a fixture string, never navigated.
  const proofConnector = new TonConnect({
    manifestUrl: "https://efhc.link/tonconnect-manifest.json",
    storage: storage(), walletsListSource: origin + "/wallets.json",
    analytics: { mode: "off" }, disableAutoPauseConnection: true,
  });
  proofConnector.setConnectionNetwork(CHAIN.MAINNET);
  const savedWindow=Object.getOwnPropertyDescriptor(globalThis,"window");
  const abortProof=new AbortController();
  try {
    Object.defineProperty(globalThis,"window",{configurable:true,writable:true,value:{
      location:{hostname:"efhc.link",origin:"https://efhc.link",pathname:"/"},
      addEventListener(){},removeEventListener(){},dispatchEvent(){return true;},
    }});
    const expiry=Math.floor(Date.now()/1000)+540;
    const nonce="aBcD1234_567890-12345678";
    const oldClaims={v:2,d:"efhc.link",n:nonce,e:expiry,o:"a".repeat(64),c:"-239"};
    const oversized="efhc_bind_recover."+Buffer.from(JSON.stringify(oldClaims)).toString("base64url")+"."+"a".repeat(64);
    const compact="efhc_bind_compact."+nonce+"."+expiry+"."+"a".repeat(64);
    const wallet={universalLink:"https://fixture.invalid/connect",bridgeUrl:origin+"/bridge"};
    assert.equal(Buffer.byteLength(oversized,"utf8"),285);
    assert.equal(Buffer.byteLength(compact,"utf8"),118);
    assert.throws(()=>proofConnector.connect(wallet,{request:{tonProof:oversized},signal:abortProof.signal}),/tonProof.*exceeds 128 bytes limit/);
    const link=proofConnector.connect(wallet,{request:{tonProof:compact},signal:abortProof.signal});
    const request=JSON.parse(new URL(link).searchParams.get("r"));
    assert.deepEqual(request.items.find(item=>item.name==="ton_proof"),{name:"ton_proof",payload:compact});
    assert.equal(new URL(link).origin,"https://fixture.invalid");
    assert.equal(request.items.find(item=>item.name==="ton_addr").network,CHAIN.MAINNET);
  } finally {
    abortProof.abort();
    if(savedWindow)Object.defineProperty(globalThis,"window",savedWindow);
    else delete globalThis.window;
  }

  const first = stores.map(makeConnector);
  for (let i = 0; i < first.length; i++) {
    const connector = first[i];
    const link = connector.connect({
      universalLink: "https://fixture.invalid/connect",
      bridgeUrl: origin + "/bridge",
    });
    const clientId = new URL(link).searchParams.get("id");
    assert.match(clientId, /^[0-9a-f]{64}$/);
    assert.ok(!peers.has(clientId), "fresh dApp session id");
    const peer = {
      clientId,
      crypto: new SessionCrypto(),
      address: rawAddress(i + 1),
      eventId: 1,
    };
    peers.set(clientId, peer);
    await until(() => streams.has(clientId), "initial SSE subscription");
    walletEvent(peer, {
      event: "connect",
      id: peer.eventId,
      payload: {
        items: [{
          name: "ton_addr",
          address: peer.address,
          network: CHAIN.MAINNET,
          publicKey: "01".repeat(32),
          walletStateInit: fixtureStateInit,
        }],
        device: {
          platform: "linux",
          appName: "loopback_fixture",
          appVersion: "1.0.0",
          maxProtocolVersion: 2,
          features: [{ name: "SendTransaction", maxMessages: 4 }],
        },
      },
    });
    await until(() => connector.connected, "official connect event");
    assert.equal(connector.account.address, peer.address);
  }
  assert.equal(peers.size, 5);
  assert.equal(new Set([...peers.values()].map(p => p.crypto.sessionId)).size, 5);
  assert.deepEqual(first.map(c => c.account.address), [1, 2, 3, 4, 5].map(rawAddress));

  // Simulate a reload of the dApp: stop only transport; reuse each untouched
  // public IStorage implementation with a new official SDK instance.
  for (const connector of first) await connector.pauseConnection();
  await until(() => streams.size === 0, "old SSE streams closed");
  const restored = stores.map(makeConnector);
  for (const connector of restored) await connector.restoreConnection();
  await until(() => restored.every(c => c.connected), "five restored sessions");
  assert.deepEqual(restored.map(c => c.account.address), [1, 2, 3, 4, 5].map(rawAddress));
  assert.equal(streams.size, 5);
  assert.ok([...streams.keys()].every(id => peers.has(id)), "original five client ids");

  // Application selection uses only official account state, never the
  // external wallet app's foreground account or a guessed sender.
  for (const index of [1, 3]) {
    const chosen = restored[index];
    await assert.rejects(chosen.sendTransaction({
      validUntil: Math.floor(Date.now() / 1000) + 60,
      network: CHAIN.MAINNET,
      from: chosen.account.address,
      messages: [{ address: recipient, amount: "1" }],
    }), error => error instanceof UserRejectsError);
    assert.ok(restored.every(c => c.connected), "decline preserves all connections");
  }
  assert.deepEqual(requests.map(x => x.address), [rawAddress(2), rawAddress(4)]);
  assert.notEqual(requests[0].clientId, requests[1].clientId);

  // Wallet-side revocation of exactly one session is not an app-wide reset.
  const removed = [...peers.values()][0];
  walletEvent(removed, { event: "disconnect", id: ++removed.eventId, payload: {} });
  await until(() => !restored[0].connected, "one remote disconnect");
  assert.ok(restored.slice(1).every(c => c.connected));
  assert.deepEqual(errors, []);
});
