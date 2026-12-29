import { createRequire } from "node:module";
import vm from "node:vm";

const require = createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES ||
  new URL("../../../frontend/package.json", import.meta.url));
const { transformSync } = require("esbuild");

// Runtime-contract tests execute actual source modules and isolated source
// snippets. TypeScript 7 performs project type-checking; the already installed
// esbuild compiler handles single-file transpilation in these fixtures.
export function compileTestSource(source, { fileName = "source.ts", target = "es2022",
  format = "cjs", jsx = false } = {}) {
  const loader = jsx || fileName.endsWith(".tsx") ? "tsx" : "ts";
  return transformSync(source, {
    loader, target, sourcefile: fileName,
    ...(format === "script" ? {} : { format, supported: { "dynamic-import": false } }),
    jsx: "transform",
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
