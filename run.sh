#!/usr/bin/env sh
cd "$(dirname "$0")"
PORT="${PORT:-8791}"
echo "Feedroom running at http://localhost:$PORT"
python3 -m http.server "$PORT" --bind 127.0.0.1
