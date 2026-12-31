# Tests

How to run Flow's tests. To set up the project first, see the
[developer guide](dev-guide.md).

## Backend

Run these in the `backend` folder:

```bash
python -m pytest tests/test_executor.py -q     # one file
python -m pytest -q -k backfill                # tests with "backfill" in the name
python -m pytest -q                            # everything in the default set
```

There are about 400 test files, so the full set takes a while. Run the files for the
part you changed first.

Some tests are left out by default. Choose them with `-m`:

| Marker | What it runs |
|---|---|
| `-m stress` | Many rows and many runs at the same time |
| `-m e2e` | Whole journeys through the API |
| `-m external` | Tests that need a real database or service |

[Contributing](../CONTRIBUTING.md#test-with-real-databases) shows how to start databases
for the external tests.

## Frontend

Run these in the `frontend` folder:

```bash
npm run test                                   # all unit tests
npx vitest run src/__tests__/<file>            # one file
npm run build                                  # checks the types and builds the app
```

The tests that click through the app in a browser use Playwright. See
[their page](../frontend/e2e/README.md).

## Reliability

Three scripts run a pipeline twice, stop one in the middle, and load the same week two
times. [Reliability](RELIABILITY.md#run-the-checks) explains them.

## What runs on GitHub

Every push and pull request runs the backend and frontend tests, a build of the app,
security checks, and database tests with PostgreSQL, MySQL and SQL Server. The files are
in [`.github/workflows`](../.github/workflows).

## Add a test

- Put backend tests in `backend/tests/test_<name>.py`. Shared fixtures are in
  `conftest.py`.
- Put frontend tests in `frontend/src/__tests__/`.
- When you fix a bug, add a test that fails without the fix.
- Do not call a real service. Mark the test `external` if it has to.
