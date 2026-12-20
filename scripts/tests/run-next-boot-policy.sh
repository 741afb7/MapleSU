#!/bin/bash
# Cloud/Linux entry: real Root filesystem and separate unprivileged UID.
set -euo pipefail
repo=$(realpath "${1:?checkout directory}")
out=${2:?test receipt output directory}
mkdir -p "$out"
out=$(realpath "$out")
sudo apt-get update -qq
sudo apt-get install -y busybox-static mksh
test -x /usr/bin/flock
sha256sum "$repo/manager/src/main/assets/maplesu/modules/boot.sh" \
  "$repo/scripts/tests/test-next-boot-policy.sh" /bin/busybox /bin/mksh /usr/bin/flock > "$out/INPUTS.txt"
# /tmp avoids falsely attributing a private runner-home denial to the product.
work=$(mktemp -d /tmp/maplesu-next-policy.XXXXXX)
case "$work" in /tmp/maplesu-next-policy.??????) ;; *) exit 73 ;; esac
test "$(realpath "$work")" = "$work"
chmod 0755 "$work"
printf 'public positive control\n' > "$work/public-control"
chmod 0644 "$work/public-control"
child=
cleanup() {
  status=$?
  touch "$work/release" || :
  if [ -n "$child" ] && kill -0 "$child" 2>/dev/null; then
    sudo kill -TERM "$child" 2>/dev/null || :
    wait "$child" || :
  fi
  sudo rm -rf -- "$work"
  exit "$status"
}
trap cleanup EXIT
sudo timeout --signal=TERM 60 /bin/sh "$repo/scripts/tests/test-next-boot-policy.sh" \
  "$repo/manager/src/main/assets/maplesu/modules" "$work" > "$out/boot-entry.log" 2>&1 &
child=$!
for attempt in $(seq 1 200); do
  if [ -s "$work/ready" ]; then break; fi
  if ! kill -0 "$child" 2>/dev/null; then
    cat "$out/boot-entry.log"
    wait "$child"
    exit 1
  fi
  sleep .1
done
test -s "$work/ready"
file=$(cat "$work/ready")
sudo -u nobody stat "$work/public-control" > "$out/unprivileged-visibility.log"
sudo -u nobody env LC_ALL=C /bin/sh -c '
  set -eu
  for path in "$1" "$1-not-present"; do
    if error=$(stat "$path" 2>&1); then echo "FAIL ordinary UID can stat private policy: $path"; exit 1; fi
    printf "%s\n" "$error"
    case "$error" in *"Permission denied"*) ;; *) exit 1 ;; esac
  done
' fixture "$file" | tee -a "$out/unprivileged-visibility.log"
touch "$work/release"
wait "$child"
child=
cat "$out/boot-entry.log"
