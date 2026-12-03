#!/usr/bin/env python3
"""Offline tests for review/usage_limit.py: spotting a usage-limit stop, marking it, and re-running it after reset."""
import datetime
import io
import os
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "review"))
import usage_limit as ul  # noqa: E402

failures = []
UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 11, 26, 14, 6, 25, tzinfo=UTC)
# The line droid exec printed in crucibledx/slack-bridge run 45835615608.
LOG = ('Error during droid execution: 402 {"detail":"You\'ve reached your 5-hour Droid Core usage limit '
       '(resets in 4h 37min).\\nReload Extra Usage credits or wait for your limits to reset.","status":402,'
       '"title":"Payment Required","displayToUser":true}\n')


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        failures.append(name)


def exit_code(fn):
    try:
        fn()
        return 0
    except SystemExit as exc:
        return exc.code


at = lambda h, m: datetime.datetime(2026, 11, 26, h, m, tzinfo=UTC)  # noqa: E731
check("the real 402 log is a usage-limit stop, reset rounded up to the minute",
      ul.limit_reset(LOG, NOW) == (True, at(18, 44)))
ERR = "Error during droid execution: 402 "
check("minutes only", ul.limit_reset(ERR + "Droid Core usage limit (resets in 37min)", NOW) == (True, at(14, 44)))
check("days and hours", ul.limit_reset(ERR + "weekly usage limit, resets in 1d 2h", NOW)
      == (True, datetime.datetime(2026, 11, 27, 16, 7, tzinfo=UTC)))
check("a limit without a reset time is still a stop", ul.limit_reset(ERR + "usage limit reached", NOW) == (True, None))
check("other failures are not a usage-limit stop",
      ul.limit_reset("Error: 500 internal error\nusage limit docs: https://x/402s\n", NOW)[0] is False
      and ul.limit_reset("Error: model not found", NOW) == (False, None))
check("a fenced 402 quote followed by a real non-402 CLI error is not a stop",
      ul.limit_reset("Finding:\n```\n" + LOG + "```\nError during droid execution: 500 server error\n", NOW)
      == (False, None))
check("the CLI's last error decides: a quoted 500 before a real 402 is still a stop",
      ul.limit_reset("```\nError during droid execution: 500 x\n```\n" + LOG, NOW) == (True, at(18, 44)))
check("the reviewer quoting a 402 usage-limit error is not a stop",
      ul.limit_reset("P2: the step should catch '402 ... usage limit (resets in 4h)'\n"
                     "  > " + LOG + "Error during droid execution: 500 server error\n", NOW) == (False, None))

ul.utcnow = lambda: NOW
with tempfile.TemporaryDirectory() as tmp:
    log_path, summary = f"{tmp}/droid.log", f"{tmp}/summary.md"
    os.environ["GITHUB_STEP_SUMMARY"] = summary
    open(log_path, "w").write("starting review\n" + LOG)
    out = io.StringIO()
    with redirect_stdout(out):
        ul.note(log_path)
    annotation = next((ln for ln in out.getvalue().splitlines() if ln.startswith("::error ")), "")
    check("note annotates the job as a usage-limit stop with the reset time",
          annotation.startswith(f"::error title={ul.TITLE}::") and "resets at 2026-11-26T18:44Z" in annotation
          and "not a review verdict" in annotation)
    check("note writes the same to the job summary", "resets at 2026-11-26T18:44Z" in open(summary).read())
    MESSAGE = annotation.split("::", 2)[2]

    open(log_path, "w").write("Error: model not found\n")
    os.remove(summary)
    out = io.StringIO()
    with redirect_stdout(out):
        ul.note(log_path)
    check("note stays silent for other failures", out.getvalue() == "" and not os.path.exists(summary))
    out = io.StringIO()
    with redirect_stdout(out):
        code = exit_code(lambda: ul.note(f"{tmp}/missing.log"))
    check("note never fails the step itself", code == 0 and "cannot read" in out.getvalue())

    # What droid exec 1.12 prints when the model tries an action above its --auto level.
    BLOCKED_LOG = ("Error during droid execution: Exec ended early: insufficient permission to proceed. Re-run with "
                   "--auto medium or --auto high. For destructive commands, use --skip-permissions-unsafe.\n")
    open(log_path, "w").write("reading the diff\n" + BLOCKED_LOG)
    os.environ["LOOP_REVIEW_AUTO"] = "low"
    out = io.StringIO()
    with redirect_stdout(out):
        ul.note(log_path)
    check("note marks an exec stopped at a blocked action, names the level, and says it is not a verdict",
          out.getvalue().startswith(f"::error title={ul.BLOCKED_TITLE}::") and "--auto low blocks" in out.getvalue()
          and "never builds, tests or package scripts" in out.getvalue() and "not a review verdict" in out.getvalue()
          and ul.TITLE not in out.getvalue() and f"### {ul.BLOCKED_TITLE}" in open(summary).read())
    open(log_path, "w").write("Finding: the CLI said\n> " + BLOCKED_LOG + "Error: model not found\n")
    out = io.StringIO()
    with redirect_stdout(out):
        ul.note(log_path)
    check("a quoted blocked-action error before another CLI error is not marked",
          not ul.blocked("> " + BLOCKED_LOG + "Error during droid execution: 500 x\n") and out.getvalue() == "")
    del os.environ["LOOP_REVIEW_AUTO"]
    del os.environ["GITHUB_STEP_SUMMARY"]

HEAD, NEW = "a" * 40, "b" * 40
LIMIT = [{"title": ul.TITLE, "message": MESSAGE}]
PAST_LIMIT = [{"title": ul.TITLE, "message": MESSAGE.replace("18:44Z", "13:00Z")}]
NO_RESET = [{"title": ul.TITLE, "message": "The reset time was not reported."}]
GATE_FAIL = [{"title": "", "message": "Process completed with exit code 1."}]


def run(rid, attempt=1, pr=1, sha=HEAD):
    return {"id": rid, "run_attempt": attempt, "head_sha": sha, "pull_requests": [{"number": pr}] if pr else []}


# run id -> (review job conclusion, annotations)
JOBS = {1: ("failure", PAST_LIMIT), 2: ("failure", LIMIT), 3: ("failure", GATE_FAIL), 4: ("failure", PAST_LIMIT),
        5: ("failure", PAST_LIMIT), 6: ("failure", NO_RESET), 7: ("failure", PAST_LIMIT), 8: ("success", []),
        9: ("failure", PAST_LIMIT)}
PRS = {1: {"state": "open", "head": {"sha": HEAD}}, 4: {"state": "open", "head": {"sha": NEW}},
       7: {"state": "open", "draft": True, "head": {"sha": HEAD}}, 9: {"state": "closed", "head": {"sha": HEAD}}}
RUNS = {"o/live": [run(1), run(2), run(3), run(4, pr=4), run(5, attempt=ul.MAX_ATTEMPTS), run(6), run(7, pr=7),
                   run(8), run(9, pr=9), run(10, pr=None)],
        "o/broken": None}
JOBS[10] = ("failure", PAST_LIMIT)
JOBS[11] = ("failure", PAST_LIMIT)
# run 11 fails to load before older runs 1 and 6 are reached
RUNS["o/live"].insert(0, run(11))
# run 12's review job and run 13's usage-limit annotation are on the second page of their lookups
JOBS[12] = JOBS[13] = ("failure", PAST_LIMIT)
RUNS["o/live"] += [run(12), run(13)]
# run 14 has the split jobs: the reviewer stopped at the limit, and the gate that needs it failed after it
JOBS[14] = ("failure", PAST_LIMIT)
RUNS["o/live"].append(run(14))
# run 15 has the split jobs, but its reviewer failed for another reason: neither job is re-run
JOBS[15] = ("failure", GATE_FAIL)
RUNS["o/live"].append(run(15))
# run 16's reviewer stopped at a blocked action: the sweep leaves it alone
JOBS[16] = ("failure", [{"title": ul.BLOCKED_TITLE, "message": "The reviewer tried an action ..."}])
RUNS["o/live"].append(run(16))
FILLER_JOBS = [{"id": 900 + i, "name": f"build / shard {i}", "conclusion": "success"} for i in range(100)]
FILLER_NOTES = [{"title": "", "message": f"warning {i}"} for i in range(100)]
calls = []


def fake_request(method, path, body=None):
    calls.append((method, path))
    if path.startswith("/installation/repositories"):
        return {"repositories": [{"full_name": "o/old", "archived": True}, {"full_name": "o/broken"},
                                 {"full_name": "o/live"}]}
    repo = "/".join(path.split("/")[2:4])
    if "/actions/runs?" in path:
        if RUNS[repo] is None:
            raise RuntimeError("GET runs -> 502")
        assert "event=pull_request&status=failure&created=%3E%3D2026-11-18" in path, path
        return {"workflow_runs": RUNS[repo]}
    path, _, query = path.partition("?")
    page = int(query.rsplit("page=", 1)[1]) if "page=" in query else 1
    if path.endswith("/jobs"):
        assert "filter=latest" in query, query
        rid = int(path.split("/")[-2])
        jobs = [{"id": 100 + rid, "name": "automerge / automerge", "conclusion": "failure"},
                {"id": 200 + rid, "name": "review / review", "conclusion": JOBS[rid][0]}]
        if rid == 12:
            return {"jobs": FILLER_JOBS if page == 1 else jobs}
        if rid in (14, 15):
            return {"jobs": [{"id": 400 + rid, "name": "review / review", "conclusion": "failure"},
                             {"id": 200 + rid, "name": "review / reviewer", "conclusion": "failure"}]}
        return {"jobs": jobs}
    if path.endswith("/annotations"):
        if int(path.split("/")[-2]) >= 400:
            return GATE_FAIL
        rid = int(path.split("/")[-2]) - 200
        if rid == 11:
            raise RuntimeError("GET annotations -> 404")
        if rid == 13:
            return FILLER_NOTES if page == 1 else JOBS[rid][1]
        return JOBS[rid][1]
    if "/pulls/" in path:
        return PRS.get(int(path.rsplit("/", 1)[1]), PRS[1])
    return {}


ul.request = fake_request
out = io.StringIO()
with redirect_stdout(out):
    code = exit_code(ul.retry)
reruns = sorted(int(p.split("/")[-2]) - 200 for m, p in calls if m == "POST")
report = out.getvalue()
check("re-runs only open, non-draft, same-head PR runs past their reset (or with no reset time)",
      reruns == [1, 6, 12, 13, 14])
check("a review job or usage-limit annotation on a later page is found", 12 in reruns and 13 in reruns)
check("in a split run the stopped reviewer job is re-run, not the gate that needs it",
      ("POST", "/repos/o/live/actions/jobs/214/rerun") in calls
      and not any("/414/" in p for _, p in calls))
check("in a split run whose reviewer failed for another reason, neither job is re-run",
      ("GET", "/repos/o/live/check-runs/215/annotations?per_page=100&page=1") in calls
      and not any(m == "POST" and ("/215/" in p or "/415/" in p) for m, p in calls))
check("only the review job is re-run, not the run's other failed jobs",
      all(p.startswith("/repos/o/live/actions/jobs/2") and p.endswith("/rerun") for m, p in calls if m == "POST"))
check("a run before its reset waits", "run 2 (aaaaaaa): waiting for the reset at 2026-11-26T18:44Z" in report)
check("a review that failed for another reason is left alone", "run 3 " not in report and "run 8 " not in report)
check("a review stopped at a blocked action is not re-run by the sweep", 16 not in reruns and "run 16 " not in report)
check("blocked_stop finds the marked review job, and only that one",
      ul.blocked_stop("o/live", 16)["id"] == 216 and ul.blocked_stop("o/live", 2) is None)
check("a newer head, a draft, a closed PR, or no PR is skipped",
      all(any(f"run {r} " in ln and ln.endswith("skipped") for ln in report.splitlines()) for r in (4, 7, 9, 10)))
check("attempts are capped", f"after {ul.MAX_ATTEMPTS} attempts" in report)
check("archived repos are not swept", not any("/repos/o/old/" in p for _, p in calls))
check("one repo's API error is reported, the others are still swept, and the job fails",
      code == 1 and "o/broken: GET runs -> 502" in report and 1 in reruns)
check("one run's API error is reported and the repo's other runs are still swept",
      "o/live run 11: RuntimeError('GET annotations -> 404')" in report and 1 in reruns and 6 in reruns)

pages = {1: [{"full_name": f"o/r{i}"} for i in range(100)], 2: [{"full_name": "o/last"}]}
ul.request = lambda method, path, body=None: {"repositories": pages[int(path.rsplit("page=", 1)[1])]}
check("paged follows a full page to the next one", len(list(ul.paged("/installation/repositories", "repositories"))) == 101)

# The Review step as written in loop-review.yml, run the way Actions runs it, with a fake droid that fails at the limit.
lines = open(os.path.join(os.path.dirname(__file__), "..", ".github", "workflows", "loop-review.yml")).read().splitlines()
start = lines.index("      - name: Review")
start = next(i for i in range(start, len(lines)) if lines[i].strip() == "run: |") + 1
body = []
for ln in lines[start:]:
    if ln.strip() and not ln.startswith(" " * 10):
        break
    body.append(ln[10:])
step = "\n".join(body)
with tempfile.TemporaryDirectory() as tmp:
    os.makedirs(f"{tmp}/bin")
    # The workflow moves the checkout to $RUNNER_TEMP before the Review step; usage_limit.py is read from there.
    os.makedirs(f"{tmp}/factory-loop")
    os.symlink(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "review")), f"{tmp}/factory-loop/review")
    open(f"{tmp}/bin/curl", "w").write("#!/bin/sh\n")
    # A clean run leaves a valid result.json, which run_reviewer.sh checks before the step goes on.
    open(f"{tmp}/bin/droid", "w").write('#!/bin/sh\necho "$FAKE_OUT" >&2\n[ "$FAKE_STATUS" = 0 ] && '
                                        'echo \'{"summary": "ok"}\' > "$LOOP_REVIEW_DIR/result.json"\n'
                                        'exit "$FAKE_STATUS"\n')
    os.chmod(f"{tmp}/bin/curl", 0o755)
    os.chmod(f"{tmp}/bin/droid", 0o755)
    open(f"{tmp}/step.sh", "w").write(step + "\necho STEP_DONE\n")
    for shell in (["bash", "-e"], ["bash", "-eo", "pipefail"]):
        results = {}
        for status, out in (("1", LOG), ("3", "Error: model not found"), ("0", "review written"),
                            ("4", "Error during droid execution: Exec ended early: insufficient permission to "
                                  "proceed.")):
            env = {**os.environ, "PATH": f"{tmp}/bin:" + os.environ["PATH"], "HOME": tmp, "RUNNER_TEMP": tmp,
                   "LOOP_REVIEW_DIR": tmp, "REVIEW_MODEL": "m", "EFFORT": "low", "FAKE_STATUS": status,
                   "FAKE_OUT": out}
            env.pop("GITHUB_STEP_SUMMARY", None)
            done = subprocess.run([*shell, f"{tmp}/step.sh"], cwd=tmp, env=env, capture_output=True, text=True)
            results[status] = (done.returncode, done.stdout)
        name = " ".join(shell)
        check(f"{name}: a usage-limit stop keeps droid's status and is annotated",
              results["1"][0] == 1 and f"::error title={ul.TITLE}::" in results["1"][1])
        check(f"{name}: another failure keeps droid's status without the annotation",
              results["3"][0] == 3 and "::error" not in results["3"][1])
        check(f"{name}: a clean review goes on", results["0"][0] == 0 and "STEP_DONE" in results["0"][1])
        check(f"{name}: a stop at a blocked action keeps droid's status and is annotated with the --auto level",
              results["4"][0] == 4 and f"::error title={ul.BLOCKED_TITLE}::" in results["4"][1]
              and "--auto low blocks" in results["4"][1])

sys.exit(1 if failures else 0)
