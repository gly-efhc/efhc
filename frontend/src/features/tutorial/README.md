# USER interactive tutorial module

This feature owns its causal route, progress, callout layout, empty-state interpretation, 22 language editions, and read-only presentation preview. No database, API action, wallet connection, payment, account creation, profile edits, or automatic transaction is owned here.

Entry points:
- `index.ts`: mount `TutorialRoot` around the app shell; FAQ launch and sign-in introduction.
- `registration-bridge.ts`: record a server-attested newly registered Global ID after existing authentication succeeds.
- `presentation-bridge.ts`: an optional read-only theme preview flag consumed by the two existing appearance controls.
- `tutorial-route.ts`, `tutorial-state.ts`, `TutorialHost.tsx`: internal controller and view.
- `tutorial-copy.ts`, `tutorial-chapters.ts`, `chapters/*.json`: independent tutorial keys, lazy locale chunks.
- `tutorial.module.css`: scoped speech bubbles, theme tint and tutorial launch row.

The normal application exposes one generic UI overlay-blocked indicator to pause optional guidance during real dialogs. The existing authentication and application operations remain the owners of their workflows. The tutorial never grants privileges. Its Next action only navigates whitelisted internal routes.

The welcome language prompt appears once in the browser session; FAQ replay uses the selected interface language. A direct visit to the existing provider page can still offer a language selector. Failed navigation is retryable and cannot advance saved progress. The comic bubble tracks the actual visual viewport and uses a centered, scrollable fallback when a large target leaves insufficient room; buttons remain accessible. Tutorial-only loading, retry and navigation messages are localized in all 22 editions.
