# AI in Flow

Flow works without AI. If you want help, **Flow Assistant** can build pipelines from a
description, explain errors and answer questions about your workspace. Use a model on
your own computer or a cloud provider with your own key.

## What it can do

### Help inside the editor

- Write or fix SQL from a description
- Check a pipeline before you publish it
- Explain why a step failed and suggest a fix
- Describe what a run did

### Flow Assistant

Open it in the editor, or with the button in the bottom right corner of every other page.
It has 37 tools: 29 only read, 7 make small changes such as saving a draft, and 1 has a
bigger effect. The code is in `backend/revoluzen_flow/ai/tools/`.

Asked to build a pipeline, Flow Assistant first asks where the data comes from and where it goes, offering your real connections, uploaded files and managed tables. A connection you don't have yet can be created in the chat.

One message can hold several steps: "Load orders.csv, keep rows where amount > 100, total the amount by region, and save it as parquet". The answer is a draft. Each step on the draft shows what it does, or asks for what is missing: which file, which rows to keep, which column to sort by. The columns that reach the step are offered. Steps can be changed, added and removed there before the draft is applied. Later messages change it too ("also sort by amount", "remove the filter"). In the Editor, the same works on the pipeline that is open. Nothing is saved until the person presses the button on the draft.

**Without a model**, fixed rules read the common steps (load, filter, remove duplicates, sort, rename, limit, change type, add a column, total, save) and a step whose details were left out ("sort", without a column) is kept and asks for them. Joins, longer logic and looser wording need a model.

Slash commands: `/fix`, `/explain`, `/optimize`, `/test`. Type `/` to see them.

## Use a model on your own computer

Nothing is sent out with this setup.

### 1. Install Ollama

[ollama.com/download](https://ollama.com/download) — one-click installer for macOS, Linux, Windows.

### 2. Pull a recommended model

| Model | Download | Memory | Good for |
|---|---|---|---|
| `qwen2.5:7b` | 4.7 GB | 8 GB | Most computers. 30 to 60 seconds for an answer without a graphics card. |
| `llama3.1:8b` | 4.9 GB | 8 GB | The same |
| `mistral-nemo` | 7.1 GB | 10 GB | Computers with a graphics card |
| `phi-4` | 9.0 GB | 12 GB | Computers with more memory |

Smaller models, such as `qwen2.5:3b`, cannot use tools reliably. `phi3` can only chat. See
[Supported models](supported-models.md).

```bash
ollama pull qwen2.5:7b
```

You can also pull from inside Revoluzen Flow: open **Insights → AI Provider** and click **Pull** next to the recommended model.

### 3. Try it

Ask Flow Assistant: "Give me a quick overview of my workspace."

## Cloud providers

Open **Insights → AI Provider** to configure:

- Anthropic, OpenAI, Google Gemini, Azure OpenAI, Mistral, DeepSeek or Groq
- OpenRouter, which has many models behind one key
- Any service that works like the OpenAI API

### The model check

"Test connection" only shows that the provider answers. After it, and after saving, Flow asks the model five short questions: write a small pipeline, call a tool, say when a file is missing, ignore an instruction hidden in data, and find a fact in a log of 450 lines. The page then names the Flow Assistant features the model is not a good fit for, why, and what to choose instead. A wrong key, a rate limit or a slow answer is shown as "Not fully checked", never as a bad model. The check blocks nothing. It uses a small number of the provider's tokens (`POST /api/ai/config/check`, `backend/revoluzen_flow/ai/model_check.py`).

Your API key is **stored encrypted on this machine**. It is never sent to any service except the provider you chose.

The provider price comparison table on the AI Provider page shows live per-token rates from OpenRouter.

## Business glossary

**Insights → Glossary** (`#glossary`, `/api/glossary`) holds the workspace's own words: a **term** such as *active customer* or a **metric** such as *net revenue*, each with a definition in plain words, the other names people use for it, and optionally the SQL a person wrote for it (a metric's expression, a term's condition), where it lives and who owns it. Adding and changing entries needs developer rank.

When a request to Flow Assistant, or any pipeline draft (the Editor's or Flow Assistant's), uses one of these words or another name for it (spaces, `_` or `-` between the words, and plurals, all count), the matching entries go with the request, and the model is told to use them rather than a meaning of its own, and to say so when one does not fit the data. Only the entries a request mentions are sent, at most ten. Flow Assistant can also look entries up with `lookup_business_terms`. Entries are written by people; no row value is sent.

## Measuring request-to-pipeline accuracy

`python -m revoluzen_flow.eval.intent` scores how often a request in plain words becomes a pipeline that returns the right rows (`backend/revoluzen_flow/eval/intent/`). Each case is a request ("load orders.csv, keep only paid orders, total the amount by customer"), a few small input files, and the rows a correct pipeline returns, worked out by hand. The draft is run on those files in preview mode, nothing is written, and its rows are compared with the expected ones in any order, numbers within a small tolerance, and a computed column found by its values when the request does not name it. Each case reports drafted, valid, ran and correct; **accuracy** is the share that are correct.

- `--drafter rule` scores the rule planner, which needs no model. Every release runs it and stops below a floor (`release.yml`, job `intent-eval`); today it gets 8 of the 10 cases right (it cannot yet sort and keep the top rows, or average by a named column). `test_intent_eval.py` pins which cases it gets right, so a change that alters them fails on every pull request.
- `--drafter live` drafts through the configured provider, the same planner call the Editor and Flow Assistant use. It costs money, so it runs on demand (`intent-eval-live.yml`), and `--record` keeps each draft.
- `--drafter replay --replay FILE` scores recorded drafts again with no model. Recordings committed under `eval/intent/recorded/` are re-scored on every release, which catches a later change that breaks what a model drafted.

## Safety

- **You confirm changes.** Flow Assistant shows what it will do and waits for you.
- **New tools start with a trial.** The first 3 uses of a tool that makes changes only
  show what would happen.
- **Private data is hidden** before a request goes out. See
  [Trust and your data](trust.md#what-is-sent-to-a-cloud-provider).
- **There is a daily limit** of 1,000,000 tokens for a person and 10,000,000 for the
  workspace. See [Performance](performance.md#limits-for-flow-assistant).
- **Every request is recorded.** Open **Insights → Activity**, or **History** in Flow
  Assistant.
- **You can switch off parts of it.** Flow Assistant's tools fall into four roles, each switched on or off per workspace by an admin in **Settings → Flow Assistant roles** (`GET/PUT /api/v1/ai/roles`): **Discover** (read connections, the catalog, pipelines, storage, a step's columns, specs and rule sets; suggest join keys), **Build** (draft and change pipelines, connectors, alert rules and reports), **Test** (validate a draft, test-run it on sample rows, test a connection) and **Operate** (runs, schedules, incidents, health and findings; start or stop a run). All are on by default. A role that is off takes its tools out of Flow Assistant's hands in that workspace, including the quick actions that run, stop or test something, and Flow Assistant is told which roles are off so it says so when asked. Help, the workspace overview, history recall and the user's own role stay available. Roles only narrow what Flow Assistant may do: what it does for a person is still limited by that person's own rank.

## If something goes wrong

| What you see | What to do |
|---|---|
| An answer stops after 5 minutes | The model is too big for your computer. Use `qwen2.5:7b` or a cloud provider. |
| Flow Assistant only greets you | The model is too small. Use `qwen2.5:7b` or larger. |
| "Text only" next to the model | It cannot use tools. Choose another model. |
| "0 tokens" on every answer | Check the API key and its limits on the AI Provider page. |
| `Reached max iterations` | Start a new chat and ask for one thing at a time. |

## Read next

- [Trust and your data](trust.md)
- [Supported models](supported-models.md)
- [Use Flow from another AI app](mcp.md)
