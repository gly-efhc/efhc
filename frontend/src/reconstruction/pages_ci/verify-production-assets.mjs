import { createHash } from "node:crypto";
import { existsSync, readFileSync, statSync } from "node:fs";
import { resolve, sep } from "node:path";

const root = process.cwd();
const manifestPath = resolve(root, "release-assets-manifest.json");
const faqLanguages = [
  "ru", "en", "uk", "de", "fr", "es", "it",
  "tr", "pl", "da", "hi", "id", "sw", "pt", "ko", "ja", "vi", "ms", "th", "fil",
];

// The regional Portuguese FAQ shares the existing selector code pt.
const faqAssetLocales = [...faqLanguages, "pt-BR"];
const requiredFaqAssets = [...faqAssetLocales.map(lang => `public/faq/${lang}.json`), "src/data/faq/catalogs.ts"];

function fail(message) {
  console.error(`EFHC RELEASE ASSETS VERIFY: FAIL; ${message}`);
  process.exit(1);
}

function checksum(path) {
  return createHash("sha256")
    .update(readFileSync(path))
    .digest("hex");
}

if (!existsSync(manifestPath)) {
  fail("release-assets-manifest.json is missing");
}

let manifest;
try {
  manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
} catch (error) {
  fail(`invalid release asset manifest: ${error}`);
}
if (manifest.schema !== "efhc.frontend.faq-assets") {
  fail("unsupported release asset manifest schema");
}
if (!manifest.files || typeof manifest.files !== "object") {
  fail("manifest files map is missing");
}
if (manifest.asset_state !== "CHECKED_IN_BEFORE_RELEASE_PACKAGING") {
  fail("frontend assets are not marked checked-in");
}
if (manifest.packaging_mutates_runtime_assets !== false) {
  fail("release packaging must not mutate runtime assets");
}
if (
  !Array.isArray(manifest.packaging_generation_dependencies) ||
  manifest.packaging_generation_dependencies.length !== 0
) {
  fail("release packaging generation dependency forbidden");
}
if (manifest.ssot_role !== "DUPLICATE_CONTROL_ONLY_NO_RUNTIME_WRITE") {
  fail("FAQ SSOT must be duplicate control only");
}
if (manifest.packaging_source !== "checked-in production frontend assets") {
  fail("release packaging source must be checked-in assets");
}

if (Object.keys(manifest.files).length !== requiredFaqAssets.length ||
    requiredFaqAssets.some(path => !Object.hasOwn(manifest.files, path))) {
  fail("approved FAQ asset scope mismatch");
}

for (const [relativePath, expected] of Object.entries(manifest.files)) {
  const absolutePath = resolve(root, relativePath);
  if (absolutePath !== root && !absolutePath.startsWith(root + sep)) {
    fail(`unsafe asset path: ${relativePath}`);
  }
  if (!existsSync(absolutePath) || !statSync(absolutePath).isFile()) {
    fail(`missing packaged asset: ${relativePath}`);
  }
  const expectedHash = Array.isArray(expected)
    ? expected.join("")
    : expected;
  const actual = checksum(absolutePath);
  if (actual !== expectedHash) {
    fail(`checksum mismatch: ${relativePath}`);
  }
  if (relativePath.endsWith(".json")) {
    try {
      JSON.parse(readFileSync(absolutePath, "utf8"));
    } catch (error) {
      fail(`invalid JSON asset ${relativePath}: ${error}`);
    }
  }
}

// Locale packaging checks the file and JSON container only; editorial keys
// and translated copy are not CI acceptance criteria (OWNER 2026-12-13).
const uiLanguages = [...faqLanguages, "nl"];
for (const language of uiLanguages) {
  const path = resolve(root, "public", "locale", language + ".json");
  if (!existsSync(path) || !statSync(path).isFile()) fail("missing locale asset: " + language);
  try {
    const locale = JSON.parse(readFileSync(path, "utf8"));
    if (!locale || typeof locale !== "object" || Array.isArray(locale)) fail("invalid locale JSON object: " + language);
  } catch (error) { fail("invalid locale JSON: " + language + ": " + error); }
}

console.log("EFHC RELEASE ASSETS VERIFY: PASS; approved FAQ assets=" +
  requiredFaqAssets.length + "; languages=" + uiLanguages.length);

