# USER interactive tutorial module

This feature owns its causal route, progress, callout layout, empty-state interpretation, 22 language editions, and read-only presentation preview. No database, API action, wallet connection, payment, account creation, profile edits, or automatic transaction is owned here.

Entry points:
- `index.ts`: mount `TutorialRoot` around the app shell; FAQ launch and sign-in introduction.
- `registration-bridge.ts`: record a server-attested registration or first Mini App entry after bot account creation, once existing authentication succeeds.
- `presentation-bridge.ts`: read-only previews for the appearance controls and the active/archive panel tabs.
- `tutorial-russian.ts`: OWNER-approved shared 44-step route and local progress; `TutorialHost.tsx`: controller and view.
- `tutorial-state.ts`, `tutorial-route.ts`: legacy registration/resume compatibility and sign-in boundary.
- `tutorial-russian-copy.json`: immutable Russian content approved 23.12.2026 02:46:42 Kyiv.
- `guided-copy.ts`, `guided-copy/*.json`: independent lazy 44-step language editions (21 translated dictionaries + Russian original).
- `tutorial-copy.ts`: localized launch, sign-in, Next, Skip, loading and retry labels. Legacy `tutorial-chapters.ts` and `chapters/*.json` retained for compatibility history; not loaded by the active guide.
- `tutorial.module.css`: scoped speech bubbles, theme tint and tutorial launch row.

The normal application exposes one generic UI overlay-blocked indicator to pause optional guidance during real dialogs. The existing authentication and application operations remain the owners of their workflows. The tutorial never grants privileges. Its Next action only navigates whitelisted internal routes.

Every guide launch begins at the language picker; selecting a language applies the existing app language immediately. A direct visit to the existing provider page can still offer a language selector. Failed navigation is retryable and cannot advance saved progress. The comic bubble tracks the actual visual viewport and uses a centered, scrollable fallback when a large target leaves insufficient room; buttons remain accessible. Tutorial-only loading, retry and navigation messages are localized in all 22 editions.

## OWNER-approved Russian canon and all 22 adaptive editions (44 steps)

All signed-in, manual and ownerless pre-auth guides use the same 44-step route and read-only presentation. The effective app language selects one independent dictionary, including separate pt-PT/pt-BR and the byte-identical Russian canon. Choosing a language immediately applies it to the app. The selected locale is loaded lazily; Start/advance are unavailable until its copy is loaded, and failed loading offers retry in that locale instead of silently translating via Russian. Sign-in introduction stays separate and uses the existing sign-in and provider flow.

Explicit Start begins the guide; tap or Next advances, Back and Interrupt are explicit, and there is no automatic timer. Previous local progress is isolated by Global ID. The historical versioned key remains compatible with the accepted Russian guide; old active short-tour steps are mapped to their nearest canonical step rather than executing removed routes. Existing completed registrations do not receive a new automatic launch. A first anonymous browser visit or unauthenticated Telegram visit after an auth error may start the full guide from Energy without creating an auth session, Global ID, wallet or account; a cached display owner or pending authentication does not trigger guest onboarding. Guest completion/skip stays in its existing browser-only marker and cannot consume a signed account's registration progress. The FAQ can always replay, including before authorization, without redirecting a direct FAQ or provider/login entry into the automatic tour.

The route and callout contours follow the actual running app; all underlying controls are inert, including account editing and financial actions. Gear preview, username field preview, Global ID/Activ/VIP presentation flags, and portfolio tab preview never save settings or grant entitlement. Social sharing and transaction-history explanations use distinct contours, progress highlights only the progress track, and welcome and finish have the same 8px surrounding blur. The bubble follows the selected theme (black +5%, cold-white description, theme heading/number). Finish returns to Energy. Shop/order and duplicate steps remain omitted. Language selection is the only deliberate preference change.

Owner review: Russian canon accepted; all 21 translations prepared for the same scenario. This is a source candidate, not a claim of TEST publication or multilingual acceptance. Complete functional qualification only under the OWNER-approved workflow.
