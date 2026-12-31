# Developer guide

How to run Flow from its source code, and where things are.

## Set up

You need Python 3.11 or newer and Node.js 20 or newer.

```bash
git clone https://github.com/revoluzen-io/revoluzen-flow.git
cd revoluzen-flow

python -m venv .venv
. .venv/bin/activate              # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

cd frontend
npm ci
cd ..
```

## Run it while you work

**Windows:** run `.\start.ps1` in the main folder. It starts the backend and the
frontend on free ports and prints the address. `.\stop.ps1` stops them.

**macOS and Linux:** use two terminals.

```bash
python -m revoluzen_flow serve     # terminal 1
cd frontend && npm run dev         # terminal 2, prints the address to open
```

To see the API documentation at `/docs`, set `REVOLUZEN_FLOW_ENABLE_API_DOCS=1` before
you start the backend.

## Where things are

| Folder | What is in it |
|---|---|
| `backend/revoluzen_flow/api/` | The REST API |
| `backend/revoluzen_flow/ir/` | How a pipeline is described, saved and checked |
| `backend/revoluzen_flow/engine/` | Runs pipelines |
| `backend/revoluzen_flow/nodes/` | The steps |
| `backend/revoluzen_flow/connectors/` | Connectors, with their manifests |
| `backend/revoluzen_flow/connections/` | Saved connections and the tests for them |
| `backend/revoluzen_flow/scheduling/` | Schedules and triggers |
| `backend/revoluzen_flow/storage/` | Flow's own database and backups |
| `backend/revoluzen_flow/ai/` | Flow Assistant |
| `backend/revoluzen_flow/steward/` | Steward |
| `backend/tests/` | Backend tests |
| `frontend/src/components/` | The screens |
| `frontend/src/stores/` | The state of the editor |
| `docs/` | These pages. The app also shows many of them under **Help**. |

## What happens in a run

1. Flow checks the pipeline: every step has its settings, and there are no loops.
2. It opens a DuckDB database in memory.
3. It puts the steps in order and runs them. Each one gets the rows of the steps before
   it.
4. It saves the status, row counts and sample rows of each step.

The code is in `backend/revoluzen_flow/engine/executor.py`. [Architecture](architecture.md)
has more.

## Add something

- [Build a step](extend/build-a-node.md)
- [Build a connector](extend/build-a-connector.md)

## Before you share a change

- Run the [tests](testing.md) for the part you changed.
- In `backend`, run `ruff check .`
- In `frontend`, run `npm run build`. It also checks the types.
- If you changed a page in `docs/`, run `python scripts/stage_docs.py`, so that the app
  shows the new text.

[Contributing](../CONTRIBUTING.md) says what we can accept at the moment.
