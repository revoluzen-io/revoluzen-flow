<!--
We cannot merge code from outside yet, because the contributor agreement is still a
draft. See CONTRIBUTING.md.
-->

## Which connector?

## How does it sign in?

<!-- OAuth 2.0, API key, user name and password, token, or nothing. -->

## What can it read or write?

| Stream | What it has | Column for new rows |
|---|---|---|
|  |  |  |

## How did you test it with the real system?

<!-- Which account you used, without passwords, and what you read. -->

## Checklist

- [ ] The manifest is valid JSON, and Flow lists the connector after a restart
- [ ] At least one stream gives rows in a pipeline
- [ ] It reads more than one page, if the API has pages
- [ ] A wrong key shows a clear error
- [ ] The rate limit of the API is in the manifest
