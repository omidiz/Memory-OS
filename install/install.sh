#!/bin/sh
# Installs Memory OS for this user on Linux or macOS, without administrator rights:
#   curl -LsSf https://github.com/omidiz/Memory-OS/releases/latest/download/install.sh | sh
# It fetches uv (https://docs.astral.sh/uv/) if it is missing, which brings its own Python.
set -eu

# The release workflow writes the address of its own release here.
from="${MEMORY_OS_FROM:-@RELEASE@}"
wheel="@WHEEL@"

main() {
  if ! command -v uv >/dev/null 2>&1; then
    PATH="$HOME/.local/bin:$PATH"
    command -v uv >/dev/null 2>&1 || curl -LsSf https://astral.sh/uv/install.sh | sh
  fi
  folder=$(mktemp -d)
  trap 'rm -rf "$folder"' EXIT
  for file in "$wheel" constraints.txt; do
    curl -LsSf -o "$folder/$file" "$from/$file"
  done
  # The constraints are the exact versions that were tested.
  uv tool install --force --python 3.13 --constraints "$folder/constraints.txt" "$folder/$wheel"
  "$(uv tool dir --bin)/memory-os" shortcut
  echo
  echo "Memory OS is installed. Open it from the menu of your system."
  echo "The first start downloads the models, about 0.7 GB."
}

main
