#!/usr/bin/env bash
# Auto-start the OpenManus chat server (webui.py, port 7860).
# Exact server command found running in this codespace:
#   python webui.py   (working directory: /workspaces/OpenManus)
cd "$(dirname "$0")"
if pgrep -f "python webui.py" >/dev/null 2>&1; then
  echo "OpenManus chat already running (python webui.py)"
  exit 0
fi
if curl -fsS -m 2 http://127.0.0.1:7860/ >/dev/null 2>&1; then
  echo "OpenManus chat already responding on port 7860"
  exit 0
fi
nohup python webui.py > /tmp/openmanus-chat.log 2>&1 &
echo "OpenManus chat started - log: /tmp/openmanus-chat.log"
