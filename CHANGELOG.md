# Changelog

## Unreleased

- `loop-review`'s reviewer runs `droid exec --auto low` unless the caller sets `run_checks: true` (then `--auto
  medium`, as before). Without `run_checks` the reviewer never had to run repository code, and `--auto low` now
  enforces that: a prompt injection in a PR can no longer get a build, test or package script run in the job that
  holds `FACTORY_API_KEY`. A reviewer that tries a blocked command stops without a review; the reviewer job gets a
  "Review blocked an action" annotation, the gate's failure says it is not a review verdict, and the usage-limit
  retry never re-runs it (factory-loop#37).

## v0.9.1 - 2026-12-03

- `loop-review`'s `review / review` gate still runs when its run was cancelled or its state or reviewer job did not
  finish. It passes only if the head commit already has a review from another run and no blocking threads, and
  otherwise fails as before. Re-running a stale draft-open run of a reviewed head, as the old "Re-run the failed
  jobs" advice said, turned the required check red (seen on factory-loop#76). The failure now names the newest
  review run of the commit, this run only when it is the newest (factory-loop#79).

- `implement-spec` merges `origin/main` into a PR only when GitHub reports a conflict (`DIRTY`) or `main` carries a
  fix for a failing check, never only because the branch is `BEHIND`: each update dismisses Nazar's approval, turns
  auto-merge off and re-runs the review. After a conflict merge, the agent reports that the PR needs Nazar's
  re-approval (factory-loop#74).

- `loop-automerge` turns on auto-merge when GitHub refuses its direct merge of an approved, mergeable PR with "the base
  branch policy prohibits the merge" (`mergeStateStatus` can lag the policy), instead of failing the job. GitHub then
  merges once the policy is satisfied. Any other merge failure still fails the job (factory-loop#74, seen on
  crucibledx/ember#58).

- `loop-spec-merged` drops the `LOOP_GH_TOKEN` fallback: the spec dispatch gets its token only from the
  `crucible-smith` app (`SMITH_CLIENT_ID` variable and `SMITH_PRIVATE_KEY` secret), as every recent run already did.
  The `LOOP_GH_TOKEN` secret stays declared but is ignored, so a caller that still passes it explicitly keeps
  validating on `v0`; the declaration goes in `v1` (factory-loop#75).

## v0.9.0 - 2026-12-02

- `loop-review` decides whether a PR is a draft from the API when the run starts (new `state` job), not from the
  event payload. A payload that still said draft for a PR already marked ready, for example a push racing
  `gh pr ready`, skipped the reviewer, and re-running read the same payload, so the gate stayed red with no review
  (factory-loop#69). A draft skips only the reviewer; its `review / review` gate runs and fails while the head has no
  review, so a draft snapshot gone stale can never land a skipped, passing check after the real review. The
  template's and the self-review's `review` jobs drop their payload draft condition; repos
  with an existing `crucible-loop.yml` remove `&& !github.event.pull_request.draft` from its `review` job by hand.

- `loop-review`'s reviewer job checks its `result.json` with `post`'s own rules (`loop_review.py validate`, run by
  the new `review/run_reviewer.sh`) before uploading it. A file that fails, such as one with a trailing comma, gets
  exactly one rewrite by the reviewer, given the parser error; if it still fails, the job fails with that error.
  `post` stays strict and never repairs the file (factory-loop#70, seen on crucibledx/tundish#37).

## v0.8.1 - 2026-11-27

- `loop-ci`'s quality, test and build jobs and `loop-mention`/`loop-implement` move the `.factory-loop`
  checkout aside instead of deleting it, and restore it as the job's last step (always, once the move succeeded):
  the runner re-resolves the local composite action for its post phase (setup-bun's cache-save), so deleting it
  failed every job's cleanup with "Can't find 'action.yml'" (found in crucibledx/assets#34's CI). The quality
  job's move is skipped when no quality commands resolve, and `loop-review` restores its moved copy too. The
  repo's checks still never see factory-loop's files.

## v0.8.0 - 2026-11-27

- The repo template and the loop's docs catch up with the toolchain file (factory-loop#41): the template ships
  `toolchain.bun.example.json` and `toolchain.go.example.json` (`install.sh` never installs a declaration,
  since one overrides inference, but points at the examples), the loop contract template points at the resolved
  commands instead of naming Bun ones, the `acceptance-contract` skill's test example covers each stack, the
  `verifier` droid notes the declaration, the `ci.yml` template says when `ci / build` is required, and the
  README gains the per-repo migration notes. `test-toolchain.py` resolves both shipped examples.

- The toolchain resolver and the setup action know an `assets` stack (factory-loop#41): Bun for `bunx svgo` and a
  Git LFS pull, with `bash scripts/optimize-svgs.sh`, a `git diff --exit-code` gate and `bash
  scripts/check-lfs.sh` as quality and no test or build. Declared only, never inferred.
- `loop-ci`'s quality, test and build jobs, `loop-mention`, `loop-implement` and `loop-review`'s run_checks remove
  the `.factory-loop` checkout (moved aside in the review) before the repo's own commands run: a tree-wide check such
  as `prettier --check .` no longer fails on factory-loop's files (found in crucibledx/tundish#17's CI).

- `loop-review`'s `run_checks`, `loop-mention` and `loop-implement` set up the repo's toolchain the way
  `loop-ci` does (factory-loop#41): `scripts/toolchain.py` resolves `.factory/toolchain.json` or the inferred
  stack, and the `setup-toolchain` action installs it, loaded from factory-loop at a new `loop_ref` input (default
  `v0`). The review installs dependencies with `--ignore-scripts` (and never runs the repo's Makefile), as before,
  and its prompt names the resolved stack, runners and check commands. `loop-implement`'s `setup_bun` input is
  deprecated; false only skips the bun stack's setup.

## v0.7.0 — 2026-11-27

- `implement-spec`: after pushing to a draft PR, poll `gh pr view --json headRefOid` until it shows the pushed
  commit (every few seconds, give up with a clear error after about 60 seconds) before `gh pr ready`. GitHub lags
  after a push; marking ready against a stale head ran the review on the wrong commit.
- `loop-ci` runs each repo's toolchain, not just Bun (factory-loop#41). A new optional `.factory/toolchain.json`
  declares the `stack` (`bun`, `go` or `none`), the `os` runners the tests run on, and `checks` commands; without it
  the stack is inferred as before (`bun.lock` or `package.json` → `bun`, `go.mod` → `go`, otherwise `none`), so a
  Bun caller keeps its behavior with no edits. A new `resolve` job runs `scripts/toolchain.py`: an input the caller
  sets wins over the file, which wins over the stack's defaults; an input set to "" skips that check, and
  multiline commands still work, both as before the resolver. Tests run in one `test-lane (<os>)` per declared
  runner behind the `ci / test` gate, which fails unless every lane passed. Toolchain setup (Bun, or Go with
  `GOTOOLCHAIN=local`, `go mod download` and golangci-lint at the repo's `golangci-lint-version` make pin) moves
  into the composite action `.github/actions/setup-toolchain`, loaded from factory-loop at the new `loop_ref`
  input (default `v0`).

- `loop-review`: a follow-up review after the PR merged its base branch reviews only the PR's own changes since the
  last review, not the base's commits that the merge brought in (factory-loop#33). It compares the head with the
  reviewed commit merged with the same base commit (`git merge-tree --write-tree`, git 2.38 or later). When that
  merge conflicts, git is older, or the PR and the base have more than one merge base, the diff is the whole PR (what
  `gh pr diff` shows), the job log says why, and the review context's new `diff_scope` field says `whole_pr`;
  otherwise it is `since_review`. Follow-ups without a base merge are unchanged.
- `loop-review` gives the reviewer the org rules in its prompt (factory-loop#53). They live in
  `plugins/crucible-loop/skills/engineering-standards/org-rules.md`, which `collect` inlines; the prompt tells the
  reviewer not to read the private `crucibledx/hq`, whose `AGENTS.md` it could not fetch (HTTP 404). `AGENTS.md`
  points at the new file instead of hq.
- `loop-review`: when the head's review run stopped at the Factory usage limit, a gate-only run (a submitted review
  or a thread reply) says "Review stopped at the usage limit; it re-runs after <reset>" with a link to that run,
  instead of "No completed review" (factory-loop#52). When the review run ended otherwise without a review, the gate
  names its conclusion and links it. The gate still fails until a review sets the check. The `review` job now asks
  for `checks: read` to read the stop's annotation; the caller template already grants it, and this repo's
  self-review now does too. A caller without it fails to start, so add `checks: read` to its `permissions`.
- `scripts/problems.py` skips a report line nested more than 32 levels deep before parsing it, so it gives the same
  result on every Python version. Before, it relied on json's `RecursionError`, which Python 3.9 raises on deep input
  but 3.12 does not, so a deeply nested line was skipped on 3.9 and read on 3.12, and `test-problems.py` failed on
  the CI runner's 3.12. Integers longer than 4300 digits, which 3.11 and later refuse, are skipped on 3.9 too.
- Reusable workflows pin every directly referenced third-party action to a release commit and version comment.
  Checkout v7.0.1, setup-bun v2.2.0, JUnit report v6.7.1, and create-github-app-token v3.4.0 run on Node 24;
  droid-action v14 is the current composite release. Workflow inputs and the `@v0` caller interface are unchanged.
- The end-of-day summary (`loop-orchestrator`) has a "Problems" section: the day's problem reports from
  `~/crucible-agents/.workstream/problems.jsonl`, fixed and open, grouped by kind. `scripts/problems.py` prints it,
  checks each line against the format in hq `docs/workstream.md` and skips invalid ones. README step 7 follows the
  rule that every problem is reported to Root, fixed or not.
- `loop-review` keeps PR code away from the write token (factory-loop#37). The new `reviewer` job runs collect, the
  `run_checks` installs and `droid exec` with read-only permissions, and uploads `result.json` as an artifact. The
  `review` job (still the required `review / review` check) needs it, holds the write token, and checks out only
  factory-loop. It takes nothing from the reviewer job but `result.json`, which it schema-checks; a blocking finding
  without a usable file and line keeps the head unreviewed, as one that cannot be threaded does. The head, mode,
  size and open threads come from the API, not `context.json`, and thread verdicts apply only to the reviewer's
  open threads. It runs even in a cancelled run and then fails, as it does when the reviewer job did not finish, so
  the required check is never skipped. `loop-review-retry` re-runs the stopped `reviewer` job, and GitHub re-runs
  the gate after it. Callers don't change. With `run_checks`, PR code can still read `FACTORY_API_KEY` and shape the
  verdict, so the input stays off by default. factory-loop's own self-review still runs the PR's workflow and
  `review/` scripts with the write token, by design.
- factory-loop checks itself in CI: the new `checks` job (`self-checks.yml`) runs `scripts/check.sh` (every
  `scripts/test-*`, a pinned and checksum-verified `actionlint`, and every tracked JSON file) on each PR and on `main`,
  read-only and without secrets. `scripts/test-review.py` no longer depends on inherited `GITHUB_*` and `LOOP_*`
  variables, so it also passes inside Actions jobs and under the hosted reviewer.

## v0.6.0 — 2026-11-27

- The caller template's `review` job skips draft PRs (`!github.event.pull_request.draft`), and so does this repo's
  self review. Before, a PR opened as a draft and marked ready got two runs: the draft run's `review / review` was
  skipped inside `loop-review`, and GitHub could create that skipped check after the real review, so it became the
  check's newest result. Skipped counts as passed for rulesets and `loop-automerge`, so it hid the review's verdict,
  including a failing gate. Now a draft run reports only a skipped `review` check. `install.sh` keeps existing
  callers: add the condition to the `review` job's `if` by hand.
- `engineering-standards` holds Go to the same structure bar as TypeScript (implement and review stages): a
  domain-driven layout (context packages without I/O, thin adapters, imports pointing inward), soft size limits for
  files, functions and packages with their review severity, refactoring rules (when to extract a package, consumer-side
  interfaces, constructors), three test layers like forge-cli (unit, contract, e2e), and `make` as the task runner.
  Code implementing a framework's interface (Collector components) follows that framework's conventions. A new
  library-first rule for TypeScript and Go says when a library fits (MPL-2.0 now counts as compatible) and when to
  write your own; it replaces the two dependency rules in section 1. Section 6 names a Go context's interfaces as the
  mock boundary.
- `loop-review` has a `run_checks` input (default `false`). When it is on, the job installs the repo's toolchain
  before the review so the reviewer can run the checks in the repo's `.factory/loop-contract.md`: Bun (from
  `.bun-version`, else `package.json`) and the dependencies, without lifecycle scripts, when the repo has `bun.lock`;
  `actionlint` (checksum-verified) when the loop contract lists it. A failed install does not block the review, and
  the reviewer is told. This runs PR code in a job with `FACTORY_API_KEY` and a write token, so turn it on only where
  every PR author is trusted. Without it, the prompt now tells the reviewer not to run any repository code. Both
  checkouts move to `actions/checkout` v7.0.1 (Node 24), and every action in the job is pinned to a commit SHA.
- When the Factory usage limit stops the reviewer (`droid exec` 402), `loop-review` reports a "Review usage limit"
  error with the reset time instead of an unexplained failure. A new scheduled workflow in this repo,
  `loop-review-retry`, re-runs those review jobs (only the review job) across the org as the `crucible-smith` app
  once the limit has reset, so the PR gets its review without a manual re-run. The app's installation needs Actions
  write, Checks read and Pull requests read, and this repo needs `SMITH_CLIENT_ID` and `SMITH_PRIVATE_KEY`.
- README's multiplayer Slack caption follows the bridge's order: check, route, record, deliver to the workstream's
  relay, and only then acknowledge in the thread, with prefix routing ahead of the thread claim and the channel.

## v0.5.1 — 2026-11-26

- `loop-automerge` merges an approved PR directly when it is already mergeable (`CLEAN`, or `UNSTABLE` because a
  non-required check such as its own job is pending or failed), where GitHub refuses to turn on auto-merge. It merges
  only the approved head, and only once every required check of the base branch (rulesets and branch protection) has
  passed on it; while one is still pending it turns on auto-merge as before. The app token now also reads checks and
  commit statuses.
- README shows the multiplayer Slack diagram next to the delivery loop diagram, and the loop steps name the four
  workstreams (Root routes code work to Forge, Ember and Other). `AGENTS.md` keeps both diagrams in sync with
  `crucibledx/assets`.

## v0.5.0 — 2026-11-25

- New reusable `loop-ci` workflow for Bun repos: the format, lint and typecheck scripts that `package.json` defines,
  tests (`bun test --pass-with-no-tests` by default), and an optional build, with the repo's commands as inputs. It
  follows the repo's pinned Bun version and passes repos without `package.json` with a notice. The template ships a
  `ci.yml` caller and `scripts/install.sh` adds it.
- `loop-orchestrator` end-of-day summary has a usage per requester section (runs, agents, PRs) from the Slack ledger,
  read by `scripts/slack_usage.py`.
- `engineering-standards` has a Go section: layout, errors, package state, tests, and `golangci-lint`, each with a
  review severity.
- `loop-review`: the review gate waits (up to 40 minutes) for the head's review run still in progress instead of
  failing with "No completed review". The job needs `actions: read`.
- `loop-review` runs the review exec with `--auto medium`, without the write token or checkout credentials; a
  separate step posts the review.
- README shows the delivery loop diagram from `crucibledx/assets`; `AGENTS.md` keeps it in sync with the loop.

## v0.4.0 — 2026-11-10

- New `loop-automerge` workflow: auto-merge is on exactly while an allowed approver (default `NazarUsik`) has
  approved the current head, set by the `crucible-smith` app on every review and push. The template calls it, and
  ships `.github/CODEOWNERS` so rulesets can require that approval.
- `loop-spec-merged` authenticates as the `crucible-smith` GitHub App (`SMITH_CLIENT_ID` variable,
  `SMITH_PRIVATE_KEY` secret). `LOOP_GH_TOKEN` is now an optional fallback.
- App tokens use the app's client ID (`SMITH_CLIENT_ID` variable) instead of the deprecated `app-id` input of
  `actions/create-github-app-token`, pinned to the v3.3.0 commit.
- `implement-spec` writes `Closes #N` only when the PR finishes the issue and `Part of #N` when the work is split;
  `loop-orchestrator` closes split issues after their last PR merges.
- `loop-orchestrator` end-of-day and weekly summaries use a short Slack format: counts, Done, Needs you, Blocked,
  Next.

## v0.3.0 — 2026-11-09

- `implement-spec` owns the PR until CI and the review gate are green: batch fixes, direct thread replies, escalation
  rules instead of a fixed round limit, ~1,500-line PR budget.
- `spec-writer` sizes implementation milestones and skips evidence tooling unless asked.
- `loop-orchestrator` Workstream mode: one implementer agent per issue, WIP default 3.
- Template no longer calls `loop-implement` (deprecated; it never started a run).
- `engineering-standards` skill v1: org rules for scope, design, architecture, tests, style, and CI, each with a
  review severity. Read by the implementer, the local `code-reviewer` droid, and the PR review workflow.

## v0.2.0 — 2026-11-09

- `loop-review` v2: one consolidated review per push. The first review covers the whole PR; later reviews cover only
  new commits, judge every open finding (reply and resolve when fixed, reply "Not fixed" when not), and warn when the
  PR grew past 1.5x its first reviewed size.
- `loop-review` gates the merge: the check fails while P0/P1 reviewer threads are unresolved
  (`blocking_severities` input). Review submissions re-run only the gate, without a model call. The gate also fails while the checked-out commit has no completed review.
- New inputs `review_model` (default `openai-latest-balanced`), `reasoning_effort`, `blocking_severities`, `loop_ref`.
- factory-loop reviews its own PRs with the workflow from the PR branch (`self-review.yml`).
- Template: the `review` job also runs on `pull_request_review`.

## v0.1.1 — 2026-10-29

- Loop contract lives in `.factory/loop-contract.md` (an `AGENTS.md` `## Loop contract` section still works).
- `scripts/install.sh` adds the contract file and `specs/README.md`.
- Guard hook checks each part of a chained command separately, so `git push <branch> && gh pr create --base main` is
  no longer blocked.

## v0.1.0 — 2026-10-29

- Plugin marketplace `factory-loop` with plugin `crucible-loop`.
- Skills: `idea-discovery`, `spec-writer`, `acceptance-contract`, `implement-spec`, `loop-orchestrator`.
- Droids: `researcher`, `spec-reviewer-arch`, `spec-reviewer-product`, `code-reviewer`, `verifier`.
- Guard hook blocking pushes to `main`, force pushes, and PR merges.
- Reusable workflows: `loop-implement`, `loop-review`, `loop-mention`, `loop-spec-merged`.
- Per-repo templates and `scripts/install.sh`.
