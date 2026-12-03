# factory-loop

The Crucible delivery loop for [Factory Droid](https://factory.ai): an idea becomes a reviewed spec PR, and an approved
spec becomes a tested implementation PR. Shared by every `crucibledx` repo, so each repo only keeps what is specific to
it.

## How the loop works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://github.com/crucibledx/assets/raw/main/factory-loop/diagrams/dark/delivery-loop.svg">
  <img alt="Crucible delivery loop: board stages, Root routing code work to the Forge, Ember and Other workstreams, who acts at each stage, and how every problem reaches Root through problems.jsonl" src="https://github.com/crucibledx/assets/raw/main/factory-loop/diagrams/light/delivery-loop.svg">
</picture>

1. A request arrives in Slack. An idea goes through discovery and a spec PR checked by two reviewer droids; merging
   the spec creates one `loop:implement` issue per target repo. Code work that the Slack bridge does not route straight
   to a workstream (see below) goes to the Root workstream, which opens the issue with a `ws:*` label and hands it to
   the Forge, Ember or Other workstream.
2. Each workstream's orchestrator starts one agent per issue, each in its own worktree and branch.
3. The agent implements, runs the repo's checks and the local `verifier` and `code-reviewer` droids, and opens a
   draft PR. It marks the PR ready once they pass.
4. `loop-review` reviews the PR. The `review / review` check stays red while a P0 or P1 finding is open.
5. The agent fixes the findings, replies on each thread, and pushes. The next review covers the new commits and
   resolves what is fixed.
6. With CI and the review gate green, Nazar reviews and approves. His approval turns on auto-merge, and GitHub merges.
   If the PR is already mergeable, the `crucible-smith` app merges the approved commit once its required checks pass.
7. Every agent reports every problem it hits with a tool, skill, script, automation, CI, relay or machine setup, fixed
   or not, to its workstream's orchestrator, which records it in `~/crucible-agents/.workstream/problems.jsonl` (hq
   `docs/workstream.md`, "Problem reports"). Root reads the new lines on each tick, acts on the unfixed ones, and lists
   the day's problems, fixed and unfixed, in the end-of-day summary. A loop fix ships as a PR to this repo through the
   same gate, and moving the `v0` tag rolls workflow fixes out to every repo.

### Requests from Slack

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://github.com/crucibledx/assets/raw/main/factory-loop/diagrams/dark/multiplayer-slack.svg">
  <img alt="Multiplayer Slack: messages from every Slack user go through the Slack bridge to the Root, Forge, Ember and Other workstreams, traced by Ember" src="https://github.com/crucibledx/assets/raw/main/factory-loop/diagrams/light/multiplayer-slack.svg">
</picture>

Anyone in the Slack channel can make a request. The Slack bridge (a Cloudflare Worker) checks each message, routes
it, records it, and delivers it to a workstream's relay: by a `forge:`, `ember:` or `other:` prefix (also as
`@Crucible ember:`), by the workstream that claimed the thread, or else by channel, which sends `#crucible-work` to
Root. Only once the relay accepts the message does the bridge acknowledge it in the thread. The workstream replies in
the requester's thread. Ember joins every session into one tree (Root, workstream, agent) and attributes it to the
active Slack user, and `slack-ledger.jsonl` records usage per requester.

The diagram sources are
[`factory-loop/diagrams/delivery-loop.drawio`](https://github.com/crucibledx/assets/blob/main/factory-loop/diagrams/delivery-loop.drawio)
and
[`factory-loop/diagrams/multiplayer-slack.drawio`](https://github.com/crucibledx/assets/blob/main/factory-loop/diagrams/multiplayer-slack.drawio)
in `crucibledx/assets`.

## What's inside

| Path                                  | What it is                                                              |
|---------------------------------------|-------------------------------------------------------------------------|
| `.factory-plugin/marketplace.json`    | Droid plugin marketplace `factory-loop`                                 |
| `plugins/crucible-loop/skills/`       | `idea-discovery`, `spec-writer`, `acceptance-contract`, `implement-spec`, `loop-orchestrator`, `engineering-standards` |
| `plugins/crucible-loop/droids/`       | `researcher`, `spec-reviewer-arch`, `spec-reviewer-product`, `code-reviewer`, `verifier` |
| `plugins/crucible-loop/hooks/`        | Guard: blocks pushes to `main`, force pushes, and PR merges             |
| `.github/workflows/loop-*.yml`        | Reusable workflows: review + merge gate, auto-merge on approval, `@droid` mentions, spec merged, org CI (`loop-ci`; `loop-implement` is deprecated) |
| `templates/repo/`                     | The thin per-repo files: caller workflows (`crucible-loop.yml`, `ci.yml`), `.factory/settings.json`, `.factory/loop-contract.md`, and `toolchain.*.example.json` declarations |

## Add the loop to a repo

```sh
scripts/install.sh ~/crucible/projects/<repo>
```

Then edit `.factory/loop-contract.md` with the repo's real check commands. (A `## Loop contract` section in
`AGENTS.md` also works.) To declare the toolchain, copy a `templates/repo/.factory/toolchain.*.example.json`
to `.factory/toolchain.json` and edit it; `install.sh` never adds the file itself, because a declaration
overrides inference.

`.github/workflows/ci.yml` calls `loop-ci`. A repo declares its toolchain in `.factory/toolchain.json`: the `stack`
(`bun`, `go`, `assets` or `none`), the `os` runners its tests run on, and `checks` commands. Without the file the stack is
inferred (`bun.lock` or `package.json` → `bun`, `go.mod` → `go`, otherwise `none`), so a Bun caller keeps its
behavior with no edits. Quality runs the `format:check lint typecheck` scripts that `package.json` defines for Bun
repos, or the declared commands. Tests run in one `test-lane (<os>)` per declared runner, and `ci / test` gates on
every lane, so the required checks stay `ci / quality`, `ci / test` (and `ci / build` when a build command
resolves). An input the caller sets overrides the declaration. `install.sh` keeps an existing `ci.yml`; replace it
by hand.

`loop-review` handles draft PRs itself: its `state` job reads the PR's draft state from the API when the run starts,
not from the event payload, which can still say draft for a PR already marked ready. A draft gets no reviewer run, and
its `review / review` gate still runs and fails while the head has no review; it is never skipped, since a skipped
required check counts as passed. `install.sh` keeps an existing
`crucible-loop.yml`; in a repo that already has one, remove `&& !github.event.pull_request.draft` from the
`review` job's `if` by hand, or a stale payload still skips the review there.

`loop-review` reviews without running the repo's code by default: the reviewer runs `droid exec --auto low`, which
lets it read files, run read-only commands such as `git diff` and `grep`, and write its result, and blocks builds,
tests and package scripts. If it tries a blocked command anyway, it stops without a review; the `review / reviewer`
job fails with a "Review blocked an action" annotation and the `review / review` gate says the run stopped at a
blocked action, which is not a review verdict. With `run_checks: true` in the caller's `review` job, it sets up the
repo's toolchain from `.factory/toolchain.json` or the inferred stack (Bun and the dependencies for a Bun repo, Go with
modules and golangci-lint for a Go repo, Bun and Git LFS objects for an assets repo, without lifecycle scripts) and
`actionlint` (when the loop contract lists it), and the reviewer runs the loop contract's checks under `--auto medium`.
The prompt names the resolved stack and commands. That runs PR code in the `review / reviewer` job. That job has no
write token, but it holds `FACTORY_API_KEY` and writes the `result.json` that the `review / review` job posts and
gates on, so turn it on only in repos where every PR author is trusted.

### Migration notes

What each repo does to come onto the toolchain file:

- **tundish:** nothing; the `bun` stack is inferred.
- **forge-cli:** nothing until it turns on review `run_checks`; then it declares a file matching its stack.
- **ember:** declares `stack: go` and its runners; its `go.yml`'s CI jobs can move to a `loop-ci` caller once
  the declared commands cover everything they run today (vet, e2e, generation checks) — the manual release job
  stays, and the required check names change, so the ruleset needs updating the day it flips.
- **web:** its `ci.yml` becomes a `loop-ci` caller with a build command; the ruleset's required names change.
- **assets:** declares `stack: assets` and adds a `loop-ci` caller (crucibledx/assets#34); the required checks
  become `ci / quality` and `ci / test`.
- **hq**, **forge-skills-starter:** nothing (`none`).

The review runs as two jobs. `review / reviewer` (read-only) runs `droid exec` and uploads its `result.json` as an
artifact. It first checks the file the way `post` will (`loop_review.py validate`); a file that fails gets one
rewrite by the reviewer, given the parser error, and the job fails if it still does not pass. `review / review`, the
required check, holds the write token and never checks out PR code. It rebuilds the PR state and open threads from
the API, posts the result, and gates. When the run was cancelled or the reviewer job did not finish, it passes only
if the head commit already has a review (from another run of the same commit) and no blocking threads; otherwise it
fails and names the newest review run of the commit to re-run.
This repo's own self-review is the exception: it tests the PR's version of the workflow
and `review/` scripts, so on factory-loop PRs the write job runs the PR's code by design. The prompt includes the org rules from
`plugins/crucible-loop/skills/engineering-standards/org-rules.md`, since the reviewer cannot read the private `hq`
repo.

Secrets, set once:

- `FACTORY_API_KEY`: org secret for public repos; repo secret for private repos on the GitHub Free plan.
- `SMITH_CLIENT_ID` (variable, the app's client ID) and `SMITH_PRIVATE_KEY` (secret): the `crucible-smith` GitHub
  App, used when a merged spec creates `loop:implement` issues in other repos. Set them on the repos that hold specs,
  and on this repo for `loop-review-retry` (see below); for a private repo on
  the GitHub Free plan (`hq`), they must be repo-level, since org variables and secrets don't reach it.

The Factory Droid GitHub App must be installed on the org; workflows authenticate through it.

## Auto-merge

When an allowed approver (input `approvers`, default `NazarUsik`) approves a PR, `loop-automerge` turns on GitHub
auto-merge for the approved commit, as the `crucible-smith` app. Every review and push re-checks it, so a new push
turns it off until the new head is approved. If the PR is already mergeable (GitHub refuses auto-merge then), it merges
the approved commit directly once every required check of the base branch has passed on it; if GitHub still refuses
that merge by branch policy, it turns on auto-merge instead. Either way, GitHub merges
only once the branch ruleset is satisfied, so the ruleset is what makes it safe: require 1 approval from a code owner (`.github/CODEOWNERS`: `* @NazarUsik`),
dismissed on new pushes, resolved conversations, and the
`review / review` check plus the repo's CI checks. The repo also needs "Allow auto-merge" turned on and the
`SMITH_CLIENT_ID` variable and `SMITH_PRIVATE_KEY` secret. Without them the job skips with a notice. Private repos on the
Free plan have no rulesets or auto-merge; merge those by hand.

## Review at the usage limit

The hosted review runs `droid exec` on the same Factory plan as the workstreams. When the plan's usage limit stops
the reviewer, the `review / review` check stays red (the commit has no review), but the `review / reviewer` job
reports it as a "Review usage limit" error with the reset time, not as a review failure. `loop-review-retry` runs in
this repo every 30 minutes as the `crucible-smith` app: it re-runs those reviewer jobs (and with them the gate) in
every repo the app is installed on, once the limit has reset, while the PR is open, not a draft, and still at the same
commit. To go sooner, re-run the `review / reviewer` job by hand; re-running only `review / review` fails again.
The retry needs the `SMITH_CLIENT_ID` variable and `SMITH_PRIVATE_KEY` secret on this repo, and the app's installation
needs Actions write, Checks read (to read the job's annotations) and Pull requests read.

A gate-only run (a submitted review or a thread reply) on that commit fails too, but says "Review stopped at the usage
limit; it re-runs after <reset>" with a link to the stopped run, instead of "No completed review". It needs
`checks: read` in the caller, which the template grants.

## This repo's checks

`sh scripts/check.sh` runs every tracked `scripts/test-*`, `actionlint` (with `shellcheck`) on both workflow sets, and a parse of every tracked JSON
file. The `checks` job in `.github/workflows/self-checks.yml` runs the same script on every PR and on `main`, with
read-only permissions and no secrets. Add `checks` to the required checks of this repo's `main` ruleset, next to
`review / review`, so a PR that breaks a script cannot be merged or auto-merged.

## Use the plugin locally

```sh
droid plugin marketplace add crucibledx/factory-loop
droid plugin install crucible-loop@factory-loop --scope user
```

Repos with the template `.factory/settings.json` enable it automatically.

## Versioning

Callers pin `@v0`. Breaking changes to workflow inputs or skill contracts bump the major tag.
