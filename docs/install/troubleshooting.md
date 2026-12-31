# Install troubleshooting

Find the message you see.

| Message or problem | Go to |
|---|---|
| `The term 'revoluzen' is not recognized` | [Windows cannot find the command](#windows-cannot-find-the-command) |
| `No matching distribution found` | [Python is too old](#python-is-too-old) |
| `externally-managed-environment` | [Python refuses the install](#python-refuses-the-install) |
| `CERTIFICATE_VERIFY_FAILED` | [Company network](#company-network) |
| `Could not find directory of OpenSSL installation` | [Intel Mac](#intel-mac) |
| `pull access denied` or a failed `docker compose pull` | [Docker cannot download the image](#docker-cannot-download-the-image) |
| The browser shows an empty page | [Empty page](#empty-page) |
| The page does not open on port 8001 | [Port in use](#port-in-use) |

If your problem is not here,
[open an issue](https://github.com/revoluzen-io/revoluzen-flow/issues) with the
full message and your system.

## Windows cannot find the command

Flow is installed. Windows cannot find `revoluzen.exe` because Python's
`Scripts` folder is not on your `PATH`. Start Flow through Python instead:

```powershell
py -m revoluzen_flow open
```

If `py` is not available, use `python`. To see where Flow is installed:

```powershell
py -m pip show revoluzen-flow
py -m site --user-base
```

To use the short command, add `<user-base>\Scripts` to your user `PATH`, then
close and open the terminal again.

## Python is too old

Flow needs Python 3.11 or newer. Check with `py --version` on Windows, or
`python3 --version` on macOS and Linux.

## Python refuses the install

Python from Homebrew or Debian does not allow installs for the whole system.
Use a virtual environment:

```bash
python3 -m venv ~/revoluzen-flow-venv
source ~/revoluzen-flow-venv/bin/activate
pip install --upgrade revoluzen-flow
```

## Company network

The full message is
`SSL: CERTIFICATE_VERIFY_FAILED: self-signed certificate in certificate chain`.
Your company's network inspects secure traffic, and Python does not trust its
certificate. This stops every Python install, and also the first Docker build,
because the build runs `pip`.

The right fix is to trust your company's certificate:

1. Ask your IT team for the root certificate file.
2. Run `pip config set global.cert C:\path\to\corp-ca.pem`.
3. Set `REQUESTS_CA_BUNDLE` to the same file.
4. For Docker, add the certificate to the image.

For a quick test only, you can skip the check. This is less safe:

```bash
pip install --trusted-host pypi.org --trusted-host files.pythonhosted.org revoluzen-flow
```

## Intel Mac

`cryptography` 49 and newer has no ready-made package for Intel Macs, so pip
tries to build it. Flow 1.0.1 and newer use the last version that works. For
Flow 1.0.0 or older:

```bash
python3 -m pip install "cryptography<49"
python3 -m pip install --upgrade revoluzen-flow
```

## Docker cannot download the image

The image is not on Docker Hub yet. Build it instead:

```bash
docker compose build
docker compose up -d
```

## Empty page

In a source install, the web app is not built. Build it and start Flow again:

```bash
cd frontend
npm ci
npm run build
```

## Port in use

If another program uses port 8001, `open` takes the next free port. Look for a
line like `port 8001 was in use — using 8003 instead` and open the address it
prints.
