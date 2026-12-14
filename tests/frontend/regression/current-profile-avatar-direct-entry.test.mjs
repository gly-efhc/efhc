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

test("Linked avatar photos and URL removal retain reference controls", () => {
  const css = read("../../../frontend/src/styles/profile-settings-avatar.css");
  assert.match(editor, /className="efhc-profile-avatar-social-grid"/);
  assert.match(css, /\.efhc-profile-avatar-editor \.efhc-profile-avatar-social-grid\s*\{\s*grid-template-columns: repeat\(2,minmax\(0,1fr\)\)/);
  assert.ok(editor.includes("<span>{source.label}</span>"));
  assert.ok(editor.includes('disabled={!active || active.selection.kind !== "url" || save.isPending}'));
  assert.ok(editor.includes('if (clearUrlAfterSave) editUrl("");'));
});

test("Avatar editor uses the reference single panel and compact preview", () => {
  const css = read("../../../frontend/src/styles/profile-settings-avatar.css");
  assert.doesNotMatch(editor, /t\("profile\.avatar_url_hint"\)/);
  assert.match(css, /\.efhc-profile-avatar-editor\s*\{[\s\S]*?padding: \.6rem;[\s\S]*?border-radius: 12px;/);
  assert.match(css, /\.efhc-profile-avatar-url-preview\s*\{\s*display: block;\s*width: 4rem;\s*height: 4rem;/);
});
