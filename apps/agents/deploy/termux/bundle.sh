#!/usr/bin/env sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
REPO_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/../../../.." && pwd)
OUTPUT=${1:-"$SCRIPT_DIR/agentfridge-termux-bundle.tar.gz"}

case "$OUTPUT" in
  /*) ;;
  *) OUTPUT="$(pwd)/$OUTPUT" ;;
esac

STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT HUP INT TERM
ROOT="$STAGE/agentfridge-termux-bundle"
mkdir -p "$ROOT/packages"

cp -R "$SCRIPT_DIR/night_local" "$ROOT/night_local"
cp "$SCRIPT_DIR/install.sh" "$ROOT/install.sh"
cp "$SCRIPT_DIR/README.md" "$ROOT/README.md"
cp "$SCRIPT_DIR/pyproject.toml" "$ROOT/pyproject.toml"
cp -R "$REPO_ROOT/packages/bridge-contracts" "$ROOT/packages/bridge-contracts"

# bundle 内 bridge-contracts 与 pyproject 位于同一根目录，调整 uv 的只读 path 源。
sed -i 's#../../../../packages/bridge-contracts#packages/bridge-contracts#' "$ROOT/pyproject.toml"
find "$ROOT" -type d -name __pycache__ -prune -exec rm -rf {} +
find "$ROOT" -type d \( -name .pytest_cache -o -name .ruff_cache -o -name .mypy_cache \) \
  -prune -exec rm -rf {} +
find "$ROOT" -type f \( -name '*.pyc' -o -name '*.pyo' \) -delete

mkdir -p "$(dirname -- "$OUTPUT")"
tar -czf "$OUTPUT" -C "$STAGE" agentfridge-termux-bundle
printf '已生成 %s\n' "$OUTPUT"
