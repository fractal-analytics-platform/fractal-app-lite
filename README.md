# Fractal Lite

> [!WARNING]
> This project is a proof of concept (POC). It is experimental, unstable, and not intended for production use.

This project contains two main components:
- fractal-lite: A minimalistic implementation of fractal core concepts (datasets, collection, tasks, workflows, projects, history) without need of a database.
- A desktop app that serves a Svelte frontend from a FastAPI backend. It is packaged in two ways, and the major version tells them apart:

| Version | Packaging | Release assets | Status report |
| --- | --- | --- | --- |
| `v2.x.y` | Single-file executable built with PyInstaller, using a pywebview window | [v2 releases](https://github.com/fractal-analytics-platform/fractal-app-lite/releases?q=v2&expanded=true) | [docs/v2-status.md](docs/v2-status.md) |
| `v3.x.y` | Electron app with an installer (AppImage on Linux) | [v3 releases](https://github.com/fractal-analytics-platform/fractal-app-lite/releases?q=v3&expanded=true) | [docs/v3-status.md](docs/v3-status.md) |

The app can also run directly from the source tree, without packaging anything (`v1`): see
[Run from source without Electron](#run-from-source-without-electron-v1).

The next two sections cover the `v2` executable. For the Electron app, see the `v3` status report for install
instructions, and [electron/documentation.md](electron/documentation.md) for how it is built and packaged.

## Get the executable (v2)

Fractal Lite v2 is distributed as a single-file executable. You can either download
a pre-built one or build it yourself.

### Option 1: download a release

Pre-built executables for every `v2.x.y` release are available on the
[Releases page](https://github.com/fractal-analytics-platform/fractal-app-lite/releases?q=v2&expanded=true).
Download the asset matching your OS:

| OS | Asset |
| --- | --- |
| Linux (x86_64, Ubuntu 22.04 or newer) | `v2.x.y-fractal-ubuntu-22.04` |
| Windows (x86_64) | `v2.x.y-fractal-windows-2025.exe` |
| macOS, Apple Silicon (M1 or newer) | `v2.x.y-fractal-macos-26` |
| macOS, Intel, macOS 15 | `v2.x.y-fractal-macos-15-intel` |
| macOS, Intel, macOS 26 or newer | `v2.x.y-fractal-macos-26-intel` |

### Option 2: build it locally

The build produces an executable for the OS (and CPU architecture) you run it on.

**Requirements**

- [pixi](https://pixi.sh/latest/#installation)
- Node.js 18+ and npm
- git

**Steps**

From the root of the cloned repository run (on Windows, use PowerShell or Git Bash):

```bash
# 1. Vendor the fractal-web component library
pixi run clone-fractal-web
cd fractal-web-clone/components
npm install --omit=peer
cd ../..

# 2. Build the frontend
pixi run build-frontend

# 3. Build the executable
pixi run build-executable
```

The executable is written to the `dist` folder:

- Linux and macOS: `dist/fractal`
- Windows: `dist\fractal.exe`

## How to run the executable (v2)

In the commands below, replace `<executable>` with the name of the file you
downloaded (e.g. `v2.x.y-fractal-ubuntu-22.04`) or with the path of the one you
built (e.g. `dist/fractal`).

### Linux

Make the file executable, then launch it:

```bash
chmod +x <executable>
./<executable>
```

### macOS

The executable is not signed, so Gatekeeper blocks it the first time. Make it
executable and remove the quarantine attribute, then launch it from a terminal:

```bash
chmod +x <executable>
xattr -cr <executable>
./<executable>
```

The `xattr` step is only needed for downloaded files.

### Windows

Double-click the `.exe` file, or launch it from a terminal:

```powershell
.\<executable>
```

The executable is not signed, so SmartScreen may show a warning the first time.
Click **More info**, then **Run anyway**. A console window with the app logs opens
next to the app window. Keep it open while you use the app.

### Open a saved project

To open a previously saved project, pass its path with `--open`:

```bash
./<executable> --open demo.flp
```

## Development

Run the `pixi` commands from the repo root, and the `npm` commands from the `electron/` folder.

### Electron app (v3)

```bash
npm install
npm run build-components   # build frontend + Python backend (needed at least once)
npm run dev
```

`npm run dev` compiles the TypeScript with hot-reload and launches Electron directly
from the source tree.

To rebuild only one part (the backend build bakes the frontend into the PyInstaller bundle, so after a frontend change you need both):

```bash
npm run build-frontend   # rebuild only the SvelteKit frontend (scripts/build-frontend.sh)
npm run build-backend    # rebuild only the Python binary (scripts/build-backend.sh)
```

Other useful commands:

```bash
npm run typecheck        # type-check the main process TypeScript (no output = clean)
npm run build            # compile TypeScript only → out/
```

To build the installer for your OS into `electron/dist-electron/`, run `npm run full-build`.

### Run from source without Electron (v1)

The app can also run directly from the source tree via [pixi](https://pixi.sh/latest/#installation), with no Electron
and nothing to package. This also needs Node.js and npm, to build the frontend. Run these commands from the repo root
(not `electron/`).

Run these two steps once after cloning:

```bash
# 1. Vendor the fractal-web component library
pixi run clone-fractal-web
(cd fractal-web-clone/components && npm install --omit=peer)

# 2. Build the frontend
pixi run build-frontend
```

Then launch the app in its own desktop window (via pywebview):

```bash
pixi run app
pixi run app --open demo.flp   # open a previously saved project
```

The `app` task lives in the optional `gui` environment, and pixi picks that environment automatically, so there is no need to add `-e gui`. The first run takes a while, because pixi installs pywebview (plus Qt on Linux). The Electron app does not use any of this.

Or run the API server only, which serves the built frontend at <http://127.0.0.1:8765>:

```bash
pixi run serve
```

### Tests

```bash
pixi run -e dev test           # full test suite
pixi run -e dev test-fast      # skip slow e2e tests
```

### Linting

```bash
pixi run -e dev lint
```

## Releasing a new version

Pushing a version tag builds the app on Linux, Windows and macOS (Intel and Apple Silicon) and publishes it as a
GitHub Release. The major version in the tag selects what gets built:

| Tag | Workflow | Builds |
| --- | --- | --- |
| `v2.x.y` | [`release-v2.yml`](.github/workflows/release-v2.yml) | PyInstaller single-file executables |
| `v3.x.y` | [`release-v3.yml`](.github/workflows/release-v3.yml) | Electron apps (`.AppImage`, `.exe`, `.dmg`) |

For example, to make an Electron release:

```bash
git tag v3.x.y
git push origin v3.x.y
```

Pre-release tags such as `v2.x.ya0` or `v3.x.yrc1` trigger the same workflows.

The v3 workflow can also be started manually from the **Actions** tab. When run from a branch, it creates no release and
uploads the builds as workflow artifacts, kept for 7 days. It signs and notarizes the macOS app, which requires the
secrets described in [docs/macos-signing.md](docs/macos-signing.md).

## License

BSD 3-Clause — see [LICENSE](LICENSE).
