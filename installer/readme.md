# Installers

The scripts that build Flow's installers. If you only want to install Flow, read
[Install and run](../docs/install/readme.md).

## What we publish

| Package | Built for every release | Published |
|---|---|---|
| Linux `.deb`, `.rpm` and AppImage (64-bit Intel and AMD) | Yes | Yes |
| Windows installer | Yes | No, it is not signed yet |
| macOS package | Yes | No, it is not signed yet |

Windows and macOS block unsigned installers. On those systems, use `pip` or Docker for
now.

## Install scripts

`install.sh` downloads the newest Linux AppImage from the GitHub releases page. It
checks the file against the published checksum and stops if it does not match. It
installs for your user only and needs no administrator rights. It works when the newest
release has Linux files.

`install.ps1` does the same for Windows. It will work when there is a signed installer.
Until then, it tells you which other way to use.

## Build one yourself

Each script builds the frontend, packs Flow with its own copy of Python, and puts the
result in an `output` folder.

**Windows.** You need [Inno Setup 6](https://jrsoftware.org/isinfo.php).

```powershell
cd installer\windows
.\build.ps1
```

`build-portable.ps1` makes one `.exe` that runs without installing.

**macOS**

```bash
cd installer/macos
./build.sh
```

**Linux**

```bash
cd installer/linux
./build-deb.sh
./build-rpm.sh
./build-appimage.sh
```

To sign a package, set `REVOLUZEN_FLOW_WIN_CERT_THUMBPRINT`,
`REVOLUZEN_FLOW_MACOS_SIGN_IDENTITY` or `REVOLUZEN_FLOW_GPG_KEY_ID`. The keys are not in
this repository.

## Three names that look alike

Use the right one when you change a script. With a wrong name the build can still
succeed, but the installed app has no screens or connectors.

| Name | What it is | Where it is used |
|---|---|---|
| `revoluzen_flow` | The Python package | `--collect-all`, `--hidden-import` |
| `revoluzen-flow` | The name on PyPI, and the output folder | `pip install`, `dist/revoluzen-flow/` |
| `revoluzen` | The command | `revoluzen.exe` |

The builds on GitHub check that the connectors, screens and sample data are in the
Windows and macOS packages. Please keep those checks.

## Where the files go

| System | Program | Data | Runs in the background as |
|---|---|---|---|
| Windows | `%PROGRAMFILES%\RevoluzenFlow` | `%LOCALAPPDATA%\RevoluzenFlow\data` | Scheduled Task `RevoluzenFlow` |
| macOS | `/Applications/RevoluzenFlow.app` | `~/Library/Application Support/RevoluzenFlow` | LaunchAgent `com.revoluzen.flow` |
| Linux | `/usr/lib/revoluzen-flow` | `~/.local/share/revoluzen-flow` | systemd user service `revoluzen-flow` |

`revoluzen install-service` uses the same places. Removing the program does not have to
remove your data. The uninstaller asks first.
