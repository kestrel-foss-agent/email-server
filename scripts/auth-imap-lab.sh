#!/usr/bin/env bash
set -euo pipefail
mode=${1:-check}
state="$PWD/mail-container"
cd "$(dirname "$0")/.."
name="overnet-auth-imap-${GITHUB_RUN_ID:-local}-$$"
cleanup() {
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker image rm "$name:login" "$name:mail" >/dev/null 2>&1 || true
}
case "$mode" in
  check|serve) ;;
  stop)
    read -r name < "$state"
    [[ $name == overnet-auth-imap-* ]]
    [[ $(docker inspect --format '{{ index .Config.Labels "org.overnet.mail-lab.state" }}' "$name") == "$state" ]]
    docker rm -f "$name" >/dev/null
    docker image rm "$name:login" "$name:mail" >/dev/null
    rm "$state"
    exit 0 ;;
  *) echo 'Usage: auth-imap-lab.sh [check|serve|stop]' >&2; exit 2 ;;
esac
source scripts/postfix-adapter-dir.sh
source scripts/dovecot-adapter-dir.sh
trap cleanup EXIT
timeout --kill-after=30s 1200s docker build --build-context "postfix_adapter=$adapter_dir" --build-context "dovecot_adapter=$dovecot_adapter_dir" -t "$name:mail" -f lab/inbound-mta/Dockerfile .
timeout --kill-after=30s 900s docker build --build-arg "MAIL_IMAGE=$name:mail" \
  -t "$name:login" -f lab/auth-imap/Dockerfile .
limits=(--name "$name" --network none --pids-limit 512 --memory 2g --shm-size 256m --cpus 2)
if [[ $mode == serve ]]; then
  docker run -d --label "org.overnet.mail-lab.state=$state" "${limits[@]}" "$name:login" serve >/dev/null
  if ! docker exec "$name" timeout 90 sh -c 'until test -e /lab/mail-auth/ready; do sleep .2; done'; then
    docker logs "$name" >&2
    exit 1
  fi
  echo "$name" > "$state"
  trap - EXIT
else
  timeout --kill-after=10s 360s docker run --rm "${limits[@]}" "$name:login"
fi
