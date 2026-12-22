# USER interactive tutorial module

This feature owns its causal route, progress, callout layout, empty-state interpretation, 22 language editions, and read-only presentation preview. No database, API action, wallet connection, payment, account creation, profile edits, or automatic transaction is owned here.

Entry points:
- `index.ts`: mount `TutorialRoot` around the app shell; FAQ launch and sign-in introduction.
- `registration-bridge.ts`: record a server-attested newly registered Global ID after existing authentication succeeds.
- `presentation-bridge.ts`: read-only previews for the appearance controls and the active/archive panel tabs.
- `tutorial-route.ts`, `tutorial-state.ts`, `TutorialHost.tsx`: internal controller and view.
- `tutorial-copy.ts`, `tutorial-chapters.ts`, `chapters/*.json`: independent tutorial keys, lazy locale chunks.
- `tutorial.module.css`: scoped speech bubbles, theme tint and tutorial launch row.

The normal application exposes one generic UI overlay-blocked indicator to pause optional guidance during real dialogs. The existing authentication and application operations remain the owners of their workflows. The tutorial never grants privileges. Its Next action only navigates whitelisted internal routes.

Every guide launch begins at the language picker; selecting a language applies the existing app language immediately. A direct visit to the existing provider page can still offer a language selector. Failed navigation is retryable and cannot advance saved progress. The comic bubble tracks the actual visual viewport and uses a centered, scrollable fallback when a large target leaves insufficient room; buttons remain accessible. Tutorial-only loading, retry and navigation messages are localized in all 22 editions.

## OWNER-approved Russian TEST revision (43 steps)

The Russian `tutorial-russian.ts` and `tutorial-russian-copy.json` define a 43-step scenario. All other 21 language catalogues and their legacy 32-step order remain intact until the Russian wording is accepted. The Russian scenario is selected using the actual chosen application language, not a separate language preference. All launches first offer the language picker. Explicit Start begins the manual guide. Tap the tutorial overlay or use Next to advance; Back and Interrupt are explicit controls. No automatic timer; underlying controls never receive the tap. An interrupted Russian tour can resume or restart using versioned, local, Global-ID-specific progress. Appearance and portfolio previews do not save any settings. The Russian gear callout uses 🌐 and ✓ inline, while earlier editions retain their independent explanations. Highlighted controls are inert during guidance. Shop/order steps, the separate globe and save-icon steps (now combined with the gear explanation), the two referral subtabs, the primary-wallet step, the duplicate Withdraw MAX step and rank-place step are omitted. Panel activation and cost are combined, and VIP follows Activ. Finish navigates to Energy. No real transactions or profile edits are performed by the tour; language selection is the only deliberate settings change.

The Russian focus outline uses the target element's computed border radius, including circular avatars and square or rounded outline variants. The username step temporarily displays a disabled, read-only field with the current name and never mounts the username editor. The Global ID target is the label text only, with four pixels of vertical breathing room; the identifier value is not highlighted. The Energy frame is highlighted at its actual outer border, progress from its track through the indicator chips, the FAQ search's whole frame, and History filters. Activ/VIP are without an extra frame. The language picker background is scoped to the tutorial portal: black + 5% accent. These new route/controls and copy changes are scoped to the Russian test edition.
