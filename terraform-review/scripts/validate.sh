#!/usr/bin/env bash
# validate.sh — run the full Terraform validation workflow.
#
# Steps:
#   1. terraform fmt -recursive [-check -diff]  (check mode by default)
#   2. terraform validate                       (syntax and reference checks)
#   3. tflint --init                            (downloads configured plugins)
#   4. tflint --recursive                       (runs AWS + dave-says rulesets)
#
# Works with OpenTofu too: if `terraform` is not on PATH but `tofu` is, the
# script uses `tofu`. Override explicitly with TF_BIN=tofu ./validate.sh
#
# Prerequisites:
#   - terraform (or tofu) and tflint on PATH
#   - `terraform init` / `tofu init` has been run in the working directory at
#     least once (otherwise validate fails with "Module not installed")
#
# Suitable for use as a pre-commit hook or in CI. By default nothing is
# modified: `terraform fmt` runs in -check mode and fails on unformatted files.
#
#   ./validate.sh                 # check only — safe for CI
#   ./validate.sh --fix           # rewrite formatting and apply tflint autofixes
#
# --fix is intercepted by this script rather than passed straight through,
# because `terraform fmt -check` would otherwise abort the run before tflint
# ever gets a chance to fix anything. Any other arguments are forwarded to
# tflint, so you can also do:
#
#   ./validate.sh --format=json
#   ./validate.sh --minimum-failure-severity=error
#   ./validate.sh --fix --format=compact
#
# Config: `tflint --recursive` loads `.tflint.hcl` from each module directory,
# not from the directory you started in, so a nested module without its own
# config would silently run without the AWS and dave-says rulesets. When a
# root `.tflint.hcl` exists, this script passes its absolute path to every
# tflint call (init, lint and fix) so the whole tree shares it.
#
# Your own config (`--config FILE`, `--config=FILE`, `-c FILE` or `-cFILE`)
# replaces the root default and is passed the same way: made absolute
# against the directory you ran from, then given once to init, lint and fix,
# so the plugins it declares are the ones installed. Give it at most once.
# TFLINT_CONFIG_FILE is left to tflint and suppresses the root default, and
# TFLINT_PER_MODULE_CONFIG=1 keeps per-directory configs and initialises
# them all with `tflint --recursive --init`. Other arguments go to the lint
# (or fix) call only, never to init.
#
# Exit codes: tflint's or terraform's own, 127 when neither terraform nor
# tofu is found, and 64 for a usage error (a config flag without a value, or
# more than one config).

set -euo pipefail

# Prefer terraform; fall back to tofu. Override with TF_BIN.
if [ -z "${TF_BIN:-}" ]; then
  if command -v terraform >/dev/null 2>&1; then
    TF_BIN=terraform
  elif command -v tofu >/dev/null 2>&1; then
    TF_BIN=tofu
  else
    echo "error: neither 'terraform' nor 'tofu' found on PATH" >&2
    exit 127
  fi
fi

FIX=0
TFLINT_ARGS=()

usage_error() {
  echo "error: $1" >&2
  exit 64
}

USER_CONFIG=""
set_user_config() {
  # $1 = the flag as typed, $2 = its value (possibly missing)
  if [ -n "$USER_CONFIG" ]; then
    usage_error "config given more than once (already $USER_CONFIG)"
  fi
  case "${2-}" in
    "" | -*) usage_error "$1 needs a config file path" ;;
    /*) USER_CONFIG=$2 ;;
    *) USER_CONFIG="$PWD/$2" ;;
  esac
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --fix) FIX=1 ;;
    --config | -c)
      flag=$1
      shift
      set_user_config "$flag" "${1-}"
      ;;
    --config=*) set_user_config --config "${1#--config=}" ;;
    -c?*) set_user_config -c "${1#-c}" ;;
    *) TFLINT_ARGS+=("$1") ;;
  esac
  shift
done

CONFIG_ARGS=()
INIT_ARGS=(--init)
if [ -n "$USER_CONFIG" ]; then
  CONFIG_ARGS=(--config "$USER_CONFIG")
elif [ "${TFLINT_PER_MODULE_CONFIG:-0}" = "1" ]; then
  INIT_ARGS=(--recursive --init)
elif [ -z "${TFLINT_CONFIG_FILE:-}" ] && [ -f .tflint.hcl ]; then
  CONFIG_ARGS=(--config "$PWD/.tflint.hcl")
fi

# Print a command the way it runs, quoting arguments that contain spaces.
show() {
  printf '==> %s' "$1"
  shift
  [ "$#" -gt 0 ] && printf ' %q' "$@"
  printf '\n'
}

if [ "$FIX" -eq 1 ]; then
  echo "==> $TF_BIN fmt -recursive (rewriting)"
  "$TF_BIN" fmt -recursive
else
  echo "==> $TF_BIN fmt -recursive -check -diff"
  "$TF_BIN" fmt -recursive -check -diff
fi

echo "==> $TF_BIN validate"
"$TF_BIN" validate

INIT_CMD=(tflint "${INIT_ARGS[@]}" ${CONFIG_ARGS[@]+"${CONFIG_ARGS[@]}"})
LINT_CMD=(tflint --recursive)
[ "$FIX" -eq 1 ] && LINT_CMD+=(--fix)
LINT_CMD+=(${CONFIG_ARGS[@]+"${CONFIG_ARGS[@]}"} ${TFLINT_ARGS[@]+"${TFLINT_ARGS[@]}"})

show "${INIT_CMD[@]}"
"${INIT_CMD[@]}"

show "${LINT_CMD[@]}"
"${LINT_CMD[@]}"

echo "✅ All checks passed."
