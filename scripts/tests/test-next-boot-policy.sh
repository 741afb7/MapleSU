#!/bin/sh
# Full production boot entry; only unrelated native policy/mount/tools are fixtures.
set -eu
assets=${1:?module assets directory}
output=${2:?private fixture output directory}
suite=$(mktemp -d "$output/.next-policy-test.XXXXXX")
cleanup() {
  status=$?
  if [ "$status" != 0 ]; then
    printf 'FIXTURE_FAILURE shell=%s boot=%s\n' "$status" "${code:-not-started}"
    [ ! -f "$suite/output" ] || cat "$suite/output"
    [ ! -f "$suite/error" ] || cat "$suite/error"
  fi
  /bin/busybox rm -rf "$suite"
  exit "$status"
}
trap cleanup EXIT
export FIXTURE_ROOT="$suite" FIXTURE_OUTPUT="$output"
sed -e "s|/data/adb|$suite/adb|g" -e 's|/system/bin/sh|/bin/sh|g' \
  "$assets/boot.sh" > "$suite/boot.sh"
mkdir "$suite/wrappers"
cat > "$suite/wrappers/mktemp" <<'EOF'
#!/bin/sh
case "$1" in */.next-policy.*) [ "$FIXTURE_FAIL_MKTEMP" = 0 ] || exit 19 ;; esac
exec /bin/busybox mktemp "$@"
EOF
cat > "$suite/wrappers/rm" <<'EOF'
#!/bin/sh
for arg in "$@"; do
  case "$arg" in */.next-policy.*) [ "$FIXTURE_FAIL_RM" = 0 ] || exit 21 ;; esac
done
exec /bin/busybox rm "$@"
EOF
chmod 755 "$suite/wrappers/"*
export PATH="$suite/wrappers:$PATH"

reset() {
  /bin/busybox rm -rf "$suite/adb" "$suite/collected" "$suite/args" "$output/ready" "$output/release"
  export FIXTURE_POLICY_EXIT=0 FIXTURE_FAIL_MKTEMP=0 FIXTURE_FAIL_RM=0 FIXTURE_HOLD=0
  modules=$suite/adb/modules
  bin=$suite/adb/maplesu/bin
  mkdir -p "$bin" "$modules/.maplesu-ultra"
  chmod 700 "$suite/adb" "$suite/adb/maplesu" "$modules/.maplesu-ultra"
  # Ubuntu's static BusyBox omits flock; retain a real inherited-FD lock.
  cat > "$bin/busybox" <<'EOF'
#!/bin/sh
if [ "$1" = flock ]; then shift; exec /usr/bin/flock "$@"; fi
exec /bin/busybox "$@"
EOF
  chmod 755 "$bin/busybox"
  printf '#!/bin/sh\nexit 0\n' > "$bin/maplesu-tools"
  printf '#!/bin/sh\nexit 0\n' > "$bin/module-mount.sh"
  cat > "$bin/module-run.sh" <<'EOF'
#!/bin/sh
printf 'SCRIPT:%s:%s\n' "$1" "$2"
EOF
  cat > "$bin/maplesu-policy" <<'EOF'
#!/bin/sh
set -eu
printf '%s\n' "$@" >> "$FIXTURE_ROOT/args"
test "$1" = module-apply && test "$2" = --require-boot-policy
shift 2
while [ "$#" -gt 0 ]; do
  test "$1" = --rules
  file=$2; shift 2
  case "$file" in */.next-policy.*)
    # This compatibility input may add exactly one permission, never app grants.
    printf '%s\n' 'allow init zygote process ptrace' | cmp -s - "$file"
    test "$(stat -c '%u:%g:%a:%h' "$file")" = 0:0:600:1
    test "$(stat -c '%u:%g:%a' "${file%/*}")" = 0:0:700
    if [ "$FIXTURE_HOLD" = 1 ]; then
      (umask 022; printf '%s\n' "$file" > "$FIXTURE_OUTPUT/ready")
      while [ ! -e "$FIXTURE_OUTPUT/release" ]; do sleep .05; done
    fi ;;
  esac
  cat "$file" >> "$FIXTURE_ROOT/collected"
done
if [ "$FIXTURE_POLICY_EXIT" != 0 ]; then printf 'NATIVE_POLICY_FAILURE:%s errno=13\n' "$FIXTURE_POLICY_EXIT"; fi
exit "$FIXTURE_POLICY_EXIT"
EOF
  chmod 755 "$bin/maplesu-tools" "$bin/module-mount.sh" "$bin/module-run.sh" "$bin/maplesu-policy"
}
owned() {
  mkdir -p "$modules/$1"
  printf 'id=%s\nname=Fixture\n' "$1" > "$modules/$1/module.prop"
  printf '%064d\n' 0 > "$modules/$1/.maplesu-ultra"
  chmod 600 "$modules/$1/.maplesu-ultra"
  printf 'exit 0\n' > "$modules/$1/post-fs-data.sh"
  printf 'allow zygote zygote process execmem\n' > "$modules/$1/sepolicy.rule"
}
execute() {
  code=0
  /bin/mksh "$suite/boot.sh" "${1:-post-fs-data}" > "$suite/output" 2> "$suite/error" || code=$?
}
compat() {
  actual=$(grep -cx 'allow init zygote process ptrace' "$suite/collected" 2>/dev/null || :)
  actual=${actual:-0}
  if [ "$actual" != "$1" ]; then
    printf 'FAIL conditional Next compatibility rule: expected=%s actual=%s\n' "$1" "$actual"
    cat "$suite/output" "$suite/error"
    exit 1
  fi
}
cleaned() {
  for file in "$suite/adb/maplesu/module-boot/events/".next-policy.*; do test ! -e "$file"; done
}

reset; owned zygisksu; execute; test "$code" = 0; compat 1; cleaned
grep -qx 'allow zygote zygote process execmem' "$modules/zygisksu/sepolicy.rule"
test "$(grep -cx module-apply "$suite/args")" = 1
execute; test "$code" = 0; test "$(grep -cx module-apply "$suite/args")" = 1
printf 'PASS enabled Next, original rules, single batch, duplicate boot\n'

reset; execute; test "$code" = 0; compat 0; test ! -e "$suite/args"; cleaned
reset; owned other; execute; test "$code" = 0; compat 0; cleaned
reset; owned zygisksu; touch "$modules/zygisksu/disable"; execute; test "$code" = 0; compat 0; cleaned
reset; owned zygisksu; touch "$modules/zygisksu/remove"; execute; test "$code" = 0; compat 0; cleaned
test ! -d "$modules/zygisksu"
reset; owned zygisksu; printf bad > "$modules/zygisksu/.maplesu-ultra"; execute; test "$code" = 0; compat 0; cleaned
reset; owned zygisksu; mv "$modules/zygisksu" "$suite/foreign"; ln -s "$suite/foreign" "$modules/zygisksu"
execute; test "$code" = 0; compat 0; cleaned
printf 'PASS absent, unrelated, disabled, removed, unowned and symlink modules\n'

reset; owned zygisksu; execute service; test "$code" = 0; compat 0; cleaned
reset; owned zygisksu; execute boot-completed; test "$code" = 0; compat 0; cleaned
reset; owned zygisksu; /bin/busybox rm "$modules/zygisksu/sepolicy.rule"
execute; test "$code" = 0; compat 1; cleaned
printf 'PASS stage isolation and active Next without a separate policy file\n'

reset; owned zygisksu; export FIXTURE_POLICY_EXIT=23; execute; test "$code" = 23; compat 1; cleaned
grep -qx 'NATIVE_POLICY_FAILURE:23 errno=13' "$suite/output"
grep -q ':23:policy$' "$suite/output"
reset; owned zygisksu; export FIXTURE_FAIL_MKTEMP=1; execute; test "$code" = 19; compat 0; cleaned
reset; owned zygisksu; export FIXTURE_FAIL_RM=1; execute; test "$code" = 21; compat 1
grep -q ':21:policy-compat-cleanup$' "$suite/output"
printf 'PASS original policy, staging and cleanup failures remain failures\n'

reset; owned zygisksu; export FIXTURE_HOLD=1
execute; test "$code" = 0; compat 1; cleaned
printf 'PASS live private-file visibility control and cleanup\n'
