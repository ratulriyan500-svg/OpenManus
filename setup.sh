#!/usr/bin/env bash
# OpenManus Codespaces setup — safe to run again and again (idempotent).
# It NEVER writes any API key. You paste your own Gemini key into
# config/config.toml yourself, inside the Codespace only.
set -e

cd "$(dirname "$0")"

echo "==> [1/3] Preparing config/config.toml ..."
mkdir -p config
if [ -f config/config.toml ]; then
  echo "    config/config.toml already exists — leaving it untouched."
elif [ -f config-template.toml ]; then
  cp config-template.toml config/config.toml
  echo "    Created config/config.toml from config-template.toml (Gemini)."
  echo "    >>> Now open config/config.toml and replace YOUR_GEMINI_API_KEY"
  echo "    >>> (2 places) with your own free Gemini API key. <<<"
elif [ -f config/config.example-model-google.toml ]; then
  cp config/config.example-model-google.toml config/config.toml
  echo "    Created config/config.toml from the upstream Google example."
  echo "    >>> Edit it: set your Gemini key, and set model names as needed. <<<"
else
  cp config/config.example.toml config/config.toml
  echo "    Created config/config.toml from config.example.toml — edit it before running."
fi

echo "==> [2/3] Installing Python packages (requirements.txt) ..."
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt

echo "==> [3/3] Installing Playwright Chromium browser ..."
python3 -m playwright install --with-deps chromium || python3 -m playwright install chromium

echo ""
echo "Done! Next steps:"
echo "  1. Make sure your Gemini key is pasted in config/config.toml"
echo "  2. Run:  python main.py"
