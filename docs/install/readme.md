# Install and run Revoluzen Flow

Flow is a server with a web app. You install it on your own computer or server
and open it in a browser.

| Your situation | Use |
|---|---|
| You have Python 3.11 or newer | [pip](#install-with-pip) |
| You have Docker, or want the same steps on every system | [Docker Compose](#install-with-docker-compose) |
| You want to change the code | [From source](#install-from-source) |

If a step fails, see [Install troubleshooting](troubleshooting.md).

## Install with pip

Check your Python version first. An older Python fails with
`No matching distribution found`.

**Windows**

```powershell
py --version
py -m pip install --upgrade revoluzen-flow
py -m revoluzen_flow open
```

**macOS and Linux**

```bash
python3 --version
python3 -m pip install --upgrade revoluzen-flow
python3 -m revoluzen_flow open
```

Your browser opens on the page where you create your account. The install also
creates a shorter command, `revoluzen open`. If your terminal cannot find it,
use the commands above. They always work.

## Install with Docker Compose

```bash
git clone https://github.com/revoluzen-io/revoluzen-flow.git
cd revoluzen-flow
docker compose up -d
```

The first start builds the image on your computer, which takes about 3 to 5
minutes. The image is not on Docker Hub yet, so `docker compose pull` fails.

Open <http://localhost:8001>. To create the first account you need a one-time
setup token, which the server prints when it starts:

```bash
docker compose logs flow
```

Look for `FIRST RUN` in the output and paste the token into the **Setup token**
field.

The defaults work without any settings. To change them, copy `.env.example` to
`.env` before you start.

**With a local AI model.** This also starts Ollama:

```bash
docker compose --profile ai up -d
```

**Upgrade:**

```bash
git pull
docker compose build
docker compose up -d
```

### One container without Compose

Build the image first. `docker run` cannot download it.

```bash
docker build -t revoluzen/flow .
docker run -d --name revoluzen-flow \
  -p 8001:8001 \
  -v revoluzen_flow_data:/data \
  -e REVOLUZEN_FLOW_DATA_DIR=/data \
  revoluzen/flow
```

## Install from source

You need Python 3.11 or newer and Node 20 or newer. Run every command inside
the cloned folder.

**macOS and Linux**

```bash
git clone https://github.com/revoluzen-io/revoluzen-flow.git
cd revoluzen-flow

# Build the web app
cd frontend && npm ci && npm run build && cd ..

# Install and start
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
python -m revoluzen_flow open
```

**Windows PowerShell**

```powershell
git clone https://github.com/revoluzen-io/revoluzen-flow.git
cd revoluzen-flow

# Build the web app
cd frontend
npm ci
npm run build
cd ..

# Install and start
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
python -m revoluzen_flow open
```

If Windows blocks `Activate.ps1`, call the programs directly:
`.\.venv\Scripts\pip.exe install -e .` and then
`.\.venv\Scripts\python.exe -m revoluzen_flow open`.

If you skip the web app build, the API works but the page in the browser is
empty. Flow prints `no frontend build found` at the start when this happens.

## Packages that are not published yet

- **Linux packages** (`.deb`, `.rpm`, AppImage) and the one-line install script
  `installer/install.sh`. The script downloads from GitHub Releases, and no
  release has packages attached yet.
- **Windows and macOS installers.** They build and work, but they are not
  signed, so Windows and macOS would warn against them or block them. We will
  publish them when signing is in place.

You can build any of these yourself. See
[installer/readme.md](https://github.com/revoluzen-io/revoluzen-flow/blob/main/installer/readme.md).

## Start, port and health check

```bash
python -m revoluzen_flow open               # start and open the browser
python -m revoluzen_flow serve              # start only, on 127.0.0.1:8001
python -m revoluzen_flow serve --port 9000  # choose the port
```

If port 8001 is in use, `open` takes the next free port and prints the address.

On a computer without a screen, in WSL2, in a container or over SSH, `open`
does not start a browser. It prints the address for you to open. You can force
this with `--no-open`.

To check that the server is up: `curl http://localhost:8001/api/health`

## Run in the background

`open` and `serve` stop when you close the terminal. To keep Flow running after
you sign out or restart, register it as a service:

```bash
python -m revoluzen_flow install-service     # register and start
python -m revoluzen_flow service-status      # is it running?
python -m revoluzen_flow uninstall-service   # remove it, keep the data
```

| System | What it uses | Good to know |
|---|---|---|
| Windows | Scheduled Task at sign-in | If you see `REGISTER_FAIL: Access is denied`, run PowerShell as Administrator. |
| macOS | launchd LaunchAgent | Starts at sign-in and restarts by itself. |
| Linux | systemd user unit | Run `loginctl enable-linger $USER` to keep it running after you sign out. |

With Docker Compose you do not need this. The container already runs in the
background and restarts by itself. More choices are in
[Run as a service](../run-as-service.md).

## Reach Flow from another computer

Flow listens on `127.0.0.1` only, so nobody else on your network can reach it.
To open it from another machine, set `REVOLUZEN_FLOW_ALLOW_LAN=1` or pass
`--host 0.0.0.0`. Read [Security hardening](security-hardening.md) first.

The free edition has one account for each install. Team installs are part of
[Flow Enterprise](https://github.com/revoluzen-io/revoluzen-flow/blob/main/edition-matrix.md).

## Create the first account without a browser

For an automated install, set `REVOLUZEN_FLOW_BOOTSTRAP_ADMIN=1`. Flow then
creates `admin@revoluzen.local` with a random password. With Docker, read it
like this, sign in and change it:

```bash
docker compose exec flow cat /data/INITIAL_ADMIN_PASSWORD.txt
```

## Run in the cloud

Flow runs on any platform that takes a Docker image. The settings files are in
the main folder of the repository.

| Platform | File | How to start |
|---|---|---|
| Fly.io | `fly.toml` | `fly launch --copy-config` |
| Render | `render.yaml` | New, Blueprint, connect this repository |
| Railway | `railway.toml` | New, Deploy from GitHub repo |

**Keep the `/data` volume.** Most cloud platforms delete the container's files
at each restart. These files put `/data` on a permanent volume, so your
pipelines and settings stay.

For backups, upgrades and server sizes, see [Deployment](../deployment.md).

## Uninstall

```bash
python -m revoluzen_flow uninstall-service   # only if you registered the service
pip uninstall revoluzen-flow                 # or: docker compose down
```

Your data stays on the disk: pipelines, run history and saved passwords. If you
install again, you continue where you stopped. To find and delete the data too,
follow [Uninstall in the operations guide](../sop/user-operations.md#sop-u8--uninstall).
