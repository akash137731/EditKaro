#!/bin/bash
# EditKaro - Mac launcher. Double-click karo.
cd "$(dirname "$0")"
echo ""
echo "  🎬 EditKaro shuru ho raha hai..."
echo ""
# 1) Python
PY=""
for p in python3 /usr/local/bin/python3 /opt/homebrew/bin/python3 /usr/bin/python3; do
  if command -v "$p" >/dev/null 2>&1 && "$p" -c "import sys; sys.exit(0 if sys.version_info >= (3,8) else 1)" 2>/dev/null; then PY="$p"; break; fi
done
if [ -z "$PY" ]; then
  echo "  Python 3 nahi mila. Ek box aayega 'Install' dabao (Command Line Tools), phir ye file dobara chalao."
  xcode-select --install 2>/dev/null
  read -p "  Enter dabao band karne ke liye..." x; exit 1
fi
echo "  Python: $($PY --version)"
# 2) numpy
if ! "$PY" -c "import numpy" 2>/dev/null; then
  echo "  numpy install ho raha hai..."
  "$PY" -m pip install --user --quiet numpy 2>/dev/null || "$PY" -m pip install --user --quiet --break-system-packages numpy
fi
"$PY" -c "import certifi" 2>/dev/null || "$PY" -m pip install --user --quiet certifi 2>/dev/null
# 3) ffmpeg (portable, is folder ke andar)
chmod +x ffmpeg/bin/ffmpeg ffmpeg/bin/ffprobe 2>/dev/null
xattr -dr com.apple.quarantine ffmpeg 2>/dev/null
if ! command -v ffmpeg >/dev/null 2>&1 && [ ! -x ffmpeg/bin/ffmpeg ]; then
  echo "  ffmpeg download ho raha hai (ek baar, ~80 MB)..."
  mkdir -p ffmpeg/bin
  ARCH=x64; [ "$(uname -m)" = "arm64" ] && ARCH=arm64
  for t in ffmpeg ffprobe; do
    curl -L --fail -o "/tmp/ek_$t.gz" "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.0/$t-darwin-$ARCH.gz" && gunzip -c "/tmp/ek_$t.gz" > "ffmpeg/bin/$t"
  done
  chmod +x ffmpeg/bin/ffmpeg ffmpeg/bin/ffprobe 2>/dev/null
  xattr -dr com.apple.quarantine ffmpeg 2>/dev/null
  if [ ! -x ffmpeg/bin/ffmpeg ]; then
    echo "  ffmpeg download nahi hua. Internet check karo ya 'brew install ffmpeg' chalao."
    read -p "  Enter dabao..." x; exit 1
  fi
fi
echo "  Sab ready! Browser mein khul raha hai: http://localhost:8765"
echo "  (Ye window khuli rehne do. Band karoge to EditKaro band ho jayega.)"
echo ""
"$PY" server.py
read -p "  EditKaro band ho gaya. Enter dabao..." x
