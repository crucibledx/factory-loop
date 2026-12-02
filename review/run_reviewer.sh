#!/usr/bin/env bash
# The reviewer step of loop-review: run the review droid, then check result.json the way `loop_review.py post` will.
# A file that fails the check gets one rewrite by the droid, given the parser error; if it still fails, the step fails
# with that error. post never repairs the file, so a review is either strictly valid or not posted.
#
# Env: LOOP_REVIEW_DIR (prompt.md in, result.json out), REVIEW_MODEL, EFFORT, RUNNER_TEMP. droid must be on PATH.
set -u
here=$(cd "$(dirname "$0")" && pwd)
log="$RUNNER_TEMP/droid-exec.log"
error_file="$RUNNER_TEMP/result-error.txt"
# Both droid runs append to one log, so usage_limit.py sees the last CLI error; it starts empty.
: >"$log"

review() {
  # set +e: keep droid's own exit status whether or not the shell has pipefail.
  set +e
  droid exec --auto medium -m "$REVIEW_MODEL" -r "$EFFORT" "$@" 2>&1 | tee -a "$log"
  status=${PIPESTATUS[0]}
  if [ "$status" -ne 0 ]; then
    # A usage-limit stop is marked so it reads as one, and so loop-review-retry.yml re-runs it after the reset.
    python3 "$here/usage_limit.py" note "$log" || true
    exit "$status"
  fi
}

valid() {
  python3 "$here/loop_review.py" validate 2>"$error_file"
}

review -f "$LOOP_REVIEW_DIR/prompt.md"
valid && exit 0
error=$(head -c 500 "$error_file" | tr '\n' ' ')
echo "::warning title=Invalid result.json::${error} Asking the reviewer to rewrite it once."
review "The review result file $LOOP_REVIEW_DIR/result.json cannot be used: ${error} Rewrite that file as one strict JSON object with the same content: no trailing commas, no comments, nothing before or after the object. Do not review again and change no other file."
valid && exit 0
error=$(head -c 500 "$error_file" | tr '\n' ' ')
echo "::error title=Invalid result.json::${error}"
exit 1
