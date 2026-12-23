"""Validate an exact, OWNER-approved UI preview snapshot; fail closed.
No path-only TypeScript bypass. A modified manifest must bind the precise base,
every changed blob and a nonempty set of required rendered checks. Manual
full review and nonvisual changes always retain the complete suite.
"""
import argparse
import json
import re
import subprocess
from pathlib import PurePosixPath

from visual_preview_scope import css_path

MANIFEST = ".github/approved-visual-preview.json"
CONTROL_FILES = {
    ".github/workflows/efhc-pages.yml",
    "scripts/ci/approved_visual_preview.py",
}
UI_FILES = {
    "frontend/src/lib/colorThemeRegistry.ts",  # OWNER presentation order only
    "frontend/src/components/interface-settings/InterfaceIndicators.tsx",
    "frontend/src/components/profile/CompactThemeCarousel.tsx",
    "frontend/src/components/ExchangePanel.tsx",
    "frontend/public/locale/da.json",
    "frontend/public/locale/de.json",
    "frontend/public/locale/en.json",
    "frontend/public/locale/es.json",
    "frontend/public/locale/fil.json",
    "frontend/public/locale/fr.json",
    "frontend/public/locale/hi.json",
    "frontend/public/locale/id.json",
    "frontend/public/locale/it.json",
    "frontend/public/locale/ja.json",
    "frontend/public/locale/ko.json",
    "frontend/public/locale/ms.json",
    "frontend/public/locale/nl.json",
    "frontend/public/locale/pl.json",
    "frontend/public/locale/pt.json",
    "frontend/public/locale/ru.json",
    "frontend/public/locale/sw.json",
    "frontend/public/locale/th.json",
    "frontend/public/locale/tr.json",
    "frontend/public/locale/uk.json",
    "frontend/public/locale/vi.json",
    "frontend/src/lib/portuguese-brazil.json",
    "frontend/src/lib/interfaceVariantRegistry.ts",
    "frontend/src/lib/settings.ts",
    "frontend/src/lib/themePageRegistry.ts",
    "frontend/src/types/interfaceCustomization.ts",
    "frontend/src/components/interface-settings/InterfaceCustomizationProvider.tsx",
    "frontend/src/components/Layout.tsx",
    # Exact OWNER-approved Admin visual projection, not authorization or mutations.
    "frontend/src/components/GlobalHeader.tsx",
    "frontend/src/components/admin/AdminDashboardUiKit.tsx",
    "frontend/src/components/admin/AdminPage.tsx",
    "frontend/src/components/admin/AdminStatCard.tsx",
    "frontend/src/components/admin/fitAdminLabel.ts",
    "frontend/src/pages/_app.tsx",
    "scripts/parity/generate_shell.mjs",
    "frontend/public/react-viewport.css",
    "frontend/public/user-shell.css",
    "frontend/src/pages/admin/bank.tsx",
    "frontend/src/components/admin/AdminPanelsObligationsRuntime.tsx",
    "frontend/src/components/WithdrawRequestFilter.tsx",
    "frontend/src/components/profile/ProfileWalletSection.tsx",
    "frontend/src/features/profile/WebProfilePage.tsx",
    "frontend/src/features/hub/HubPage.tsx",  # Exact OWNER-authorized template surface
    "frontend/src/components/referrals/ReferralListPage.tsx",
    "frontend/src/pages/panels.tsx",
    "frontend/src/pages/tasks.tsx",
    "frontend/src/pages/withdraw.tsx",
    "frontend/src/pages/referrals.tsx",
    "frontend/src/pages/referrals/my.tsx",
    "frontend/src/pages/support.tsx",
}
CHECKS = {
    "Admin shares the selected player Header and active palette without applying USER layout to Admin",
    "OWNER Withdraw feedback remains stable across three templates",
    "OWNER My Panels card positions 1/9 and square preset",
    "OWNER Panels 7 spacing and activation 1/5 order",
    "mobile Exchange keeps the amount label unpainted and all actions reachable",
    "Four OWNER row headers keep real metrics and canonical divider shapes",
    "Panels generation metrics keep their labels and put Generation before Total generation in every template",
    "Retired Tasks and Referrals layouts return to the default; only active groups can be customized",
    "OWNER square USER forms: CT02 preset, individual override and restoration",
    "OWNER Withdraw request filter disclosure",
    "OWNER Withdraw third flat summary variant",
}
SHA = re.compile(r"^[0-9a-f]{40}$")


def git(*args):
    return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL)


def permitted(path):
    p = PurePosixPath(path)
    return (path in CONTROL_FILES or path in UI_FILES or css_path(path)
            or (str(p.parent) in ("tests/frontend/parity", "tests/frontend/regression")
                and p.suffix in (".mjs", ".json")))


def approved_checks(base, head):
    try:
        if not SHA.fullmatch(base or "") or not SHA.fullmatch(head or ""):
            return []
        if git("rev-parse", "HEAD").decode().strip() != head:
            return []
        git("merge-base", "--is-ancestor", base, head)
        raw = git("diff", "--name-status", "-z", "--no-renames", base, head, "--").split(b"\0")
        if not raw or raw[-1] != b"" or (len(raw) - 1) % 2:
            return []
        changes = dict((p.decode(), s) for s, p in zip(raw[:-1:2], raw[1:-1:2]))
        if changes.pop(MANIFEST, None) not in (b"A", b"M") or not changes:
            return []
        doc = json.loads(git("show", head + ":" + MANIFEST))
        if doc.get("base") != base or doc.get("schema") != 1:
            return []
        checks = doc.get("checks")
        if not isinstance(checks, list) or not checks or len(set(checks)) != len(checks) or any(c not in CHECKS for c in checks):
            return []
        if not doc.get("owner_approval") or set(doc.get("files", {})) != set(changes):
            return []
        for path, status in changes.items():
            if status not in (b"A", b"M") or not permitted(path):
                return []
            entry = git("ls-tree", "-z", head, "--", path).split(b"\t", 1)[0].decode()
            mode, kind, blob = entry.split()
            if mode != "100644" or kind != "blob" or blob != doc["files"][path]:
                return []
            # For financial Admin renderers permit only the explicitly approved
            # data attributes used to project reference progress colors.
            if path in ("frontend/src/pages/admin/bank.tsx",
                        "frontend/src/components/admin/AdminPanelsObligationsRuntime.tsx"):
                if status != b"M":
                    return []
                before = git("show", base + ":" + path).decode()
                after = git("show", head + ":" + path).decode()
                marker = r' data-admin-progress-(?:track|segment)="(?:bank-ratio|bank-map|panel-map|reserve|circulation)"'
                if re.sub(marker, "", after) != before:
                    return []
            # This approval admits only the specific visual exchange prompt,
            # not arbitrary locale edits or altered financial descriptions.
            if path.startswith("frontend/public/locale/") or path == "frontend/src/lib/portuguese-brazil.json":
                if status != b"M":
                    return []
                before = json.loads(git("show", base + ":" + path))
                after = json.loads(git("show", head + ":" + path))
                if set(before) != set(after) or {key for key in before if before[key] != after[key]} != {"exchange.amount_kwh_label"}:
                    return []
        return checks
    except (subprocess.CalledProcessError, UnicodeError, OSError, ValueError, TypeError, KeyError):
        return []



# Tutorial visual preview is separate from functional qualification. It is allowed
# only for an exact OWNER-approved diff of presentation files. Never classify a
# change to tutorial navigation, actions, authentication, rewards or test code.
TUTORIAL_DIR = "frontend/src/features/tutorial/"
TUTORIAL_COPY = TUTORIAL_DIR + "tutorial-russian-copy.json"
TUTORIAL_STYLE = TUTORIAL_DIR + "tutorial.module.css"
TUTORIAL_TARGET = TUTORIAL_DIR + "tutorial-russian.ts"
TUTORIAL_BOOTSTRAP_BASE = "4dfb3dc185f5aecbe22a726183da8251c0c682da"
# OWNER approved only the two stale expectations: the referral sentence and
# the level progress track contour. Both source and browser checks remain active.
TUTORIAL_EXPECTATION_UPDATES = {
    "tests/frontend/regression/current-user-interactive-tutorial.test.mjs": [
        [
            "/каждого нового активного прямого реферала/",
            "/каждого нового реферала начисляется бонус 0,1 EFHCb после активации им первой панели/"
        ],
        [
            "'.efhc-energy-stage_meter','.efhc-energy-stage_range'",
            "'.efhc-energy-progress-track[data-progress-canon=\"true\"]'"
        ]
    ],
    "tests/frontend/parity/tutorial-browser.mjs": [
        [
            "level:'.efhc-energy-stage_meter'",
            "level:'.efhc-energy-progress-track[data-progress-canon=\"true\"]'"
        ],
        [
            "end=s==='level'?document.querySelector('.efhc-energy-stage_range')?.getBoundingClientRect():null",
            "end=null"
        ],
        [
            "if(step!=='level')assert.equal(actual.radius,geometry.radius,step+' matches frame');",
            "assert.equal(actual.radius,geometry.radius,step+' matches frame');"
        ]
    ]
}


def tutorial_visual_approved(base, head):
    try:
        if not SHA.fullmatch(base or "") or not SHA.fullmatch(head or ""):
            return False
        if git("rev-parse", "HEAD").decode().strip() != head:
            return False
        git("merge-base", "--is-ancestor", base, head)
        raw = git("diff", "--name-status", "-z", "--no-renames", base, head, "--").split(b"\0")
        if not raw or raw[-1] != b"" or (len(raw) - 1) % 2:
            return False
        changes = {p.decode(): status for status, p in zip(raw[:-1:2], raw[1:-1:2])}
        if changes.pop(MANIFEST, None) not in (b"A", b"M") or not changes:
            return False
        doc = json.loads(git("show", head + ":" + MANIFEST))
        if (doc.get("schema") != 2 or doc.get("kind") != "tutorial_visual"
                or doc.get("base") != base or not doc.get("owner_approval")
                or set(doc.get("files", {})) != set(changes)):
            return False
        visual = {TUTORIAL_COPY, TUTORIAL_STYLE, TUTORIAL_TARGET}
        # One-time activation of this narrowly scoped routing. A later change to
        # CI control files must go through the normal protected qualification.
        bootstrap = doc.get("bootstrap") is True
        if bootstrap:
            if base != TUTORIAL_BOOTSTRAP_BASE or not CONTROL_FILES.issubset(changes):
                return False
            allowed = visual | CONTROL_FILES | set(TUTORIAL_EXPECTATION_UPDATES)
        else:
            allowed = visual | set(TUTORIAL_EXPECTATION_UPDATES)
        if not set(changes).issubset(allowed) or not set(changes).intersection(visual):
            return False
        for path, status in changes.items():
            if status != b"M":
                return False
            entry = git("ls-tree", "-z", head, "--", path).split(b"\t", 1)[0].decode()
            mode, kind, blob = entry.split()
            if mode != "100644" or kind != "blob" or blob != doc["files"][path]:
                return False
            before = git("show", base + ":" + path).decode()
            after = git("show", head + ":" + path).decode()
            if path in TUTORIAL_EXPECTATION_UPDATES:
                revised = before
                for old, new in TUTORIAL_EXPECTATION_UPDATES[path]:
                    if revised.count(old) != 1:
                        return False
                    revised = revised.replace(old, new)
                if revised != after:
                    return False
            if path == TUTORIAL_COPY:
                old, new = json.loads(before), json.loads(after)
                if set(old) != set(new) or old.get("controls") != new.get("controls"):
                    return False
                if set(old["steps"]) != set(new["steps"]):
                    return False
                for key, step in old["steps"].items():
                    value = new["steps"][key]
                    if set(step) != {"title", "body"} or set(value) != {"title", "body"}:
                        return False
                    if not all(isinstance(v, str) and v.strip() for v in value.values()):
                        return False
            if path == TUTORIAL_STYLE:
                # Styling may not alter hit-testing, hiding, stacking, geometry,
                # navigation or external resources in the instruction overlay.
                props = {"color", "border", "border-color", "box-shadow",
                         "background", "background-color", "background-image",
                         "backdrop-filter", "-webkit-backdrop-filter", "white-space"}
                def guarded_css(source):
                    clean = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
                    protected = []
                    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", clean):
                        for name, val in re.findall(r"(?:^|;)\s*([-\w]+)\s*:\s*([^;{}]+)", body):
                            if name not in props:
                                protected.append((selector.strip(), name, val.strip()))
                    return protected
                if guarded_css(before) != guarded_css(after):
                    return False
                if re.findall(r"(?:url\s*\(|@import)[^;{}]*", before, re.I) != re.findall(r"(?:url\s*\(|@import)[^;{}]*", after, re.I):
                    return False
            if path == TUTORIAL_TARGET:
                old_target = '"selector": ".efhc-energy-stage_meter",\n    "highlightThrough": ".efhc-energy-stage_range"'
                new_target = '"selector": ".efhc-energy-progress-track[data-progress-canon=\\"true\\"]"'
                if before.count(old_target) != 1 or before.replace(old_target, new_target) != after:
                    return False
        return True
    except (subprocess.CalledProcessError, UnicodeError, OSError, ValueError, TypeError, KeyError):
        return False


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="")
    parser.add_argument("--head", required=True)
    parser.add_argument("--tutorial-visual", action="store_true")
    args = parser.parse_args()
    if args.tutorial_visual:
        print("true" if tutorial_visual_approved(args.base, args.head) else "false")
    else:
        print(json.dumps(approved_checks(args.base, args.head), separators=(",", ":")))
