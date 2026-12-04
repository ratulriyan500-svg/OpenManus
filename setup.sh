#!/usr/bin/env bash
# OpenManus Codespaces setup — safe to run again and again (idempotent).
# It NEVER writes any API key. You paste your own Gemini key into
# config/config.toml yourself, inside the Codespace only.
set -e

cd "$(dirname "$0")"

echo "==> [1/4] Preparing config/config.toml ..."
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

echo "==> [2/4] Installing Python packages (requirements.txt) ..."
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt

echo "==> [3/4] Installing Playwright Chromium browser ..."
python3 -m playwright install --with-deps chromium || python3 -m playwright install chromium

echo "==> [4/4] Browser-Use fixes (PyPI mirror for uv + Chromium system libraries) ..."
# The app starts its browser tool with `uvx browser-use`, and pypi.org
# times out from inside Codespaces. Point uv at a mirror via its config
# file (the app spawns uvx with a filtered environment, so an env var
# is not enough — the config file is what works).
mkdir -p ~/.config/uv
printf 'index-url = "https://pypi.tuna.tsinghua.edu.cn/simple"\n' > ~/.config/uv/uv.toml
echo "    Wrote ~/.config/uv/uv.toml (Tsinghua PyPI mirror)."
# Chromium needs these system libraries or it exits at startup.
sudo apt-get install -y libdbus-1-3 libatomic1 || true
# Warm the uv cache so the first app start does not stall on downloads.
uvx browser-use --version || true
# App icons for the chat page (installable PWA) — generated from the
# official logo in assets/logo.jpg; only rebuilds when missing.
if [ ! -f icons/icon-512.png ]; then
  python3 make_icons.py || true
fi

echo ""
echo "Done! Next steps:"
echo "  1. Make sure your Gemini key is pasted in config/config.toml"
echo "  2. Terminal use:  python main.py"
echo "  3. Chat page (no terminal):  python webui.py  -> open the port 7860 link"
echo "     (the chat page also auto-starts whenever this Codespace starts)"
