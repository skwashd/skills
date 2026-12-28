#!/usr/bin/env bash
# offline.sh — run a command in a new network namespace with only loopback.
#
#   .github/scripts/offline.sh uv run --no-sync pytest -q some/tests
#
# The test suites must not reach AWS, PyPI, GitHub or any model API: they use
# stubs and fixtures, and this removes the network so a regression fails
# instead of quietly calling out. It tries, in order:
#
#   1. an unprivileged user namespace (`unshare --user --map-root-user --net`)
#   2. `sudo -n unshare --net`, then back to the calling user with setpriv.
#      sudo resets the environment (sudo-rs, on current Ubuntu runners,
#      also ignores -E), so the caller's environment is captured first and
#      re-applied with `env -i` once the uid is restored. Otherwise the test
#      processes would lose AWS_EC2_METADATA_DISABLED, UV_PYTHON and the rest.
#
# If neither is available it exits 70, unless OFFLINE_FALLBACK=allow is set,
# in which case it prints a warning (a GitHub annotation in Actions), writes
# the mode to $OFFLINE_MODE_FILE if that is set, and runs the command with
# the network still present.
set -euo pipefail

[ "$#" -gt 0 ] || { echo "usage: $0 command [args...]" >&2; exit 64; }

record() { [ -n "${OFFLINE_MODE_FILE:-}" ] && echo "$1" > "$OFFLINE_MODE_FILE"; return 0; }

# Bring loopback up (tests may bind 127.0.0.1), then run the command.
# shellcheck disable=SC2016  # expanded by the inner shell
INNER='ip link set lo up 2>/dev/null || true; exec "$@"'

if unshare --user --map-root-user --net true 2>/dev/null; then
  record "user namespace"
  exec unshare --user --map-root-user --net -- bash -c "$INNER" bash "$@"
fi

if sudo -n unshare --net true 2>/dev/null; then
  record "sudo unshare"
  # Pass the environment as arguments: NAME=VALUE pairs up to the command.
  saved_env=()
  while IFS= read -r -d '' kv; do saved_env+=("$kv"); done < <(env -0)
  # As root in the new namespace: bring loopback up, drop to this user and
  # group, then run the command with exactly the captured environment.
  # shellcheck disable=SC2016  # expanded by the inner shell
  exec sudo -n unshare --net -- bash -c '
    ip link set lo up 2>/dev/null || true
    uid=$1 gid=$2; shift 2
    exec setpriv --reuid="$uid" --regid="$gid" --init-groups -- env -i "$@"
  ' bash "$(id -u)" "$(id -g)" "${saved_env[@]}" "$@"
fi

if [ "${OFFLINE_FALLBACK:-}" = "allow" ]; then
  record "network present (no namespace available)"
  msg="could not create a network namespace; running with the network present"
  if [ -n "${GITHUB_ACTIONS:-}" ]; then echo "::warning title=offline.sh::$msg"; else echo "warning: $msg" >&2; fi
  exec "$@"
fi

echo "error: could not create a network namespace (set OFFLINE_FALLBACK=allow to run anyway)" >&2
exit 70
