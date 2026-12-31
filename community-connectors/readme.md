# Community connectors

This folder is for connectors made by people outside Revoluzen. It is empty for
now, because we cannot accept outside files yet.
[CONTRIBUTING.md](../CONTRIBUTING.md#we-cannot-merge-code-from-outside-yet) explains why.

You do not need this folder to use your own connector. Follow
[Build your own connector](../docs/extend/build-a-connector.md), and it works in your
copy of Flow straight away.

## What you can do today

- **Ask for a connector.**
  [Open a request](https://github.com/revoluzen-io/revoluzen-flow/issues/new/choose)
  and include a link to the API's documentation.
- **Tell us about one you made.** Use the same link and choose the contribution form.
  We will come back to you when we can accept it.

## What a connector needs before we can include it

- It is one JSON file. We do not accept code here.
- It works against a real account, and you say how you tested it.
- It says how to sign in, and how the API returns more than one page.
- It is not a copy of one that Flow already has.

The connectors that come with Flow are in
[`backend/revoluzen_flow/connectors/manifests/`](../backend/revoluzen_flow/connectors/manifests/).
