#!/usr/bin/env python3
"""Offline tests for review/run_reviewer.sh: one rewrite of an invalid result.json, then a strict failure."""
import json
import os
import subprocess
import sys
import tempfile

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "review", "run_reviewer.sh")
VALID = json.dumps({"summary": "ok", "findings": [], "threads": [], "nits": []})
TRAILING_COMMA = '{"summary": "ok", "findings": [],}'
# A stand-in for `droid exec`: records its arguments, writes the next scripted result.json, exits with FAKE_RC.
FAKE_DROID = """#!/usr/bin/env python3
import json, os, sys
state = os.environ["FAKE_STATE"]
with open(os.path.join(state, "calls.jsonl"), "a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")
calls = sum(1 for _ in open(os.path.join(state, "calls.jsonl")))
results = json.loads(os.environ["FAKE_RESULTS"])
if calls <= len(results) and results[calls - 1] is not None:
    with open(os.path.join(os.environ["LOOP_REVIEW_DIR"], "result.json"), "w") as fh:
        fh.write(results[calls - 1])
print("reviewed")
sys.exit(int(os.environ.get("FAKE_RC", "0")))
"""
failures = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        failures.append(name)


def run(results, rc=0):
    """Runs the reviewer step with the fake droid; returns its exit code, output and the droid's argv per call."""
    with tempfile.TemporaryDirectory() as tmp:
        bin_dir, review_dir = os.path.join(tmp, "bin"), os.path.join(tmp, "review")
        os.mkdir(bin_dir)
        os.mkdir(review_dir)
        with open(os.path.join(bin_dir, "droid"), "w") as fh:
            fh.write(FAKE_DROID)
        os.chmod(os.path.join(bin_dir, "droid"), 0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "LOOP_"))}
        env.update({"PATH": bin_dir + os.pathsep + env.get("PATH", ""), "RUNNER_TEMP": tmp,
                    "LOOP_REVIEW_DIR": review_dir, "REVIEW_MODEL": "m", "EFFORT": "low", "FAKE_STATE": tmp,
                    "FAKE_RESULTS": json.dumps(results), "FAKE_RC": str(rc)})
        proc = subprocess.run(["bash", SCRIPT], env=env, capture_output=True, text=True, timeout=60)
        calls_path = os.path.join(tmp, "calls.jsonl")
        calls = [json.loads(line) for line in open(calls_path)] if os.path.exists(calls_path) else []
        return proc.returncode, proc.stdout + proc.stderr, calls


code, out, calls = run([VALID])
check("a valid result.json passes after one review", code == 0 and len(calls) == 1 and "-f" in calls[0])

code, out, calls = run([TRAILING_COMMA, VALID])
check("a trailing comma gets exactly one rewrite, and a valid rewrite passes", code == 0 and len(calls) == 2)
check("the rewrite is asked with the parser error and without the review prompt",
      "-f" not in calls[1] and "result.json cannot be used" in calls[1][-1] and "line 1 column" in calls[1][-1])
check("the first failure is a warning, not an error", "::warning title=Invalid result.json::" in out
      and "::error" not in out)

code, out, calls = run([TRAILING_COMMA, TRAILING_COMMA, VALID])
check("a result still invalid after the rewrite fails the step, with no third run", code == 1 and len(calls) == 2)
check("the failure carries the parser error", "::error title=Invalid result.json::" in out and "line 1 column" in out)

code, out, calls = run([None, None])
check("a missing result.json gets the one rewrite, then fails", code == 1 and len(calls) == 2)

code, out, calls = run(['{"findings": {"a": 1}}', VALID])
check("a result post would reject for its shape, not its syntax, is rewritten too", code == 0 and len(calls) == 2)

code, out, calls = run([VALID], rc=3)
check("a failed droid exec keeps its exit status and is not retried", code == 3 and len(calls) == 1)

if failures:
    sys.exit(f"{len(failures)} failed")
print("All run_reviewer tests passed.")
