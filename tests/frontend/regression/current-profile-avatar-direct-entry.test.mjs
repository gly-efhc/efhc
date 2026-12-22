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
  assert.ok(editor.includes('getAvailableSystemProfileAvatars().map'));
  assert.ok(editor.includes('maxLength={2048}'));
  assert.ok(editor.includes('expectedRevision: envelope.revision'));
  assert.ok(editor.includes('ownerAtStart'));
});

test("Linked avatar photos and URL removal retain reference controls", () => {
  const css = read("../../../frontend/src/styles/profile-avatar-dialog.css");
  assert.match(editor, /className="efhc-avatar-choice-strip"/);
  assert.match(css, /\.efhc-avatar-choice-strip\s*\{[^}]*overflow-x:auto/);
  assert.ok(editor.includes("availablePhotos.map"));
  assert.ok(editor.includes("aria-label={source.label}"));
  assert.ok(editor.includes('disabled={!active || !savedUrl || save.isPending}'));
  assert.ok(editor.includes('if (clearUrlAfterSave) editUrl("");'));
});

test("Avatar editor uses the reference single panel and compact preview", () => {
  const css = read("../../../frontend/src/styles/profile-avatar-dialog.css");
  assert.doesNotMatch(editor, /t\("profile\.avatar_url_hint"\)/);
  assert.match(css, /\.efhc-profile-avatar-editor\s*\{[^}]*margin: \.2rem 0;[^}]*padding: \.25rem 0;[^}]*border: 0 !important;[^}]*background: transparent !important;/);
  assert.match(css, /\.efhc-avatar-preview-frame\s*\{[^}]*width: clamp\(120px, 40vw, 160px\);[^}]*height: clamp\(120px, 40vw, 160px\);/);
});

test("Avatar portal uses one centered CT-independent compact geometry and unwrapped actions", () => {
  const css = read("../../../frontend/src/styles/profile-avatar-dialog.css");
  const username = read("../../../frontend/src/components/profile/ProfileUsernameEditor.tsx");
  assert.match(css, /\.efhc-modal-overlay\[data-interface-app-mode="user"\]:has\(\.efhc-profile-avatar-editor\)\s*\{\s*align-items: center !important;/);
  assert.match(css, /\.efhc-profile-avatar-url-actions\s*\{[^}]*flex-wrap: nowrap;/);
  assert.match(css, /\.efhc-profile-avatar-url-actions button\s*\{[^}]*3\.5cqi[^}]*white-space: nowrap;/);
  assert.match(css, /\.efhc-modal-sheet\s*\{[^}]*width: min\(calc\(100% - 1\.2rem\), 26\.8rem\);[^}]*border-radius: 1rem !important;[^}]*overflow: hidden;/);
  assert.match(css, /\.efhc-modal-header\s*\{[^}]*margin-top: 0 !important;[^}]*padding: \.5rem;[^}]*border-radius: 0;/);
  assert.match(css, /\.efhc-modal-body\s*\{[^}]*border-radius: 0;[^}]*overflow-y: auto;/);
  assert.ok(username.includes('className="efhc-profile-avatar-username-row"'));
  assert.match(css, /color-mix\(in srgb,#000000 95%,var\(--efhc-ct-accent\) 5%\)/);
  assert.match(css, /\.efhc-modal-sheet\s*\{[^}]*border:1px solid var\(--efhc-avatar-edge\)!important;/);
  assert.match(css, /\.efhc-modal-sheet\s*\{[^}]*box-shadow: none !important;/);
  for (let i=1;i<=10;i++) assert.ok(css.includes('data-color-theme-id="CT-'+String(i).padStart(2,"0")+'"'));
});

test("Avatar styles are included by the actual Next application", () => {
  const app = read("../../../frontend/src/pages/_app.tsx");
  assert.ok(app.includes('import "../styles/profile-avatar-dialog.css";'));
});

test("OWNER Q1142–Q1146: preview, bounded crop, default and confirmed username; no file upload", () => {
  const visual = read("../../../frontend/src/components/profile/UnifiedAvatar.tsx");
  const username = read("../../../frontend/src/components/profile/ProfileUsernameEditor.tsx");
  const schema = read("../../../frontend/src/lib/avatarPreference.ts");
  assert.ok(editor.includes('data-current-avatar-preview="true"'));
  assert.ok(editor.includes("crop: urlCrop"));
  assert.ok(editor.includes("selection: { ...photoSelection, crop: next }"));
  assert.ok(editor.includes('systemId: "avatar-01"'));
  assert.ok(editor.includes('type="range"'));
  assert.doesNotMatch(editor, /type="file"|FileReader|createObjectURL|FormData/);
  assert.match(schema, /zoom: z\.number\(\)\.int\(\)\.min\(100\)\.max\(300\)/);
  assert.ok(visual.includes("avatarCropStyle(props.value.crop)"));
  assert.ok(editor.includes("...avatarCropStyle(urlCrop)"));
  assert.ok(schema.includes("transformOrigin: position"));
  assert.ok(username.includes("setSaved(true)"));
  assert.ok(username.includes('t("profile.username_saved")'));
  for (const lang of ["da","de","en","es","fr","hi","id","it","ja","ko","pl","pt","ru","sw","tr","uk"]) {
    const dict = JSON.parse(read("../../../frontend/public/locale/" + lang + ".json"));
    for (const key of ["profile.avatar_crop_zoom","profile.avatar_crop_horizontal","profile.avatar_crop_vertical","profile.avatar_restore_default","profile.username_saved"])
      assert.ok(typeof dict[key] === "string" && dict[key].trim(), lang + " " + key);
  }
});

test("Avatar runtime stylesheet wins over frozen portal chroma and keeps complete action text", () => {
  const css = read("../../../frontend/src/styles/profile-avatar-dialog.css");
  assert.match(css, /\.efhc-modal-overlay\[data-interface-app-mode="user"\]\[data-color-theme-id\]:has\(\.efhc-profile-avatar-editor\) > \.efhc-modal-sheet\s*\{[^}]*background-color:color-mix/);
  assert.match(css, /\.efhc-profile-avatar-url-actions button\s*\{[^}]*flex: 1 0 auto;[^}]*padding: \.3rem clamp\(2px, \.7cqi, \.45rem\)/);
  assert.match(css, /\.efhc-modal-overlay\[data-interface-app-mode="user"\]:has\(\.efhc-profile-avatar-editor\)\s*\{[^}]*z-index: 2147483100 !important;/);
});


test("Profile photographs fill the existing circle and crop gestures commit once", () => {
  const css = read("../../../frontend/src/styles/profile-avatar-dialog.css");
  const visual = read("../../../frontend/src/components/profile/UnifiedAvatar.tsx");
  assert.match(page, /<ProfileAvatarVisual[\s\S]*?fillPhoto[\s\S]*?\/>/);
  assert.ok(visual.includes('width: fill ? "100%" : props.size'));
  assert.match(css, /\[data-avatar-gesture="true"\]\s*\{[^}]*touch-action: none/);
  assert.ok(editor.includes("setPointerCapture(event.pointerId)"));
  assert.ok(editor.includes("if (pointers.current.size) { rebase(); return; }"));
  assert.ok(editor.includes("onPointerCancel"));
  assert.ok(editor.includes("onLostPointerCapture"));
  assert.ok(editor.includes("Math.hypot"));
  assert.ok(editor.includes("onCommit={commitCurrentCrop}"));
  assert.doesNotMatch(editor, /t\("profile\.avatar_crop_(horizontal|vertical)"\)/);
  assert.ok(editor.includes("saving.current = true"));
});

test("OWNER: two system avatars use active CT and share one strip with social photos", () => {
  const base = read("../../../frontend/src/components/profile/BaseProfileAvatar.tsx");
  const manifest = JSON.parse(read("../../../frontend/public/assets/profile-avatars/manifest.json"));
  assert.deepEqual(manifest.slots.filter(s => s.available).map(s => s.id), ["avatar-01", "avatar-02"]);
  assert.ok(base.includes("--efhc-ct-accent"));
  assert.ok(base.includes('systemId === "avatar-02"'));
  assert.ok(editor.includes("getAvailableSystemProfileAvatars().map"));
  assert.ok(editor.includes("availablePhotos.map"));
  assert.doesNotMatch(editor, /efhc-profile-avatar-(social|preset)-grid/);
});

test("OWNER: only the EFHC logo background is theme-dependent", () => {
  const base = read("../../../frontend/src/components/profile/BaseProfileAvatar.tsx");
  const canon = read("../../../frontend/public/assets/efhc/canon/efhc_logo_canon.svg");
  const normalized = (d) => d.replace(/([AaCcHhLlMmQqSsTtVvZz])(?=[-.\d])/g, "$1 ").trim();
  const expected = [...canon.matchAll(/<path id="[^"]+" fill="#000000" fill-rule="evenodd" d="([^"]+)"/g)].map(m => normalized(m[1]));
  const actual = [...base.matchAll(/<path fill="#000000" fillRule="evenodd" d="([^"]+)"/g)].map(m => normalized(m[1]));
  assert.equal(expected.length, 2);
  assert.deepEqual(actual, expected);
  assert.match(base, /<circle data-avatar-logo-background="true" cx="4096" cy="4096" r="4163" fill="currentColor" \/>/);
  const logo = base.slice(base.indexOf('<svg viewBox="-163 -163 8518 8518"'));
  assert.equal((logo.match(/fill="currentColor"/g) || []).length, 1);
  const rank = read("../../../frontend/src/components/profile/RankAvatarVisual.tsx");
  const profile = read("../../../frontend/src/components/profile/ProfileAvatarVisual.tsx");
  assert.ok(rank.includes("<UnifiedAvatar"));
  assert.ok(profile.includes("<UnifiedAvatar"));
});


test("Rank avatar geometry stays bounded independently of the page stylesheet", () => {
  const rank = read("../../../frontend/src/components/profile/RankAvatarVisual.tsx");
  assert.match(rank, /flex: "0 0 24px", width: 24, height: 24, maxWidth: 24, maxHeight: 24/);
  assert.match(rank, /<UnifiedAvatar value=\{displayValue\(avatar\)\} size=\{24\} \/>/);
  assert.doesNotMatch(rank, /fillPhoto/);
  for (const file of ["pages/ranks.tsx", "components/RanksTable.tsx"]) {
    const source = read("../../../frontend/src/" + file);
    assert.match(source, /efhc-rank-avatar-name" style=\{\{ display: "flex", alignItems: "center"/);
  }
});

test("URL image uses the main draggable preview and saves only on explicit confirmation", () => {
  const start = editor.indexOf('data-current-avatar-preview="true"');
  const preview = editor.slice(start);
  assert.match(preview, /urlPreview \? \([\s\S]*?<AvatarCropPreview[\s\S]*?onChange=\{setUrlCrop\} onCommit=\{setUrlCrop\}/);
  assert.match(preview, /data-avatar-url-preview="true"[\s\S]*?avatarCropStyle\(urlCrop\)/);
  assert.equal((editor.match(/data-avatar-url-preview="true"/g) || []).length, 1);
  assert.match(editor, /data-avatar-gesture="true" data-no-modal-drag="true"/);
  assert.match(editor, /selection: \{ kind: "url", url: validatedUrl, crop: urlCrop \}/);
});

test("Profile name edits inline with a confirmation check and cancel, without duplicate editors", () => {
  const username = read("../../../frontend/src/components/profile/ProfileUsernameEditor.tsx");
  assert.match(page, /data-profile-username-edit-trigger="true"[\s\S]*?setUsernameEditorOpen\(true\)/);
  assert.match(page, /usernameEditorOpen \? \([\s\S]*?<ProfileUsernameEditor key=\{globalId\} initialName=\{username\} confirmWithCheck[\s\S]*?onConfirmed=\{\(\) => setUsernameEditorOpen\(false\)\} onCancel=\{\(\) => setUsernameEditorOpen\(false\)\}/);
  assert.equal((page.match(/<ProfileUsernameEditor/g) || []).length, 1);
  assert.doesNotMatch(page, /data-profile-username-dialog|open=\{usernameEditorOpen/);
  assert.doesNotMatch(editor, /ProfileUsernameEditor/);
  assert.match(username, /data-profile-username-inline="true"/);
  assert.equal((username.match(/<button\b/g) || []).length, 1);
  assert.match(username, /type=\{changed \? "submit" : "button"\} disabled=\{changed \? !canSave : save.isPending\}/);
  assert.match(username, /aria-label=\{t\(changed \? "common.save" : "common.cancel"\)\}/);
  assert.match(username, /onClick=\{changed \? undefined : onCancel\}/);
  assert.match(username, /const changed = draft !== null && clean !== \(profile.data\?\.username \?\? initialName\)\.trim\(\)/);
  assert.match(username, /if \(!onCancel \|\| save.isPending\) return;/);
  assert.match(username, /!editorRef.current.contains\(event.target\)\) onCancel\(\)/);
  assert.match(username, /document.addEventListener\("pointerdown", dismissOutside, true\)/);
  assert.match(username, /document.removeEventListener\("pointerdown", dismissOutside, true\)/);
  assert.doesNotMatch(username, /stopPropagation\(/);
  assert.match(username, /confirmWithCheck \? <svg/);
  assert.match(username, /beforeSend: stillCurrent/);
  assert.match(username, /previous\?\.profile.global_id === owner/);
  assert.match(username, /updatedAt: snapshotState\?\.dataUpdatedAt/);
  assert.match(username, /onConfirmed\?\.\(\)/);
});


test("Avatar reads and updates pin the owner session and retain the newest revision", () => {
  const hook = read("../../../frontend/src/queries/useAvatarPreference.ts");
  assert.match(hook, /getAuthSessionRevision\(\) === revision/);
  assert.match(hook, /getAuthAuthorizationHeader\(\) === actor/);
  assert.match(hook, /headers, beforeSend: stillCurrent/);
  assert.match(hook, /result.revision !== next.expectedRevision \+ 1/);
  assert.match(hook, /previous.revision > result.revision \? previous : result/);
  assert.match(hook, /cancelQueries\(\{ queryKey: key, exact: true \}\)/);
});

test("Temporary avatar loading errors preserve the selection and retry on foreground or online", () => {
  const visual = read("../../../frontend/src/components/profile/UnifiedAvatar.tsx");
  assert.match(visual, /setState\("slow"\)/);
  assert.match(visual, /state !== "error" \? \(/);
  assert.match(visual, /addEventListener\("online", retry\)/);
  assert.match(visual, /addEventListener\("visibilitychange", retry\)/);
  assert.match(visual, /<img key=\{attempt\} src=\{src\}/);
  assert.doesNotMatch(visual, /apiRequest|setInterval/);
});


test("OWNER: inline username frame, confirm and cancel inherit the active USER CT", () => {
  const css = read("../../../frontend/src/styles/profile-avatar-dialog.css");
  const username = read("../../../frontend/src/components/profile/ProfileUsernameEditor.tsx");
  assert.match(css, /\.efhc-independent-shell\[data-interface-app-mode="user"\]\[data-color-theme-id\]\s*\.efhc-profile-inline-username \.efhc-profile-avatar-url-input\s*\{[^}]*border-color: var\(--efhc-ct-accent\) !important/);
  assert.match(css, /\.efhc-independent-shell\[data-interface-app-mode="user"\]\[data-color-theme-id\]\s*\.efhc-profile-inline-username \.efhc-profile-avatar-url-actions button\s*\{[^}]*color: var\(--efhc-ct-accent\) !important/);
  assert.equal((username.match(/stroke="currentColor"/g) || []).length, 2);
});


test("OWNER: inline username field has one active CT border even when focused", () => {
  const css = read("../../../frontend/src/styles/profile-avatar-dialog.css");
  const focus = css.match(/\.efhc-profile-inline-username \.efhc-profile-avatar-url-input:focus\s*\{([^}]*)\}/)?.[1];
  assert.ok(focus);
  assert.match(focus, /border-width: 1px !important;/);
  assert.match(focus, /outline: none !important;/);
  assert.match(focus, /box-shadow: none !important;/);
  assert.doesNotMatch(css, /\.efhc-profile-inline-username \.efhc-profile-avatar-url-input:focus-visible\s*\{[^}]*outline: 2px/);
});


test("OWNER: displayed username has no frame and editing has exactly a 1px border", () => {
  const css = read("../../../frontend/src/styles/profile-avatar-dialog.css");
  assert.match(css, /\.efhc-profile-username-trigger\s*\{[^}]*border: 0;/);
  assert.match(css, /\.efhc-profile-username-trigger:focus-visible\s*\{[^}]*outline: none !important;[^}]*box-shadow: none !important;/);
  assert.match(css, /\.efhc-profile-inline-username \.efhc-profile-avatar-url-input\s*\{[^}]*border: 1px solid currentColor;/);
  assert.doesNotMatch(css, /\.efhc-profile-inline-username \.efhc-profile-avatar-url-input:focus\s*\{[^}]*border-width: 2px/);
});


test("OWNER: URL avatar is a persistent mini choice in the shared strip", () => {
  const hook = read("../../../frontend/src/queries/useAvatarPreference.ts");
  const schema = read("../../../frontend/src/lib/avatarPreference.ts");
  assert.match(editor, /const savedUrl = active\?\.selection.kind === "url" \? active.selection : envelope\?\.savedUrl/);
  assert.match(editor, /data-avatar-saved-url="true"[\s\S]*?selection: savedUrl[\s\S]*?<UnifiedAvatar/);
  assert.match(editor, /setUrlCrop\(stored.crop \?\? DEFAULT_AVATAR_CROP\)/);
  assert.match(editor, /setUrlCrop\(stored.preference.selection.crop \?\? DEFAULT_AVATAR_CROP\)/);
  assert.match(hook, /include_saved_url=true/);
  assert.match(hook, /remove_saved_url=true/);
  assert.match(schema, /savedUrl: avatarUrlChoiceSchema.nullish\(\)/);
});


test("OWNER: avatar save acknowledgement is plain text and expires after two seconds", () => {
  const css = read("../../../frontend/src/styles/profile-avatar-dialog.css");
  assert.match(editor, /const \[savedNotice, setSavedNotice\] = useState\(0\)/);
  assert.match(editor, /window.setTimeout\(\(\) => setSavedNotice\(0\), 2000\)/);
  assert.match(editor, /return \(\) => window.clearTimeout\(timeout\)/);
  assert.match(editor, /setSavedNotice\(\(previous\) => previous \+ 1\)/);
  assert.match(editor, /className="efhc-avatar-saved-notice">\{savedNotice && !message \? t\("profile.avatar_saved"\) : null\}/);
  assert.doesNotMatch(editor, /setMessage\(t\("profile.avatar_saved"\)\)/);
  assert.match(css, /\.efhc-avatar-saved-notice\s*\{[^}]*border: 0 !important;[^}]*background: transparent !important;[^}]*box-shadow: none !important;/);
  assert.match(editor, /setMessage\(t\("profile.avatar_save_failed"\)\)/);
});


test("OWNER: avatar save notice reserves one white text line even when empty", () => {
  const css = read("../../../frontend/src/styles/profile-avatar-dialog.css");
  const notice = css.match(/\.efhc-avatar-saved-notice\s*\{([^}]*)\}/)?.[1];
  assert.ok(notice);
  assert.match(notice, /color: #fff !important;/);
  assert.match(notice, /display: block !important;/);
  assert.match(notice, /min-height: 1\.25em;/);
  assert.match(notice, /margin: \.625rem 0;/);
  assert.doesNotMatch(notice, /transform:/);
  assert.match(css, /\.efhc-modal-sheet\s*\{\s*padding-bottom: 0 !important;/);
  assert.match(css, /\.efhc-modal-body\s*\{\s*padding-bottom: 0 !important;/);
  assert.match(css, /\.efhc-profile-avatar-editor\s*\{\s*margin-bottom: 0;\s*padding-bottom: 0;/);
  assert.match(css, /\.efhc-profile-avatar-editor \[aria-live="polite"\]:empty\s*\{\s*display: none;/);
  assert.match(editor, /<span role="status" className="efhc-avatar-saved-notice">/);
});


test("OWNER: native photo context menu cannot intercept avatar gesture surfaces", () => {
  const css = read("../../../frontend/src/styles/profile-avatar-dialog.css");
  assert.match(editor, /className="efhc-profile-avatar-current"[^>]*onContextMenu=\{\(event\) => event\.preventDefault\(\)\}/);
  assert.match(editor, /className="efhc-avatar-choice-strip"\s*onContextMenu=\{\(event\) => event\.preventDefault\(\)\}/);
  assert.match(css, /:is\(\.efhc-profile-avatar-current,\.efhc-avatar-choice-strip\)\s*\{[^}]*-webkit-touch-callout: none;/);
  assert.match(css, /:is\(\.efhc-profile-avatar-current,\.efhc-avatar-choice-strip\) img\s*\{[^}]*pointer-events: none;[^}]*-webkit-user-drag: none;/);
  assert.doesNotMatch(editor, /<input id="efhc-avatar-external-url"[^>]*onContextMenu/);
});
