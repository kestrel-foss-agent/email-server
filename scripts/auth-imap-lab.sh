#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
name="overnet-auth-imap-${GITHUB_RUN_ID:-local}-$$"
cleanup() {
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker image rm "$name:login" "$name:mail" >/dev/null 2>&1 || true
}
trap cleanup EXIT
timeout --kill-after=30s 1200s docker build -t "$name:mail" -f lab/inbound-mta/Dockerfile .
timeout --kill-after=30s 900s docker build --build-arg "MAIL_IMAGE=$name:mail" \
  -t "$name:login" -f lab/auth-imap/Dockerfile .
timeout --kill-after=10s 360s docker run --rm --name "$name" --network none \
  --pids-limit 512 --memory 2g --shm-size 256m --cpus 2 "$name:login"
