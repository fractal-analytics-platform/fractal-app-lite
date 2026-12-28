#!/usr/bin/env bash
# Builds the SvelteKit frontend of fractal-app-lite - compiled to plain
# HTML/JS/CSS files that FastAPI serves statically at http://127.0.0.1:<port>/.
#
# Source: src/frontend/
# Output: src/frontend/build/
#
# It is consumed by scripts/build-backend.sh, which copies it into the
# PyInstaller bundle via --add-data. Run this script before build-backend.sh.
#
# Usage:
#   bash scripts/build-frontend.sh
set -euo pipefail

# Absolute path to the repo root - two levels up from this script
# (electron/scripts/../..) - so the script works regardless of which
# directory you call it from. The Python/SvelteKit source lives there, one
# level above the electron/ subfolder this script is part of.
PROJECT_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
# Pinned versions (FRACTAL_WEB_REF).
source "$PROJECT_ROOT/electron/versions.env"

# ---- fractal-web-clone + Frontend -> SvelteKit adapter-static build ----
#
# The SvelteKit frontend imports a component library called fractal-components.
# That library lives in a separate repo (fractal-web on GitHub). Rather than
# publishing it as an npm package, vite.config.js aliases the name
# `fractal-components` directly to the source files inside a local git clone of
# that repo (fractal-web-clone/). Vite's compiler then processes the .svelte
# source files of that library together with our own frontend code.
#
# The pinned version tag is FRACTAL_WEB_REF in versions.env. If you need to
# update the component library, change it there and keep the
# `clone-fractal-web` pixi task in pyproject.toml and the comment in
# vite.config.js in sync. The clone
# is always deleted and re-created, so the new tag is picked up on the next run.

FRACTAL_WEB_CLONE="$PROJECT_ROOT/fractal-web-clone"
if [[ -d "$FRACTAL_WEB_CLONE" ]]; then
  echo "==> fractal-web-clone already present, remove it."
  rm -rf "$FRACTAL_WEB_CLONE"
fi
echo "==> Cloning fractal-web @ $FRACTAL_WEB_REF (fractal-web-clone)..."
# --depth 1 fetches only the single commit at that tag, not the full history.
# This is much faster and uses far less disk space.
git clone --depth 1 --branch "$FRACTAL_WEB_REF" \
  https://github.com/fractal-analytics-platform/fractal-web.git \
  "$FRACTAL_WEB_CLONE"

echo "==> Building fractal-lite frontend..."
cd "$PROJECT_ROOT/src/frontend"
# `npm ci` installs exactly the versions in package-lock.json and errors if
# they don't match package.json - stricter and faster than `npm install`.
npm ci
npm run build

echo "    -> $PROJECT_ROOT/src/frontend/build/"
