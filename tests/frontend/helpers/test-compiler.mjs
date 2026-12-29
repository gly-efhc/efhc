import { createRequire } from "node:module";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const require = createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES ||
  new URL("../../../frontend/package.json", import.meta.url));
const { transformSync, buildSync } = require("esbuild");

// Runtime-contract tests execute actual source modules and isolated source
// snippets. TypeScript 7 performs project type-checking; the already installed
// esbuild compiler handles single-file transpilation in these fixtures.
export function compileTestSource(source, { fileName = "source.ts", target = "es2022",
  format = "cjs", jsx = false } = {}) {
  let loader = jsx || fileName.endsWith(".tsx") ? "tsx" : "ts";
  const styledJsx = loader === "tsx" && /<style\s+jsx(?:\s|[=>])/.test(source);
  if (styledJsx) {
    // Match Next's scoped CSS compilation in source-runtime SSR tests.
    // React must receive the styled-jsx component, not a DOM style prop.
    const { transformSync: transformStyledJsx } = require("next/dist/compiled/babel/core");
    const javascript = transformSync(source, {
      loader, target, sourcefile: fileName, jsx: "preserve",
    }).code;
    source = transformStyledJsx(javascript, {
      filename: fileName,
      babelrc: false,
      configFile: false,
      parserOpts: { plugins: ["jsx"] },
      plugins: [require.resolve("styled-jsx/babel")],
    }).code;
    loader = "jsx";
  }
  return transformSync(source, {
    loader, target, sourcefile: fileName,
    ...(format === "script" ? {} : { format, supported: { "dynamic-import": false } }),
    // The first TSX-preserve pass may validly elide the unused default
    // React import. Use React's explicit automatic runtime for this JSX.
    jsx: styledJsx ? "automatic" : "transform",
  }).code;
}

// CommonJS source compiled by esbuild can replace module.exports. Preserve the
// fixture's own globals, mocks and sandbox, returning the actual exports.
export function runTestCommonJs(code, context, options) {
  const module = { exports: context.exports ?? {} };
  context.module = module;
  context.exports = module.exports;
  vm.runInNewContext(code, context, options);
  context.exports = module.exports;
  return module.exports;
}

// Compile source snippets as plain scripts; keep the last expression and the
// fixture's existing VM globals exactly as before, without Node strip APIs.
export function compileTestSnippet(source) {
  return compileTestSource(source, { format: "script" });
}

// Execute actual imported TypeScript in the test process realm (some tests
// deliberately replace globalThis.window). Bundling resolves local TS/JSON
// imports, not mocks; third-party packages use the normal package resolver.
const loadedTestModules = new Map();
export function loadTestModule(url) {
  const filename = fileURLToPath(url);
  if (loadedTestModules.has(filename)) return loadedTestModules.get(filename);
  const code = buildSync({ entryPoints: [filename], bundle: true, write: false,
    platform: "node", format: "cjs", target: "es2022", packages: "external",
  }).outputFiles[0].text;
  const module = { exports: {} };
  const evaluate = new Function("require", "module", "exports", "__filename", "__dirname", code);
  evaluate(createRequire(url), module, module.exports, filename, fileURLToPath(new URL(".", url)));
  loadedTestModules.set(filename, module.exports);
  return module.exports;
}
