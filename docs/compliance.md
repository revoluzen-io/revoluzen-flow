# Security and compliance

A summary for security, compliance and purchasing teams. You can check most answers in
a running copy of Flow or in the source code.

## Data

| Question | Answer | How to check |
|---|---|---|
| Where is our data? | On the computer where Flow runs | Look in the data folder |
| Does it leave that computer? | Only where you send it | `GET /api/trust/posture` |
| Which AI provider is used? | The one you choose, or none | `GET /api/trust/posture` |
| Are error reports sent? | Not unless you turn them on | `GET /api/trust/posture` |

## Sign-in and control

| Feature | Free | Enterprise |
|---|---|---|
| Accounts | One | Many |
| Two-step sign-in | No | Yes |
| Single sign-on | No | Yes |
| Roles | No | Yes |
| Approval before production | No | Yes |
| Record of actions | In the server log | Audit log with search and export |

## Encryption

| What | How | Where in the code |
|---|---|---|
| Saved passwords and API keys | Fernet (AES-128-CBC with HMAC-SHA256) | `backend/revoluzen_flow/security/encryptor.py` |
| The key for them | A file that only its owner may read | `secret.key` in the data folder, or `REVOLUZEN_FLOW_MASTER_KEY_FILE` |
| Your sign-in password | bcrypt hash | `backend/revoluzen_flow/auth/models.py` |
| Pipeline versions | SHA-256 fingerprint, checked when you go back to a version | `workflow_versions.content_hash` |
| Network traffic | Your proxy adds HTTPS. Flow itself uses plain HTTP. | [Security for a server](security-deployment.md) |

Flow does not encrypt its database file or your data files. Use disk encryption if you
need that.

## Network

| Setting | Default | Change it with |
|---|---|---|
| Who can open Flow | Only the computer it runs on | `REVOLUZEN_FLOW_ALLOW_LAN` |
| Other websites that may call the API | None | `REVOLUZEN_FLOW_CORS_ORIGINS` |
| Proxies that Flow trusts | None | `REVOLUZEN_FLOW_TRUSTED_PROXIES` |

## What we do not claim

- Flow has no SOC 2, ISO 27001, HIPAA or PCI certification.
- Using Flow does not make you compliant. It gives you records and controls that you
  can use in your own program.
- We cannot promise what a cloud AI provider does with your data. That is in your
  contract with the provider.

## Documents for your review

- [Trust and your data](trust.md)
- [Privacy](../PRIVACY.md)
- [Security policy](../SECURITY.md)
- [Threat model](threat-model.md)
- [AI data rules](ai-boundary-contract.md)
- [Licenses of the software we use](../THIRD_PARTY_LICENSES.md)
