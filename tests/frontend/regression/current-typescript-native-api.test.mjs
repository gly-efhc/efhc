import test from "node:test";
import assert from "node:assert/strict";
import { resolve } from "node:path";
import { API } from "typescript/sync";
import { ScriptTarget } from "typescript/ast";
import { createFileSystemWithLib } from "typescript/fs";
import { compileTestSource, runTestCommonJs } from "../helpers/test-compiler.mjs";

test("native TypeScript compiler API reports real semantic errors and accepts the corrected source", () => {
  const api = new API();
  const fileName = resolve("efhc-native-compiler-contract.ts");
  try {
    for (const [source, expected] of [
      ['export const answer: number = "wrong";', 1],
      ["export const answer: number = 42;", 0],
    ]) {
      const snapshot = api.createSnapshot({
        fileSystem: createFileSystemWithLib([[fileName, source]]),
        createPrograms: [{
          rootFiles: [fileName],
          compilerOptions: { strict: true, noEmit: true, target: ScriptTarget.ES2022 },
        }],
      });
      const program = snapshot.operation.createdPrograms[0];
      try {
        assert.equal(program.getSemanticDiagnostics().length, expected);
      } finally {
        program.dispose();
        snapshot.dispose();
      }
    }
  } finally {
    api.close();
  }
});

test("real single-file execution preserves CommonJS exports and rejects invalid syntax", () => {
  const code = compileTestSource("export const answer: bigint = 42n;");
  assert.equal(runTestCommonJs(code, {}).answer, 42n);
  assert.throws(() => compileTestSource("export const invalid: = ;"));
});
