# Trust and your data

This page says where your data goes, what the AI can and cannot do, and where you can
check it in the code. Flow is open source, so you do not have to take our word for it.

## Your data stays with you

- Flow runs on your computer or server. We do not host it and cannot see it.
- Data leaves your computer only when you set that up: a destination in a pipeline, an
  alert, an AI provider or a backup to the cloud.
- Anonymous error reports are off. You can turn them on in **Settings → Privacy**.
  [What a report has](#what-an-error-report-has).
- Saved passwords and keys are encrypted.
  [How passwords are stored](user-guides/connections.md#how-passwords-are-stored)
  explains it.

## AI is optional

Pipelines run without AI. No model decides what happens to your data, unless you add
an AI step to a pipeline yourself.

If you use Flow Assistant, you choose the model:

- **None.** Simple requests are read by fixed rules.
- **On your own computer**, with Ollama. Nothing is sent out.
- **A cloud provider**, with your own API key. Requests go from your computer to that
  provider.

## What is sent to a cloud provider

Before a request goes to a model, Flow:

- removes fields with names such as `password`, `secret` and `token`
- hides email addresses, phone numbers, card numbers and similar values
- limits the size of the request

This lowers the risk, but no filter finds everything. If your data must not leave your
network, use a model on your own computer.

For OpenAI and services that work the same way, Flow also asks the provider not to
store the request. What a provider does with your data is in your contract with that
provider. We cannot promise it for them.

The [AI data rules](ai-boundary-contract.md) list what each tool may send.

## The AI asks before it changes anything

- Flow Assistant shows what it wants to do and waits for you to confirm.
- A pipeline that it writes is a draft. Nothing is saved until you accept it.
- **Insights → Activity** lists every AI request, with the model, the tokens and the
  result. Open one to see its steps.

## Check it in the code

| What | Where |
|---|---|
| Removing private data before a request | [`ai/sanitize.py`](../backend/revoluzen_flow/ai/sanitize.py) |
| What each AI tool may do | [`ai/tools/`](../backend/revoluzen_flow/ai/tools/) |
| The record of AI requests | [`ai/trace_store.py`](../backend/revoluzen_flow/ai/trace_store.py) |
| Encryption of passwords | [`security/encryptor.py`](../backend/revoluzen_flow/security/encryptor.py) |
| Tests that guard these rules | [`tests/architecture/test_invariants.py`](../backend/tests/architecture/test_invariants.py) |

## What an error report has

Flow sends one only if you turned error reports on.

| Field | Example |
|---|---|
| `event_type` | `crash`, `startup` or `shutdown` |
| `revoluzen_flow_version` | `1.0.1` |
| `python_version` | `3.11.7` |
| `os_family` | `Windows`, `Linux` or `Darwin` |
| `feature_flags` | Which optional features are on |
| `exception_type` | The type of error, for a crash |
| `stack_trace` | Where in Flow's own code it happened, for a crash |
| `installation_id` | A random number for your install |

It never has your data, SQL, settings, passwords, API keys, names or AI messages. The code
is in [`telemetry/`](../backend/revoluzen_flow/telemetry/).

## What we do not claim

- AI suggestions can be wrong. That is why you confirm them.
- Hiding private data does not catch every case.
- Text inside your data can try to mislead a model. Flow treats data as data and asks
  you to confirm changes, which lowers the risk but does not remove it.
- A small model on your computer is less capable than a large one in the cloud.

## Read next

- [Privacy](../PRIVACY.md)
- [Security and compliance](compliance.md)
- [Report a security problem](../SECURITY.md)
