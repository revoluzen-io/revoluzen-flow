# Security policy

## Report a security problem

**Please do not open a public issue, discussion or pull request.** That would show the
problem to everyone before there is a fix.

Use one of these instead:

1. **GitHub:** open the **Security** tab of this repository and choose **Report a
   vulnerability**. Only you and the maintainers can see it.
2. **Email:** write to info@revoluzen.io and start the subject with
   `[Revoluzen Flow security]`.

Please tell us:

- what the problem is and which part of Flow it is in
- the steps to see it, with a small example if you can
- the version and settings
- what an attacker could do with it

For Revoluzen Flow Enterprise, use the email address and start the subject with
`[Revoluzen Flow Enterprise security]`.

## What happens next

| Step | Our target, in business days |
|---|---|
| We confirm that we have your report | 3 days |
| We tell you what we found | 7 days |
| We tell you when to expect a fix | 14 days |

We agree with you on a date to make the problem public. After the fix is released, we
publish a security advisory on GitHub and thank you by name, unless you do not want that.

## Versions that get fixes

| Version | Fixes |
|---|---|
| The newest 1.x | Yes |
| The 1.x before it | Security fixes, for 6 months after the next minor release |
| Before 1.0 | No |

## How serious is it?

| Level | Examples |
|---|---|
| Critical | Running code from outside, getting past sign-in, losing data without signing in |
| High | Getting more rights than allowed, seeing private data, a script that stays in a page |
| Medium | Seeing limited information, or a problem that needs local access or unusual settings |
| Low | Small problems and ideas for more protection |

## What we do not count

- Problems in other projects that Flow uses. Please report those to them. We update when
  they have a fix.
- Attacks that need physical access to the computer, or that start with the
  administrator's password
- Tricks that need the user to attack themselves
- Results from an automatic scanner without a working example

## More about security

- [Security for a server](docs/security-deployment.md)
- [Protection on your own computer](docs/install/security-hardening.md)
- [Threat model](docs/threat-model.md)
- [Trust and your data](docs/trust.md), including what the AI features send
- [Privacy](PRIVACY.md)
