#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is required." >&2
  exit 1
fi

if ! command -v stockfish >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1; then
    echo "Installing Stockfish..."
    sudo apt-get update
    sudo apt-get install -y stockfish
  else
    echo "Stockfish was not found. Install an appropriate Stockfish build and ensure it is on PATH." >&2
  fi
fi

python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

echo
echo "Installation complete."
echo "Launch with: source .venv/bin/activate && python main.py"
