#!/usr/bin/env python3
"""Offline tests for review/loop_review.py: thread parsing, follow-up actions, fallbacks, and the gate."""
import io
import json
import os
import subprocess
import sys
import tempfile
import types
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

# The same results locally, in an Actions job and under the hosted reviewer: nothing loop_review reads is inherited.
for name in [k for k in os.environ if k.startswith(("GITHUB_", "LOOP_"))] + ["EVENT_NAME", "BLOCKING_SEVERITIES"]:
    os.environ.pop(name, None)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "review"))
import loop_review as lr  # noqa: E402

calls = []
HEAD = "abcdef1234567"
OLD = "0123456789abc"
os.environ.update({"GH_TOKEN": "x", "REPO": "o/r", "PR": "7", "HEAD_SHA": HEAD})


def thread(tid, sev, resolved=False, author="github-actions", more=False):
    body = f"**{sev}** t\n\nb\n\n<!-- crucible-finding sev={sev} -->" if sev else "plain comment"
    return {"id": tid, "isResolved": resolved, "isOutdated": False, "path": "a.ts", "line": 3,
            "comments": {"pageInfo": {"hasNextPage": more, "endCursor": "c1" if more else None},
                         "nodes": [{"databaseId": int(tid[1:]), "body": body, "author": {"login": author}}]}}


NODES = [thread("T1", "P1", more=True), thread("T2", "P2"), thread("T3", "P0", resolved=True),
         thread("T4", "P1", author="NazarUsik"), thread("T5", None)]
state = {"reviews": [{"user": {"login": "github-actions[bot]"}, "body": f"<!-- crucible-review sha={HEAD} -->"}],
         "reject_inline": False, "reject_file": False, "compare": "ahead"}
PULL = {"title": "t", "body": "b", "base": {"sha": "base000"}, "additions": 300, "deletions": 100}


def fake_graphql(query, **variables):
    calls.append(("graphql", query.split("(")[0].strip(), variables))
    if state.get("resolve_forbidden") and "resolveReviewThread" in query:
        raise RuntimeError('[{"type": "FORBIDDEN"}]')
    if "reviewThreads" in query:
        return {"repository": {"pullRequest": {"reviewThreads": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": NODES}}}}
    if "node(id" in query:
        return {"node": {"comments": {"pageInfo": {"hasNextPage": False, "endCursor": None},
                                      "nodes": [{"databaseId": 99, "body": "late reply", "author": {"login": "n"}}]}}}
    return {}


def fake_request(method, path, body=None):
    calls.append((method, path, body))
    if method == "GET" and "/reviews" in path:
        return state["reviews"]
    if method == "GET" and path == "/repos/o/r/pulls/7":
        return PULL
    if method == "GET" and "/compare/" in path:
        if state["compare"] is None:
            raise RuntimeError("GET compare -> 404")
        return {"status": state["compare"]}
    if method == "GET" and path.endswith("/actions/runs/200"):
        return {"id": 200, "workflow_id": 9, "event": state.get("own_event", "pull_request"),
                "status": "in_progress", "html_url": "https://github.com/o/r/actions/runs/200"}
    if method == "GET" and "/actions/workflows/9/runs?event=pull_request&head_sha=" + HEAD in path:
        if state.pop("runs_error", False):
            raise RuntimeError("GET runs -> 502")
        return {"workflow_runs": state["runs"]}
    if method == "GET" and path.startswith("/repos/o/r/actions/runs/") and "/jobs?filter=latest" in path:
        if state.get("jobs_error"):
            raise RuntimeError("GET jobs -> 403")
        run_jobs = state.get("jobs", [])
        return {"jobs": run_jobs.get(int(path.split("/")[6]), []) if isinstance(run_jobs, dict) else run_jobs}
    if method == "GET" and path.startswith("/repos/o/r/check-runs/") and "/annotations" in path:
        return state.get("notes", {}).get(int(path.split("/")[5]), [])
    if state["reject_inline"] and path.endswith("/reviews") and body and body.get("comments"):
        raise RuntimeError("POST reviews -> 422: line not in diff")
    if state["reject_inline"] and path.endswith("/pulls/7/comments"):
        if body.get("subject_type") != "file" or state["reject_file"]:
            raise RuntimeError("POST comments -> 422")
    return {}


lr.graphql, lr.request = fake_graphql, fake_request
failures = []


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


found = lr.threads()
check("only reviewer threads with a finding marker are parsed", [t["id"] for t in found] == ["T1", "T2", "T3"])
check("severity is read from the marker", [t["severity"] for t in found] == ["P1", "P2", "P0"])
check("replies past the first page are fetched", [r["body"] for r in found[0]["replies"]] == ["late reply"])

for blocking in ("P0,P1", "P0,P1,P2"):
    os.environ["BLOCKING_SEVERITIES"] = blocking
    check(f"gate fails with unresolved blocking threads ({blocking})", exit_code(lr.gate) == 1)
NODES[0]["isResolved"] = True
os.environ["BLOCKING_SEVERITIES"] = "P0,P1"
check("gate passes once P1 is resolved and only P2 remains", exit_code(lr.gate) == 0)
state["reviews"] = [{"user": {"login": "github-actions[bot]"}, "body": "<!-- crucible-review sha=1111111 -->"}]
check("gate fails when the current head has no completed review", exit_code(lr.gate) == 1)
state["reviews"] = []
check("gate fails when there is no review at all", exit_code(lr.gate) == 1)

REVIEWED = [{"user": {"login": "github-actions[bot]"}, "body": f"<!-- crucible-review sha={HEAD} -->"}]
clock = {}


def fake_sleep(seconds):
    clock["now"] += seconds
    clock["sleeps"] += 1
    if clock["sleeps"] == clock["review_after"]:
        state["reviews"] = REVIEWED
    if clock["sleeps"] in (clock["review_after"], clock["finish_after"]):
        state["runs"] = [{"id": 100, "status": "completed"}, {"id": 200, "status": "in_progress"}]
    if clock["sleeps"] == clock["error_on"]:
        state["runs_error"] = True


def gate_while(runs, **events):
    state["reviews"], state["runs"] = [], runs
    clock.update({"now": 0.0, "sleeps": 0, "review_after": None, "finish_after": None, "error_on": None, **events})
    return exit_code(lr.gate)


lr.time = types.SimpleNamespace(monotonic=lambda: clock["now"], sleep=fake_sleep)
os.environ["GITHUB_RUN_ID"] = "200"
running = [{"id": 100, "status": "in_progress"}, {"id": 200, "status": "in_progress"}]
check("gate waits for the head's review run in progress, then passes on its review",
      gate_while(running, review_after=2) == 0 and clock["sleeps"] == 2)
check("gate fails at once when only its own run is in progress",
      gate_while([{"id": 200, "status": "in_progress"}]) == 1 and clock["sleeps"] == 0)
check("gate fails when the review run ends without a review",
      gate_while([{"id": 100, "status": "completed"}]) == 1 and clock["sleeps"] == 0)
check("gate stops waiting when the review run ends mid-wait without a review",
      gate_while(running, finish_after=2) == 1 and clock["sleeps"] == 2)
check("a failed lookup mid-wait does not end the wait",
      gate_while(running, error_on=1, review_after=3) == 0 and clock["sleeps"] == 3)
check("gate stops waiting at the deadline",
      gate_while(running) == 1 and clock["sleeps"] == lr.REVIEW_WAIT_SECONDS // lr.REVIEW_POLL_SECONDS)

# forge-cli#90 (38cba12): the gate waited for the head's review run, which then stopped at the usage limit.
LIMIT_NOTE = [{"title": "Review usage limit", "message": "The Factory usage limit stopped the reviewer, so this commit "
               "has no review yet. This is not a review verdict. The limit resets at 2026-11-27T04:50Z. The scheduled "
               "review retry re-runs this job after the reset; re-run it by hand to go sooner."}]
SPLIT_JOBS = [{"id": 31, "name": "review / review", "conclusion": "failure"},
              {"id": 30, "name": "review / reviewer", "conclusion": "failure"}]
URL = "https://github.com/o/r/actions/runs/100"
stopped = [{"id": 100, "status": "completed", "conclusion": "failure", "html_url": URL},
           {"id": 200, "status": "in_progress"}]


def gate_output(runs, **events):
    out = io.StringIO()
    with redirect_stdout(out):
        code = gate_while(runs, **events)
    return code, out.getvalue()


def finish_stopped(seconds):
    fake_sleep(seconds)
    if clock["sleeps"] == 1:
        state["runs"] = stopped


state.update({"jobs": SPLIT_JOBS, "notes": {30: LIMIT_NOTE, 31: [{"title": "No review", "message": "x"}]}})
lr.time = types.SimpleNamespace(monotonic=lambda: clock["now"], sleep=finish_stopped)
code, out = gate_output(running)
lr.time = types.SimpleNamespace(monotonic=lambda: clock["now"], sleep=fake_sleep)
check("a gate whose awaited review run stops at the usage limit says so, with the reset, and fails",
      code == 1 and clock["sleeps"] == 1
      and "Review stopped at the usage limit; it re-runs after 2026-11-27T04:50Z." in out and URL in out
      and "No completed review" not in out)
state["jobs"] = [{"id": 30, "name": "review / review", "conclusion": "failure"}]
code, out = gate_output(stopped)
check("the same for a review run from before the split (the stop is on the review job)",
      code == 1 and "Review stopped at the usage limit; it re-runs after 2026-11-27T04:50Z." in out)
state["notes"] = {30: [{"title": "Review usage limit", "message": "The reset time was not reported."}]}
code, out = gate_output(stopped)
check("a usage-limit stop without a reset time still says so", code == 1
      and "Review stopped at the usage limit; it re-runs after the reset (the reset time was not reported)." in out)
state["notes"] = {30: [{"title": "", "message": "Process completed with exit code 1."}]}
code, out = gate_output(stopped)
check("a review run that failed otherwise is named, with its run and the job to re-run, and the gate fails",
      code == 1 and "its review run ended as failure without posting one" in out and URL in out
      and "`review / reviewer` job" in out and "usage limit" not in out)
state["jobs_error"] = True
code, out = gate_output(stopped)
check("a failed lookup of why the review stopped keeps the plain message and fails",
      code == 1 and "No completed review for abcdef1 yet." in out and "cannot look up why" in out)
state["jobs_error"] = False
state["notes"] = {30: LIMIT_NOTE}
code, out = gate_output([{"id": 200, "status": "in_progress"}])
check("with no review run of the head at all, the plain message stays", code == 1 and "No completed review" in out)
state["runs"], state["reviews"] = stopped, REVIEWED
check("a review that lands after a usage-limit stop (the retry) passes the gate", exit_code(lr.gate) == 0)

# Same head, draft then ready: the draft run's gate must never pass before the ready run's review lands.
os.environ["PR_DRAFT"] = "true"
code, out = gate_output([{"id": 200, "status": "in_progress"}])
check("a draft run's gate on an unreviewed head fails and says the PR was a draft, not skipped or passed",
      code == 1 and "the PR was a draft when this run started" in out)
check("a draft run's gate waits for the ready run of the same head and passes only on its review",
      gate_while(running, review_after=2) == 0 and clock["sleeps"] == 2)
check("a draft run's gate fails when the ready run of the same head ends without a review",
      gate_while(running, finish_after=2) == 1)
del os.environ["PR_DRAFT"]
state["reviews"] = []
code, out = gate_output([{**stopped[0], "run_attempt": 10}, stopped[1]])
check("a stop past the retry's attempt cap says to re-run it by hand", code == 1
      and "after 10 attempts, so it is not re-run again" in out and "`review / reviewer`" in out)
# The API lists runs in any order; the newest one (highest id) is the head's latest review.
OTHER = {"id": 150, "status": "completed", "conclusion": "failure", "html_url": URL.replace("100", "150")}
state.update({"jobs": {100: [{"id": 30, "name": "review / reviewer", "conclusion": "failure"}],
                       150: [{"id": 32, "name": "review / reviewer", "conclusion": "failure"}]},
              "notes": {30: LIMIT_NOTE, 32: [{"title": "", "message": "Process completed with exit code 1."}]}})
code, out = gate_output([stopped[0], OTHER, stopped[1]])
check("the newest review run decides: a later plain failure after a usage-limit stop",
      code == 1 and "ended as failure" in out and "runs/150" in out and "usage limit" not in out)
state["notes"] = {30: [{"title": "", "message": "Process completed with exit code 1."}], 32: LIMIT_NOTE}
code, out = gate_output([OTHER, stopped[0], stopped[1]])
check("the newest review run decides: a later usage-limit stop after a plain failure",
      code == 1 and "Review stopped at the usage limit" in out and "runs/150" in out)
# factory-loop#37: at --auto low the exec stops when the model tries a blocked action; run_reviewer.sh marks it.
BLOCKED_NOTE = [{"title": "Review blocked an action", "message": "The reviewer tried an action ..."}]
state.update({"jobs": [{"id": 30, "name": "review / reviewer", "conclusion": "failure"}], "notes": {30: BLOCKED_NOTE}})
code, out = gate_output(stopped)
check("a review run stopped at a blocked action fails the gate and says so, not as a verdict or a usage limit",
      code == 1 and "its reviewer tried an action that its permissions block" in out and URL in out
      and "not a review verdict" in out and "`review / reviewer` job" in out and "usage limit" not in out)
state["notes"] = {30: LIMIT_NOTE + BLOCKED_NOTE}
code, out = gate_output(stopped)
check("a usage-limit mark wins over a blocked-action mark", code == 1 and "Review stopped at the usage limit" in out)
state.update({"jobs": [], "notes": {}})

# factory-loop#76: a stale draft-open run of a reviewed head was re-run; its reviewer ended cancelled again.
os.environ.update({"REVIEW_RUN_FINISHED": "false", "STATE_RESULT": "success", "REVIEWER_RESULT": "cancelled"})
NEWER = {"id": 300, "status": "completed", "conclusion": "success", "html_url": URL.replace("100", "300")}
state["runs"], state["reviews"] = [NEWER, {"id": 200, "status": "in_progress"}], REVIEWED
check("a run whose reviewer did not finish passes the gate when the head already has a review",
      exit_code(lr.gate) == 0)
NODES[0]["isResolved"] = False
check("... but not while a blocking thread is open", exit_code(lr.gate) == 1)
NODES[0]["isResolved"] = True
code, out = gate_output([{"id": 100, "status": "completed", "conclusion": "failure", "html_url": URL},
                         {"id": 200, "status": "in_progress"}])
check("an unreviewed head whose newest review run is this unfinished one fails, naming this run",
      code == 1 and "this run's review did not finish (state job success, reviewer job cancelled" in out
      and "runs/200" in out and "It is the newest review run of abcdef1" in out)
code, out = gate_output([{**NEWER, "conclusion": "failure"}, {"id": 200, "status": "in_progress"}])
check("an unreviewed head with a newer review run fails, naming that run instead of this one",
      code == 1 and "runs/300" in out and "this run's review" not in out)
state["own_event"] = "pull_request_review"
code, out = gate_output([{"id": 100, "status": "completed", "conclusion": "failure", "html_url": URL}])
check("a gate-only run whose state job failed is not counted as a review run of the head",
      code == 1 and "runs/100" in out and "this run's review" not in out)
del state["own_event"]
os.environ["REVIEWER_RESULT"] = "failure"
state.update({"jobs": {200: [{"id": 40, "name": "review / reviewer", "conclusion": "failure"}]},
              "notes": {40: BLOCKED_NOTE}})
code, out = gate_output([{"id": 100, "status": "completed", "conclusion": "failure", "html_url": URL},
                         {"id": 200, "status": "in_progress"}])
check("this run's own reviewer stopped at a blocked action: the gate says so and names this run",
      code == 1 and "its reviewer tried an action that its permissions block" in out and "runs/200" in out)
state.update({"jobs": [], "notes": {}})
os.environ["REVIEWER_RESULT"] = "cancelled"
# A cancelled draft-open run keeps its draft snapshot after the PR was marked ready.
os.environ["PR_DRAFT"] = "true"
code, out = gate_output([{**NEWER, "conclusion": "failure"}, {"id": 200, "status": "in_progress"}])
check("a cancelled draft run of a head whose newer ready run failed names that run, not the draft advice",
      code == 1 and "runs/300" in out and "was a draft" not in out and "this run's review" not in out)
code, out = gate_output([{"id": 100, "status": "completed", "conclusion": "failure", "html_url": URL},
                         {"id": 200, "status": "in_progress"}])
check("a cancelled draft run with only older runs of the head keeps the draft advice",
      code == 1 and "the PR was a draft when this run started" in out and "runs/100" not in out)
del os.environ["PR_DRAFT"]
for name in ("REVIEW_RUN_FINISHED", "STATE_RESULT", "REVIEWER_RESULT"):
    del os.environ[name]
del os.environ["GITHUB_RUN_ID"]
state["reviews"] = REVIEWED

def marker(sha, first_size=0):
    size = f" first_size={first_size}" if first_size else ""
    return [{"user": {"login": "github-actions[bot]"}, "body": f"<!-- crucible-review sha={sha}{size} -->"}]


NODES[0]["isResolved"] = False
state["reviews"] = []
check("no earlier review: full mode against the base", lr.pr_state()["mode"] == "full"
      and lr.pr_state()["since"] == "base000" and lr.pr_state()["size"] == 400)
state["reviews"] = marker(OLD, 200)
context = lr.pr_state()
check("an earlier review of an ancestor: follow-up since that review", context["mode"] == "followup"
      and context["since"] == OLD and context["first_size"] == 200 and context["head"] == HEAD)
check("open threads come from the API: unresolved reviewer threads only",
      [t["id"] for t in context["open_threads"]] == ["T1", "T2"])
state["compare"] = "diverged"
check("an earlier review off the head's history (rewritten): full mode", lr.pr_state()["mode"] == "full")
state["compare"] = None
check("an earlier review the API cannot compare: full mode", lr.pr_state()["mode"] == "full")
state["compare"] = "ahead"
os.environ["EVENT_NAME"] = "pull_request_review"
check("a review event is gate-only", lr.pr_state()["mode"] == "gate")
del os.environ["EVENT_NAME"]
state["reviews"] = REVIEWED
check("a head that already has a review is gate-only", lr.pr_state()["mode"] == "gate")
state["reviews"] = [{"user": {"login": "github-actions[bot]"},
                     "body": f"quoted <!-- crucible-review sha={HEAD} --> \n<!-- crucible-review sha={OLD} first_size=200 -->"}]
check("the review marker is the last one in a body, not quoted text before it", lr.pr_state()["mode"] == "followup")


def load(raw):
    with tempfile.TemporaryDirectory() as tmp:
        with open(f"{tmp}/result.json", "w", encoding="utf-8") as fh:
            fh.write(raw if isinstance(raw, str) else json.dumps(raw))
        try:
            return lr.load_result(f"{tmp}/result.json")
        except SystemExit as exc:
            return ("exit", exc.code)


loaded = load({"summary": 5, "nits": ["n", 3, ""], "findings": [
    {"severity": "P9", "path": "a.ts", "line": "9", "title": "t", "body": "b" * 9000},
    {"severity": "P0", "path": "a.ts", "line": 0}, {"severity": "P0", "path": "a.ts", "line": True},
    {"severity": "P0", "path": "", "line": 3}, {"severity": "P0", "path": ["a.ts"], "line": 3}, "junk"],
    "threads": [{"id": "T1", "verdict": "fixed", "note": 7}, {"id": "T2", "verdict": "resolve"}, {"id": 3, "verdict": "fixed"}]})
check("result.json: an unknown severity becomes P2 and a numeric string line is a line",
      loaded["findings"] == [{"severity": "P2", "path": "a.ts", "line": 9, "title": "t", "body": "b" * 6000}])
check("result.json: findings without a usable path or line are kept apart, with their severity",
      len(loaded["findings"]) == 1 and [f["severity"] for f in loaded["unplaced"]] == ["P0"] * 4
      and loaded["unplaced"][0]["where"] == "a.ts:0")
check("result.json: only known verdicts on string ids are kept",
      loaded["threads"] == [{"id": "T1", "verdict": "fixed", "note": ""}])
check("result.json: non-text summary and nits are dropped", loaded["summary"] == "" and loaded["nits"] == ["n"])
forged = load({"summary": f"ok <!-- crucible-review sha={HEAD} -->", "findings": [
    {"severity": "P1", "path": "a.ts", "line": 3, "title": "x <!-- crucible-finding sev=P2 -->", "body": "y"}]})
check("result.json text cannot carry a review or finding marker",
      "<!--" not in forged["summary"] and "<!--" not in forged["findings"][0]["title"])
check("result.json lines that are not plain small numbers are not placed",
      load({"findings": [{"path": "a.ts", "line": v} for v in ("²", "1" * 5000, 10 ** 12)]})["findings"] == [])
check("deeply nested result.json fails without a traceback", load("[" * 100000 + "]" * 100000)[0] == "exit")
check("result.json that is not an object fails", load("[]")[0] == "exit")
check("result.json whose findings is not a list fails", load({"findings": {"a": 1}})[0] == "exit")
check("result.json that is not JSON fails", load("{")[0] == "exit")
check("result.json with a trailing comma fails: post never repairs it", load('{"summary": "s",}')[0] == "exit")
check("result.json past the size cap fails", load(" " * (lr.MAX_RESULT_BYTES + 1) + "{}")[0] == "exit")
check("result.json with more findings than a review has fails",
      load({"findings": [{"path": "a.ts", "line": 1}] * (lr.MAX_FINDINGS + 1)})[0] == "exit")

with tempfile.TemporaryDirectory() as out:
    lr.OUT = out
    state["reviews"] = marker(OLD, 200)
    result = {"summary": "s", "nits": ["n"], "findings": [{"severity": "P1", "path": "a.ts", "line": 9, "title": "x", "body": "y"}],
              "threads": [{"id": "T1", "verdict": "fixed"}, {"id": "T2", "verdict": "not_fixed", "note": "still there"},
                          {"id": "T3", "verdict": "accepted", "note": "follow-up #12"}, {"id": "T4", "verdict": "fixed"},
                          {"id": "nope", "verdict": "fixed"}]}
    # A context.json left by the review job is not read: it claims Nazar's thread T4 is open and another head.
    json.dump({"mode": "full", "head": "f" * 40, "size": 1, "first_size": 1,
               "open_threads": [{"id": "T4", "comment_id": 4, "path": "a.ts", "line": 3}]}, open(f"{out}/context.json", "w"))
    json.dump(result, open(f"{out}/result.json", "w"))
    calls.clear()
    lr.post()
    replies = [c for c in calls if c[0] == "POST" and c[1].endswith("/replies")]
    resolves = [c for c in calls if c[0] == "graphql" and c[1] == "mutation"]
    reviews = [c for c in calls if c[0] == "POST" and c[1].endswith("/reviews")]
    check("one reply per open reviewer thread with a verdict; others are ignored",
          [c[1].split("/")[-2] for c in replies] == ["1", "2"])
    check("a fixed thread is resolved; a resolved, foreign or unknown thread is not touched",
          [c[2]["id"] for c in resolves] == ["T1"])
    check("one review is posted with inline findings", len(reviews) == 1 and len(reviews[0][2]["comments"]) == 1)
    body = reviews[0][2]["body"]
    check("the review is on the event's head, not context.json's", reviews[0][2]["commit_id"] == HEAD)
    check("review body carries the sha marker", f"<!-- crucible-review sha={HEAD} first_size=200 -->" in body)
    check("scope warning when the PR grew past 1.5x", "Scope warning" in body)
    check("nits stay in the body", "Non-blocking nits" in body)

    NODES[2]["isResolved"] = False
    calls.clear()
    lr.post()
    resolves = [c for c in calls if c[0] == "graphql" and c[1] == "mutation"]
    check("an accepted reason resolves the thread", [c[2]["id"] for c in resolves] == ["T1", "T3"])

    state["reject_inline"] = True
    calls.clear()
    code = exit_code(lr.post)
    files = [c for c in calls if c[1].endswith("/pulls/7/comments") and c[2].get("subject_type") == "file"]
    reviews = [c for c in calls if c[0] == "POST" and c[1].endswith("/reviews")]
    check("422 fallback posts a line outside the diff as a file thread", code == 0 and len(files) == 1)
    check("file-thread fallback keeps the sha marker", "crucible-review sha=" in reviews[-1][2]["body"])

    state["reject_file"] = True
    calls.clear()
    code = exit_code(lr.post)
    reviews = [c for c in calls if c[0] == "POST" and c[1].endswith("/reviews")]
    last = reviews[-1][2]["body"]
    check("an unthreadable blocking finding fails the run", code not in (0, None))
    check("an unthreadable blocking finding leaves the head unreviewed", "crucible-review sha=" not in last
          and "could not be posted as threads" in last)

    result["findings"][0]["severity"] = "P2"
    json.dump(result, open(f"{out}/result.json", "w"))
    code = exit_code(lr.post)
    reviews = [c for c in calls if c[0] == "POST" and c[1].endswith("/reviews")]
    check("an unthreadable P2 finding goes to the body and does not block", code == 0
          and "crucible-review sha=" in reviews[-1][2]["body"])

    state["resolve_forbidden"] = True
    state["reject_inline"] = False
    calls.clear()
    code = exit_code(lr.post)
    reviews = [c for c in calls if c[0] == "POST" and c[1].endswith("/reviews")]
    check("a failed resolve still posts the review, then fails the run", len(reviews) == 1 and code not in (0, None))
    state["resolve_forbidden"] = False

    state["reviews"] = REVIEWED
    calls.clear()
    check("a head that got its review meanwhile posts nothing",
          exit_code(lr.post) == 0 and not any(c[0] == "POST" and "/graphql" not in c[1] for c in calls))
    state["reviews"] = marker(OLD, 200)

    def post_unplaced(severity):
        json.dump({"summary": "s", "findings": [{"severity": severity, "path": "a.ts", "line": "9-12",
                                                 "title": "bad line", "body": "y"}]}, open(f"{out}/result.json", "w"))
        calls.clear()
        code = exit_code(lr.post)
        return code, [c[2]["body"] for c in calls if c[0] == "POST" and c[1].endswith("/reviews")]

    code, bodies = post_unplaced("P1")
    check("a blocking finding without a usable line fails the run and leaves the head unreviewed",
          code not in (0, None) and len(bodies) == 1 and "crucible-review sha=" not in bodies[0]
          and "`a.ts:9-12` bad line" in bodies[0] and "P1 1" in bodies[0])
    code, bodies = post_unplaced("P2")
    check("a P2 finding without a usable line goes to the body and does not block",
          code == 0 and "crucible-review sha=" in bodies[0] and "bad line" in bodies[0])

    os.remove(f"{out}/result.json")
    check("missing result.json fails the job", exit_code(lr.post) not in (0, None))

with tempfile.TemporaryDirectory() as repo:
    def run_git(*args):
        return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, check=True).stdout.strip()

    run_git("init", "-q")
    run_git("config", "user.email", "t@example.com")
    run_git("config", "user.name", "t")
    run_git("config", "commit.gpgsign", "false")
    open(f"{repo}/a.ts", "w").write("one\n")
    run_git("add", "a.ts")
    run_git("commit", "-qm", "base")
    base = run_git("rev-parse", "HEAD")
    open(f"{repo}/a.ts", "w").write("one\ntwo\n")
    run_git("commit", "-qam", "head")
    PULL["base"]["sha"], os.environ["HEAD_SHA"] = base, run_git("rev-parse", "HEAD")
    state["reviews"], lr.OUT, cwd = [], f"{repo}/.loop-review", os.getcwd()
    os.chdir(repo)
    try:
        out = io.StringIO()
        with redirect_stdout(out):
            lr.collect()
    finally:
        os.chdir(cwd)
        os.environ["HEAD_SHA"] = HEAD
    state["reviews"], state["compare"] = marker(base, 50), None
    os.environ["HEAD_SHA"] = run_git("rev-parse", "HEAD")
    os.chdir(repo)
    try:
        failed_compare = io.StringIO()
        with redirect_stdout(failed_compare):
            lr.collect()
    finally:
        os.chdir(cwd)
        os.environ["HEAD_SHA"], state["compare"] = HEAD, "ahead"
    check("collect prints only the mode when the compare fails", failed_compare.getvalue() == "full\n")
    written = json.load(open(f"{repo}/.loop-review/context.json"))
    check("collect prints the mode and writes the context, diff and prompt", out.getvalue().strip() == "full"
          and written["mode"] == "full" and written["head"] != HEAD and written["diff_scope"] == "whole_pr"
          and "+two" in open(f"{repo}/.loop-review/diff.patch").read()
          and "(full)" in open(f"{repo}/.loop-review/prompt.md").read())

    # factory-loop#33: a follow-up after the PR merged its base branch reviewed the base's commits too.
    def write(name, content):
        open(f"{repo}/{name}", "w").write(content)
        run_git("add", name)

    def followup(reviewed, base_tip):
        PULL["base"]["sha"], os.environ["HEAD_SHA"] = base_tip, run_git("rev-parse", "HEAD")
        state["reviews"] = marker(reviewed, 50)
        os.chdir(repo)
        try:
            with redirect_stdout(io.StringIO()) as mode:
                lr.collect()
        finally:
            os.chdir(cwd)
            os.environ["HEAD_SHA"] = HEAD
        return (mode.getvalue().strip(), json.load(open(f"{repo}/.loop-review/context.json"))["diff_scope"],
                open(f"{repo}/.loop-review/diff.patch").read())

    reviewed = run_git("rev-parse", "HEAD")
    write("a.ts", "one\ntwo\nthree\n")
    run_git("commit", "-qm", "pr: three")
    mode, scope, diff = followup(reviewed, base)
    check("a follow-up without a base merge reviews the commits since the review",
          (mode, scope) == ("followup", "since_review") and "+three" in diff and "+two" not in diff)

    reviewed = run_git("rev-parse", "HEAD")
    run_git("checkout", "-q", "-b", "upstream", base)
    write("b.ts", "from the base\n")
    run_git("commit", "-qm", "base: b")
    base_tip = run_git("rev-parse", "HEAD")
    run_git("checkout", "-q", "-")
    write("a.ts", "one\ntwo\nthree\nfour\n")
    run_git("commit", "-qm", "pr: four")
    mode, scope, diff = followup(reviewed, base_tip)
    check("a follow-up after the base moved on without a merge reviews only the PR's commits",
          (mode, scope) == ("followup", "since_review") and "+four" in diff and "b.ts" not in diff
          and "+three" not in diff)

    reviewed = run_git("rev-parse", "HEAD")
    run_git("merge", "-q", "--no-commit", "--no-ff", "upstream")
    write("a.ts", "one\ntwo\nthree\nfour\nfive\n")
    run_git("commit", "-qm", "merge the base, with an edit")
    write("a.ts", "one\ntwo\nthree\nfour\nfive\nsix\n")
    run_git("commit", "-qm", "pr: six")
    mode, scope, diff = followup(reviewed, base_tip)
    check("a follow-up after merging the base reviews the PR's changes, edits in the merge too, not the base's commits",
          (mode, scope) == ("followup", "since_review") and "+five" in diff and "+six" in diff
          and "b.ts" not in diff and "+four" not in diff)

    real_git = lr.git

    def fake_git(*args):
        if args[0] == "merge-tree":
            return subprocess.CompletedProcess(args, 129, "", "error: unknown option `write-tree'")
        if args[:2] == ("merge-base", "--all") and state.get("criss_cross"):
            found = real_git(*args)
            return subprocess.CompletedProcess(args, 0, found.stdout + reviewed + "\n", "")
        return real_git(*args)

    lr.git = fake_git
    try:
        with redirect_stderr(io.StringIO()) as note:
            mode, scope, diff = followup(reviewed, base_tip)
        check("a merge-tree that fails (old git) reviews the whole PR diff and names the cause",
              (mode, scope) == ("followup", "whole_pr") and "+three" in diff and "b.ts" not in diff
              and "needs git 2.38" in note.getvalue() and "write-tree" in note.getvalue())
        state["criss_cross"] = True
        with redirect_stderr(io.StringIO()) as note:
            mode, scope, diff = followup(reviewed, base_tip)
        check("more than one merge base reviews the whole PR diff",
              (mode, scope) == ("followup", "whole_pr") and "2 merge bases" in note.getvalue())
    finally:
        lr.git = real_git
        state.pop("criss_cross", None)

    reviewed = run_git("rev-parse", "HEAD")
    run_git("checkout", "-q", "upstream")
    write("a.ts", "one\nTWO\n")
    write("c.ts", "more from the base\n")
    run_git("commit", "-qm", "base: conflicting a, c")
    base_tip = run_git("rev-parse", "HEAD")
    run_git("checkout", "-q", "-")
    subprocess.run(["git", "-C", repo, "merge", "-q", "upstream"], capture_output=True, check=False)
    write("a.ts", "one\nTWO\nthree\nfour\nfive\nsix\n")
    run_git("commit", "-qm", "merge the base, resolved")
    with redirect_stderr(io.StringIO()) as note:
        mode, scope, diff = followup(reviewed, base_tip)
    check("a follow-up after a conflicting base merge reviews the whole PR diff and says so",
          (mode, scope) == ("followup", "whole_pr") and "+three" in diff and "b.ts" not in diff
          and "c.ts" not in diff and "conflicts" in note.getvalue())

# The split that keeps PR code away from the write token, read from the workflow itself.
workflow = open(os.path.join(os.path.dirname(__file__), "..", ".github", "workflows", "loop-review.yml")).read()
reviewer_job, review_job = workflow.split("\n  reviewer:\n", 1)[1].split("\n  review:\n", 1)
check("the reviewer job has no write permission", ": write" not in reviewer_job and "permissions:" in reviewer_job)
check("the review job keeps its id (check review / review), needs the reviewer and runs even in a cancelled run",
      "needs: [state, reviewer]" in review_job and "if: |\n      always() && " in review_job)
checkouts = review_job.split("uses: actions/checkout@")[1:]
check("the review job checks out only factory-loop and never gets the Factory key",
      len(checkouts) == 1 and "repository: crucibledx/factory-loop" in checkouts[0].split("- ")[0]
      and "pull_request.head.sha" not in review_job.split("env:", 1)[1].split("steps:", 1)[1]
      and "FACTORY_API_KEY" not in review_job)
finished_step = review_job.split("- name: Check the reviewer finished", 1)[1].split("\n      - ", 1)[0]
check("a cancelled run or an unfinished state or reviewer job is handed to the gate, which still runs",
      "always() && (cancelled() || needs.state.result != 'success' ||\n"
      "          (needs.reviewer.result != 'success' && needs.reviewer.result != 'skipped'))" in finished_step
      and 'echo "REVIEW_RUN_FINISHED=false" >> "$GITHUB_ENV"' in finished_step and "exit 1" not in finished_step
      and "if: always()" in review_job.split("uses: actions/checkout@", 1)[1].split("\n      - ", 1)[0])
check("the artifact is downloaded before factory-loop is checked out",
      review_job.index("name: Download the review") < review_job.index("uses: actions/checkout@"))
check("the reviewer job sets up the resolved toolchain without lifecycle scripts, never the Bun-only steps",
      "setup-bun" not in reviewer_job and "uses: ./.factory-loop/.github/actions/setup-toolchain" in reviewer_job
      and 'ignore-scripts: "true"' in reviewer_job)
check("the .factory-loop checkout leaves the workspace after its last use and before the Review",
      'run: mv .factory-loop "$RUNNER_TEMP/factory-loop"' in reviewer_job
      and reviewer_job.index("id: collect") < reviewer_job.index("mv .factory-loop")
      and reviewer_job.index("uses: ./.factory-loop/.github/actions/setup-toolchain")
      < reviewer_job.index("mv .factory-loop") < reviewer_job.index("- name: Review")
      and 'bash "$RUNNER_TEMP/factory-loop/review/run_reviewer.sh"' in reviewer_job
      and "LOOP_STANDARDS: ${{ runner.temp }}/factory-loop/" in reviewer_job)
review_step = reviewer_job.split("- name: Review\n", 1)[1].split("\n      - ", 1)[0]
check("the Review step hands run_checks to run_reviewer.sh, which picks --auto low or medium from it",
      "LOOP_RUN_CHECKS: ${{ inputs.run_checks }}" in review_step.split("run: |", 1)[0])

# Drafts are decided from the PR's state when the run starts, never from the event payload, which can be stale.
state_job = workflow.split("\n  state:\n", 1)[1].split("\n  reviewer:\n", 1)[0]
callers = [open(os.path.join(os.path.dirname(__file__), "..", *p)).read() for p in
           ((".github", "workflows", "self-review.yml"), ("templates", "repo", ".github", "workflows", "crucible-loop.yml"))]
check("no workflow decides on the payload's draft flag, so a stale payload cannot skip the review",
      all("pull_request.draft" not in text for text in [workflow] + callers))
check("the reviewer runs only when the state job read the PR as ready",
      "needs: state" in reviewer_job
      and "if: github.event_name == 'pull_request' && needs.state.outputs.draft == 'false'" in reviewer_job)
check("the review job never skips a draft: its gate runs, told the PR was a draft, and it fails without the state",
      "needs: [state, reviewer]" in review_job and "outputs.draft" not in review_job.split("runs-on:", 1)[0]
      and "PR_DRAFT: ${{ needs.state.outputs.draft }}" in review_job
      and "run: python3 .factory-loop/review/loop_review.py gate" in review_job.split("- name: Gate", 1)[1]
      and review_job.split("- name: Gate", 1)[1].count("if:") == 1
      and "if: always()\n        run: python3 .factory-loop/review/loop_review.py gate" in review_job
      and "needs.state.result != 'success'" in review_job.split("- name: Check the reviewer finished", 1)[1]
      .split("run:", 1)[0])
state_step = "\n".join(line.strip() for line in state_job.split("run: |\n", 1)[1].splitlines())


def run_state(is_draft, payload_draft, gh_status=0):
    """The state job's step as written, with a fake gh answering for the PR and an event payload of its own."""
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(f"{tmp}/bin")
        with open(f"{tmp}/bin/gh", "w") as fh:
            fh.write(f'#!/bin/sh\necho "$*" > "{tmp}/gh-args"\necho {"true" if is_draft else "false"}\n'
                     f"exit {gh_status}\n")
        os.chmod(f"{tmp}/bin/gh", 0o755)
        with open(f"{tmp}/event.json", "w") as fh:
            json.dump({"pull_request": {"number": 7, "draft": payload_draft}}, fh)
        open(f"{tmp}/out", "w").close()
        env = {"PATH": f"{tmp}/bin:" + os.environ["PATH"], "GITHUB_OUTPUT": f"{tmp}/out",
               "GITHUB_EVENT_PATH": f"{tmp}/event.json", "REPO": "o/r", "PR": "7", "GH_TOKEN": "x"}
        done = subprocess.run(["bash", "-eo", "pipefail", "-c", state_step], env=env, capture_output=True, text=True)
        args = open(f"{tmp}/gh-args").read() if os.path.exists(f"{tmp}/gh-args") else ""
        return done.returncode, open(f"{tmp}/out").read(), args


code, out, args = run_state(is_draft=False, payload_draft=True)
check("a stale draft payload on a PR already marked ready reads as ready, so it is reviewed",
      code == 0 and out == "draft=false\n" and args.split() == ["pr", "view", "7", "--repo", "o/r", "--json",
                                                                 "isDraft", "--jq", ".isDraft"])
code, out, _ = run_state(is_draft=True, payload_draft=False)
check("a PR that is a draft when the run starts reads as a draft, so the reviewer is skipped", code == 0 and out == "draft=true\n")
code, out, _ = run_state(is_draft=False, payload_draft=False, gh_status=1)
check("a failed state lookup fails the state job instead of reading as ready or draft", code != 0)

os.environ.pop("LOOP_REVIEW_PROMPT", None)
default_prompt = lr.render_prompt("full", run_checks=False)
checks_prompt = lr.render_prompt("full", run_checks=True)
check("the default prompt forbids running repository code",
      "Do not run the repository's code" in default_prompt and "## Running checks" not in default_prompt)
check("run_checks allows the loop contract's checks instead",
      "## Running checks" in checks_prompt and "Do not run the repository's code" not in checks_prompt)
check("the run_checks prompt names the resolved toolchain",
      "The resolved toolchain (from .factory/toolchain.json or the repo's files):" in checks_prompt
      and "Stack:" in checks_prompt and "test:" in checks_prompt)


class FakeProc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


with mock.patch.object(lr.subprocess, "run", return_value=FakeProc(1, "stack must be one of x")):
    failed_prompt = lr.render_prompt("full", run_checks=True)
check("a failed resolution is reported in the prompt, never fatal",
      "The toolchain could not be resolved: stack must be one of x" in failed_prompt)
with mock.patch.object(lr.subprocess, "run", side_effect=subprocess.TimeoutExpired("toolchain.py", 30)):
    timeout_prompt = lr.render_prompt("full", run_checks=True)
check("a resolution timeout is reported in the prompt, never fatal",
      "could not be resolved" in timeout_prompt)
with mock.patch.object(lr.subprocess, "run", side_effect=OSError("no python")):
    oserror_prompt = lr.render_prompt("full", run_checks=True)
check("a resolution that cannot start is reported in the prompt, never fatal",
      "could not be resolved" in oserror_prompt)
check("no placeholder is left in either prompt", "{{" not in default_prompt + checks_prompt)
org_rules = open(lr.ORG_RULES_PATH, encoding="utf-8").read().strip()
check("both prompts carry the org rules, so the reviewer needs nothing from the private hq repo",
      all(org_rules in p for p in (default_prompt, checks_prompt))
      and all(rule in " ".join(org_rules.split()) for rule in (
          "wins on conflict", "bun build --compile", "Ember", "No rewrites", "Complete, don't compete", "MIT", "assetkit",
          "light and dark", "bun.lock", "feat(v0.x.y)", "web and forge-skills-starter `v0.x.y: ...`", "semver",
          "annotated tags", "manual", "homebrew-tap", "scoop-bucket", "never push to `main`", "never merge",
          "acceptance contract")))
rule_items = org_rules.split("\n- ")[1:]
check("every org rule carries a severity hint",
      rule_items and all(item.rstrip().endswith(("[P0]", "[P1]", "[P2]", "[nit]")) for item in rule_items))
agents_md = open(os.path.join(os.path.dirname(__file__), "..", "AGENTS.md"), encoding="utf-8").read()
check("neither the prompt nor AGENTS.md sends the reviewer to hq's AGENTS.md",
      all("don't try to read it" in p for p in (default_prompt, checks_prompt)) and "org-rules.md" in agents_md
      and all("reviewer can't" in line for line in agents_md.splitlines() if "crucibledx/hq" in line))

sys.exit(1 if failures else 0)
