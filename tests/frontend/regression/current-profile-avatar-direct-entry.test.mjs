import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
const page = read("../../../frontend/src/features/profile/WebProfilePage.tsx");
const editor = read("../../../frontend/src/components/profile/AvatarPreferenceEditor.tsx");
test("Profile avatar opens independent reference editor directly with current CT", () => {
  assert.ok(page.includes('onClick={() => setAvatarEditorOpen(true)}'));
  assert.match(page, /<Modal\s+open=\{avatarEditorOpen\}[\s\S]*?portalColorThemeId=\{colorThemeId\}\s*>\s*<AvatarPreferenceEditor\s*\/>\s*<\/Modal>/);
  assert.ok(!page.includes("<ProfileModal"));
  assert.ok(page.includes("<ProfileSettingsDialog"));
  assert.ok(page.includes('router.push("/admin")'));
});
test("Avatar controls preserve owner-backed preference and reference URL constraints", () => {
  assert.ok(editor.includes('t("profile.avatar_linked_accounts")'));
  assert.ok(editor.includes('maxLength={2048}'));
  assert.ok(editor.includes('expectedRevision: envelope.revision'));
  assert.ok(editor.includes('ownerAtStart'));
});
