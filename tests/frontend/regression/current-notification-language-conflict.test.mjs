import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";
import { runInNewContext } from "node:vm";
import test from "node:test";

const source = readFileSync(new URL("../../../frontend/src/hooks/useNotificationPreferences.tsx", import.meta.url), "utf8");
const start = source.indexOf("    } catch (error) {");
const end = source.indexOf("    } finally {", start);
assert.ok(start >= 0 && end > start);
const recovery = compileTestSnippet("async function recover(error) {\n" + source.slice(start + "    } catch (error) {".length, end) + "\n}\nrecover");
class ApiError extends Error {
  constructor(status, payload) { super("fixture transport response"); this.status = status; this.payload = payload; }
}
async function exercise(changes, projection, status = 409, stillCurrent = true) {
  const applied = [], failures = [], invalidations = [];
  const recover = runInNewContext(recovery, {
    ApiError, changes, scope: "fixture-owner:1", verified: { readId: 12 },
    preference: { revision: 3 }, key: ["snapshot", "fixture-owner"],
    current: () => stillCurrent,
    // Boundary fixture: emulate only the schema parser's output, not recovery logic.
    notificationPreferencesSchema: { safeParse: value => value === projection && projection
      ? { success: true, data: projection } : { success: false } },
    apply: async value => { applied.push(value); },
    setFailure: value => { failures.push(value); },
    client: { invalidateQueries: async value => { invalidations.push(value); } },
  });
  await recover(new ApiError(status, { detail: { current: projection } }));
  return { applied, failures, invalidations };
}
test("confirmed language conflict applies server revision without parasite message or replay", async () => {
  const projection = { enabled: true, language: "ru", revision: 4 };
  const result = await exercise({ language: "ru" }, projection);
  assert.deepEqual(result.applied, [projection]);
  assert.equal(result.failures.length, 0);
  assert.equal(result.invalidations.length, 0);
});
test("different language, malformed or stale projection, other failures and enabled conflicts remain visible", async () => {
  for (const [changes, projection, status, refresh] of [
    [{ language: "ru" }, { enabled: true, language: "en", revision: 4 }, 409, false],
    [{ language: "ru" }, { enabled: true, language: "ru", revision: 2 }, 409, true],
    [{ language: "ru" }, null, 409, true],
    [{ language: "ru" }, null, 503, true],
    [{ enabled: true }, { enabled: true, language: "ru", revision: 4 }, 409, false],
    [{ enabled: false, language: "ru" }, { enabled: true, language: "ru", revision: 4 }, 409, false],
  ]) {
    const result = await exercise(changes, projection, status);
    assert.equal(result.failures.length, 1);
    assert.equal(result.failures[0].mustRefresh, refresh);
    assert.equal(result.invalidations.length, refresh ? 1 : 0);
  }
  const fenced = await exercise({ language: "ru" }, { enabled: true, language: "ru", revision: 4 }, 409, false);
  assert.equal(fenced.applied.length + fenced.failures.length + fenced.invalidations.length, 0);
});
