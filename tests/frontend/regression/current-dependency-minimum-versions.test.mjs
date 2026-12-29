import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../../../frontend");
const read = (path) => JSON.parse(readFileSync(resolve(root, path), "utf8"));
const floors = read("dependency-minimum-versions.json");
const pkg = read("package.json");
const lock = read("package-lock.json");
const direct = {...pkg.dependencies, ...pkg.devDependencies};

function atLeast(actual, floor) {
  const parse = value => typeof value === "string" && /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/.test(value) ? value.split(".").map(BigInt) : null;
  const a = parse(actual), b = parse(floor);
  if (!a || !b) return false;
  for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return a[i] > b[i];
  return true;
}

test("OWNER stable dependency minimums permit higher releases but not downgrades", () => {
  assert.deepEqual(Object.keys(direct).sort(), Object.keys(floors).sort());
  for (const [name, floor] of Object.entries(floors)) {
    const actual = direct[name];
    assert.ok(atLeast(actual, floor), name + " must be stable >= " + floor);
    assert.equal(lock.packages["node_modules/" + name]?.version, actual, name);
    assert.equal(read("node_modules/" + name + "/package.json").version, actual, name);
    const [major, minor, patch] = floor.split(".").map(Number);
    assert.ok(atLeast([major+1, 0, 0].join("."), floor));
    assert.ok(!atLeast(floor+"-rc.1", floor));
    if (patch > 0) assert.ok(!atLeast([major,minor,patch - 1].join("."),floor));
    else if (minor > 0) assert.ok(!atLeast([major,minor - 1,999].join("."),floor));
    else if (major > 0) assert.ok(!atLeast([major - 1,999,999].join("."),floor));
  }
});
