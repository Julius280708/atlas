#!/bin/zsh
# Install ATLAS.app into /Applications (builds it first if needed).
set -euo pipefail
ROOT=${0:A:h:h}
[[ -d $ROOT/build/ATLAS.app ]] || $ROOT/scripts/build_app.sh
if pgrep -xq ATLAS; then
  echo "Quit ATLAS before installing." >&2
  exit 1
fi
rm -rf /Applications/ATLAS.app
cp -R $ROOT/build/ATLAS.app /Applications/ATLAS.app
echo "✓ Installed /Applications/ATLAS.app"
command -v ollama >/dev/null || echo "Note: Ollama is not installed — https://ollama.com"
ollama list 2>/dev/null | grep -q "qwen3.5:9b" || echo "Note: run 'ollama pull qwen3.5:9b' (6.6 GB)"
ollama list 2>/dev/null | grep -q "qwen3-embedding" || echo "Note: run 'ollama pull qwen3-embedding:0.6b' (0.6 GB)"
