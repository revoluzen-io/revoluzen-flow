# Supported AI models

Flow Assistant works with a model on your own computer or with a cloud provider. This
page helps you choose. To connect a model, see [AI in Flow](ai.md).

A model must be able to **use tools**, because that is how Flow Assistant reads your
pipelines and drafts changes. Many small models cannot do this well. They answer with a
greeting and do nothing.

## On your own computer

Install [Ollama](https://ollama.com/download), then download a model:

| Your computer | Model | Memory | Time for an answer |
|---|---|---|---|
| Laptop without a graphics card | `qwen2.5:7b` | 8 GB | 30 to 60 seconds |
| Graphics card with 12 GB | `qwen2.5:14b` | 16 GB | 1 to 3 seconds |
| Graphics server with 48 GB | `llama3.1:70b-q4` | 32 GB | Under 1 second |

The times are what we usually see. Yours can be different. `llama3.1:8b` and `phi-4`
also work.

Do not use `qwen2.5:1.5b` or `qwen2.5:3b`. They are too small to use tools reliably.

Other Ollama models can work too. After you connect one, Flow asks it five short
questions and tells you which features it is not good enough for.

## In the cloud

You need your own API key. Your questions, and the details that Flow needs to answer
them, are sent to the provider. See
[What is sent](trust.md#what-is-sent-to-a-cloud-provider).

- Anthropic
- OpenAI
- Google Gemini
- Azure OpenAI
- Mistral
- DeepSeek
- Groq
- OpenRouter, which gives you many models with one key
- Any service that works like the OpenAI API

## For developers

`GET /api/trust/supported-models` returns the recommended models as JSON. If you change
this page, also change `_SUPPORTED_MODELS` in `backend/revoluzen_flow/api/trust.py`.

The list of model names that can use tools is in two files, which must stay the same:

- `frontend/src/util/aiModels.ts`
- `backend/revoluzen_flow/planner/ai_client.py`
