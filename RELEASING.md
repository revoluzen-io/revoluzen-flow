# Releasing Revoluzen Flow

This page is for the maintainers. To install Flow, read
[Install and run](docs/install/readme.md).

When a tag such as `v1.2.3` is pushed, GitHub builds and publishes the release with
[`release.yml`](.github/workflows/release.yml).

| What | Where it goes | When |
|---|---|---|
| Python package | [PyPI](https://pypi.org/project/revoluzen-flow/) | If the repository variable `PUBLISH_PYPI` is `true` |
| Docker image | `revoluzen/flow` on Docker Hub | If `PUBLISH_DOCKER` is `true` |
| Release notes and Linux packages | GitHub releases | Always |
| Windows and macOS installers | Only in the workflow run, because they are not signed | Always |

## Make a release

1. Check that `main` is green.
2. Add a section `## [1.2.3] - YYYY-MM-DD` to the [changelog](CHANGELOG.md). It becomes the
   text of the GitHub release.
3. Change the version in `pyproject.toml`. This is the only place to edit it. Then update
   the files that repeat it:

   ```bash
   python scripts/check_version_sync.py --fix
   python scripts/gen_third_party_licenses.py . "Revoluzen Flow" 1.2.3 YYYY-MM-DD backend/requirements.txt
   python scripts/check_version_sync.py --release
   ```

4. Push the tag. It must match `pyproject.toml`.

   ```bash
   git tag v1.2.3
   git push origin v1.2.3
   ```

5. Watch the **Actions** tab. Nothing is published until the package has been built, checked
   and started outside the repository.
6. Install the new version in an empty environment and run `revoluzen selftest`.

## Rules to remember

- **PyPI accepts each version only once.** You cannot replace a bad package. Yank it and
  release the next number.
- **The package must contain the web app.** Run `scripts/stage_frontend.py` before you build
  by hand. Without it, the package installs but shows no page.
- **The PyPI name is `revoluzen-flow`**, not `revoluzen`.

To build and check a package by hand:

```bash
cd frontend && npm ci && npm run build && cd ..
python scripts/stage_frontend.py
python scripts/stage_docs.py
python -m build
python -m pytest backend/tests/test_packaging.py -m slow
```

## Set up publishing

**PyPI** uses a trusted publisher, so there is no token to keep. On PyPI, the publisher must
have exactly these values:

| Field | Value |
|---|---|
| PyPI Project Name | `revoluzen-flow` |
| Owner | `revoluzen-io` |
| Repository name | `revoluzen-flow` |
| Workflow name | `release.yml` |
| Environment name | Leave it empty |

If an upload fails with `invalid-publisher`, compare these values with the ones in the log.

**Docker Hub** needs two repository secrets, `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN`. The
token needs the right to read and write `revoluzen/flow`.

## An urgent fix

1. Make a branch from the last release tag, not from `main`.
2. Add the fix, raise the last number of the version and update the changelog.
3. Tag and push.
4. Bring the fix into `main` too.

## Go back to an older version

- **Docker:** point `latest` to the earlier image.

  ```bash
  docker buildx imagetools create -t revoluzen/flow:latest revoluzen/flow:<earlier version>
  ```

- **PyPI:** yank the bad version on the website and release a new one.

Before each release, also go through the
[release checklist](docs/releases/oss-release-checklist.md).
