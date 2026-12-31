# Browser tests

These tests open Flow in a real browser with Playwright and click through it.

| Test | What it checks |
|---|---|
| `node-configs.spec.ts` | The settings of every step open without an error |
| `functional.spec.ts` | A step runs through the app, the API and the engine, and gives rows |
| `popover-placement.spec.ts` | Menus stay inside a narrow window |

## Run them

Start Flow first. Then, in the `frontend` folder:

```powershell
npm run test:e2e:install     # only the first time, downloads the browser

$env:REVOLUZEN_FLOW_URL = "http://localhost:5174"
$env:REVOLUZEN_FLOW_E2E_EMAIL = "<your email>"
$env:REVOLUZEN_FLOW_E2E_PASSWORD = "<your password>"
npm run test:e2e
```

`npm run test:e2e:ui` shows the browser while the tests run, and `npx playwright show-report`
opens the last report.

The tests sign in once and keep the session in `e2e/.auth/state.json`, which git ignores.

## Check every menu

```powershell
npm run check:popovers
```

This opens every menu on every page in a wide and a narrow window, and fails if one leaves the
window. Run it after you change the top bar, the editor toolbar or a menu. Run the browser
tests once before it, because it uses the same session.

Read the end of its output too. It lists the menus that it could not open, and those were not
checked.

## Add a test

- For a new step, add it to the `NODES` list in `node-configs.spec.ts`.
- To test what a step does, add a case to `functional.spec.ts`.
- Helpers such as `addNode` and `openConfig` are in `helpers.ts`.
