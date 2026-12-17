#!/bin/sh
# Use the reviewed immutable Dockerfile.receipts image for Python, joserfc, CA data and tzdata.
set -eu
umask 077
image=REPLACE_WITH_APPROVED_IMAGE_CONFIG_DIGEST
root=/volume1/Tabula_Rasa_Postgres/config/release-trigger
case "$image" in
  sha256:*) ;;
  *) echo 'Configure the reviewed image digest first.' >&2; exit 2 ;;
esac
[ "$#" -eq 1 ] || exit 2
mode=$1
case "$mode" in
  diagnose|release) ;;
  *) exit 2 ;;
esac

set -- --rm --pull=never --network bridge --cap-drop ALL \
  --security-opt no-new-privileges=true --read-only --memory 128m \
  --user "$(id -u):$(id -g)" --workdir /trigger \
  --mount "type=bind,src=$root/nas_release_trigger.py,dst=/trigger/scripts/nas_release_trigger.py,readonly" \
  --mount "type=bind,src=$root/operational_heartbeat.py,dst=/trigger/scripts/operational_heartbeat.py,readonly" \
  --mount "type=bind,src=$root/app.json,dst=/private/app.json,readonly" \
  --mount "type=bind,src=$root/app.pem,dst=/private/app.pem,readonly"
if [ "$mode" = release ] && [ -f "$root/dispatch.heartbeat" ]; then
  set -- "$@" --mount "type=bind,src=$root/dispatch.heartbeat,dst=/dispatch.heartbeat,readonly"
  heartbeat=--heartbeat-file=/dispatch.heartbeat
else
  heartbeat=
fi
exec /usr/local/bin/docker run "$@" --entrypoint python3 "$image" \
  -B -m scripts.nas_release_trigger "$mode" --config-dir /private ${heartbeat:+"$heartbeat"}
