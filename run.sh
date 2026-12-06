#!/usr/bin/env sh
cd "$(dirname "$0")"
while true; do
  [ -d .git ] && git fetch -q origin main && git reset -q --hard origin/main
  python3 -u serve.py
  [ -f .restart ] || break
  rm -f .restart
done
