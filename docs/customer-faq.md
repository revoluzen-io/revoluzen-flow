# Questions from security and IT teams

Short answers for a review, with links to the details. This page is about the free
edition. For Enterprise, write to info@revoluzen.io.

## Where does our data go?

It stays on the computer where Flow runs, except where you send it: a destination in a
pipeline, an alert, a cloud backup or an AI provider. See
[Trust and your data](trust.md).

## Does it contact Revoluzen?

Not unless you turn on anonymous error reports, which are off. There is no license
check. The app looks for a new version on GitHub and PyPI at most once a day. You can stop
that with `REVOLUZEN_FLOW_AIR_GAPPED=1`. See [Privacy](../PRIVACY.md).

## Does it send data to OpenAI or Anthropic?

Only if you connect one of them. You can use a model on your own computer, or no model.
Before a request, Flow removes fields that look like secrets and hides common kinds of
personal data. No filter is perfect, so use a local model if nothing may leave your
network.

## Who can do what?

The free edition has one account. Roles, project access, approvals, single sign-on and
two-step sign-in are in [Enterprise](editions.md).

## How are passwords protected?

- Saved connection passwords and API keys are encrypted with Fernet (AES-128-CBC with
  HMAC-SHA256). Each install makes its own key.
- Your sign-in password is stored as a bcrypt hash.
- Flow listens on plain HTTP and only on its own computer. If you open it to a network,
  put it behind a proxy with HTTPS. See
  [Security for a server](security-deployment.md).

## What can the AI do on its own?

It can read information about your pipelines and suggest changes. It asks you before it
changes anything. Every request is listed under **Insights → Activity**.

## What does the Steward read?

The Steward looks at your pipelines and their history to find problems, such as two
pipelines that do the same thing. It makes no changes and sends nothing out. See
[Steward](steward/overview.md).

## Is there an audit log?

- Every run is saved with its steps, row counts and the pipeline as it was.
- Pipelines and connections keep a version for each change.
- Deleting, archiving and publishing are written to the server log, on lines that start
  with `AUDIT:`.
- Enterprise has a separate audit log that you can search and export.

## Which certifications do you have?

None. Revoluzen Flow is not certified for SOC 2, ISO 27001, HIPAA or PCI. It runs on
your computers, so your own controls apply. [Security and compliance](compliance.md)
says what Flow gives you to support them.

## How do we report a security problem?

Please do not open a public issue. Follow the [security policy](../SECURITY.md).

## Something else?

Write to **info@revoluzen.io**.
