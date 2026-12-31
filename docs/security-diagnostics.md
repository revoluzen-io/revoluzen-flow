# Security and diagnostics page

Open **Settings → Security & Diagnostics** to see which protections are on. The page shows
what Flow could check on this server. It never shows passwords or private addresses.

## What each status means

- Verified: the stated, limited check completed, with its check timestamp.
- Configured: configuration was found; enforcement or connectivity was not tested.
- Not checked: no supporting measurement is available.
- Failed: the check could not complete.

Telemetry verification covers reading the consent setting only. It is not a
network-egress test. Unmeasured security controls have no verification timestamp.
The response-generation timestamp is not an audit date.

Connector scores describe manifest validation and declared capabilities, not live
authentication, sink correctness, production readiness or compliance certification.
Evaluation results describe the recorded test run only. Documentation describes
intended behavior and is not proof of enforcement.

No database migration, provider request, connector job or security-setting change
is performed by opening or refreshing this page. Provider resolution retains the
existing local Ollama discovery behavior.
