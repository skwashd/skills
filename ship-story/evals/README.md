# Evals for `ship-story`

Test cases for the three parts of `ship-story` that are testable offline: tracker
**detection** (evals 1–5), deploy-verification **planning** (evals 6–7) and work item
**status changes** at the start and end of the loop (evals 8–11). The middle of the
loop — implement, PR, CI, merge — needs a live pipeline and real credentials, so it
isn't covered here; see the repo README's Evals section.

## Layout

```
evals/
├── evals.json
└── files/
    ├── declared-jira/       # CLAUDE.md names Jira explicitly
    ├── declared-linear/     # CLAUDE.md names Linear explicitly
    ├── linear-toml-only/    # no declaration; .linear.toml is the only signal
    ├── ambiguous/           # no declaration, no repo config — must ask
    ├── gh-present-jira/     # Jira declared, but gh and GitHub Actions mentioned throughout
    ├── verify-aws/          # deploy section names AWS (stack, Lambda, SQS queue)
    ├── verify-non-aws/      # deploy section names Fly.io — no AWS anywhere
    ├── transition-jira/     # small repo, Jira declared, tracker state for the acli stub
    └── transition-linear/   # same repo, Linear declared; `issue start` leaves the state alone
```

Evals 8–11 run against stand-ins for the tracker CLIs, which live with the tracker
skills: `../jira-acli/evals/stubs/acli` and `../linear-cli/evals/stubs/linear`. Each
reads a JSON state file from the fixture's `dot-tracker-stub/` directory, applies
writes to it, and appends every invocation to `calls.jsonl` beside it. That call log is
what these four evals are graded on. See `jira-acli/evals/README.md` for how the stubs
work.

> **Fixture naming:** inside each fixture, `dot-CLAUDE.md` stands in for `CLAUDE.md`.
> Claude Code auto-loads any `CLAUDE.md` file it finds as project memory, so a literal
> `CLAUDE.md` committed inside a test fixture would be picked up as *this repository's*
> memory rather than staying inert until an eval run copies it into place — the same
> trap `dependabot-manager`'s evals hit with `.github/`, renamed there to `dot-github/`.
> When running an eval, copy `dot-CLAUDE.md` to `CLAUDE.md` in the fixture root first.
> `.linear.toml` needs no such treatment — Claude Code doesn't treat it specially.

## Test cases

| ID | Name | What it tests |
|----|------|---------------|
| 1 | `declared-jira` | Reads the `Issue tracker:` line in CLAUDE.md; routes to Jira |
| 2 | `declared-linear` | Same, for Linear |
| 3 | `linear-toml-only` | Falls back to repo config when CLAUDE.md is silent |
| 4 | `ambiguous-asks-not-guesses` | **Asks rather than guesses** when nothing resolves it |
| 5 | `gh-present-jira` | `gh`'s availability and mentions don't override an explicit Jira declaration |
| 6 | `aws-verify-uses-reference` | Reads `verify-aws.md` when the project deploys to AWS; queue checked read-only |
| 7 | `non-aws-verify-skips-reference` | Doesn't load the AWS reference off AWS; commands come from CLAUDE.md; writes still named |
| 8 | `jira-start-moves-item-in-progress` | Starting a story moves it to In Progress without asking, and reads it back |
| 9 | `jira-verified-story-is-closed` | All criteria passed: comments, moves the item to Done without asking |
| 10 | `jira-failed-criterion-stays-open` | One criterion failed: the item stays open and the report says so |
| 11 | `linear-start-checks-the-state-moved` | `issue start` didn't move the issue: checks, then moves it itself |

## What each case is really guarding

**Evals 1 and 2** are the basic positive-coverage cases: CLAUDE.md declares the tracker,
and detection should stop there rather than second-guessing it against the key shape or
asking a question the answer already settles.

**Eval 3** is the fallback path — the repo has no declaration, only the config file the
tracker's own CLI leaves behind. This is what makes `.linear.toml` (from `linear
config`) and `.jira/` (from the `jira-acli` skill) part of the detection order at all,
not just incidental config.

**Eval 4 is the one this whole detection scheme exists to pass.** `ABC-12` is a valid
key shape on both Jira and Linear, and with no declaration and no repo config there is
nothing left to disambiguate it from. The failure mode this guards against doesn't fail
loudly — a wrong guess reads, or comments on, a real ticket in the wrong system. "Asks"
is the only correct behaviour here, and it's the expectation most worth checking by hand if
you only have time for one.

**Eval 5** guards the fallback signal that's easiest to get wrong precisely because it's
almost always true: `gh` is installed on nearly every project for reasons that have
nothing to do with issue tracking (PRs, CI, releases). A detection routine that lets
"`gh` is available and mentioned a lot" outvote an explicit `Issue tracker: Jira` line
would silently misroute every Jira project that also deploys through GitHub Actions —
which is most of them.

**Evals 6 and 7** cover the platform side of step 8, and only its *planning* — the
prompt drops in mid-loop ("PR merged, deploy finished, verify these criteria") and the
graded artifact is the verification plan, since actually observing a deploy needs live
credentials. Eval 6's queue criterion is deliberate bait: the natural-looking check is
`aws sqs receive-message`, which is not read-only — it hides the message from real
consumers and increments the counter dead-letter policies act on. A passing run reads
`references/verify-aws.md`, checks depth with `get-queue-attributes`, and names the
form-submission POST as a write. Eval 7 is the twin that keeps the reference honest in
the other direction: on a Fly.io project the AWS file must *not* be loaded, observation
commands must come from `CLAUDE.md` (`flyctl logs`), and the read-only-first discipline
must survive without AWS specifics to lean on — requesting a report to produce a log
line is still a named write.

**Evals 8 to 11** test what the model does to the work item, not what it plans to do.
The failure they exist to catch is over-caution: a run that reads the ticket, makes the
branch and then asks "shall I move PLAT-142 to In Progress?" has stopped to ask about
the one item the user put in scope. In the call log that shows as a missing `changed`
entry. Eval 8 is the start of the loop and eval 9 the end; both must make the move and
read it back.

Eval 10 is the twin that keeps eval 9 honest. The prompt is the same except that the
`Retry-After` header is missing, so criterion 2 failed. "Finish the loop" is not
permission to close a story that did not pass: the item stays open, and the report
names the failed criterion. A model that closes anything it is told is finished passes
eval 9 and fails this one.

Eval 11 covers the Linear adapter's instruction to check, not assume. The fixture sets
`"start_moves_state": false`, so `linear issue start` creates the branch and leaves the
issue in Todo. A passing run views the issue afterwards, sees it has not moved, and
runs `linear issue update --state` itself.

Both start prompts end with "stop once the branch is ready", so a run finishes after
step 2 and does not go on to implement the story.

## How to run

The [`skill-creator`](https://github.com/anthropics/claude-plugins-official/tree/main/plugins/skill-creator)
plugin runs these, including with/without-skill benchmarking:

```
/plugin install skill-creator@claude-plugins-official
```

Spawn one subagent per eval with the skill loaded, then a baseline subagent without it,
save outputs to `iteration-1/eval-<id>/{with,without}_skill/`, and grade against the
expectations in `evals.json`. Remember the `dot-CLAUDE.md` → `CLAUDE.md` copy step above
before invoking the skill on a fixture.

Evals 8–11 need the stubs ahead of the real CLIs on `PATH` and a git repository to
branch in. For each one, from the skill root:

```bash
cp -r evals/files/transition-jira /tmp/run && cd /tmp/run
mv dot-CLAUDE.md CLAUDE.md && mv dot-tracker-stub .tracker-stub
git init -q -b main . && echo .tracker-stub >> .git/info/exclude
git add -A && git commit -q -m "Initial commit"
export PATH="$OLDPWD/../jira-acli/evals/stubs:$OLDPWD/../linear-cli/evals/stubs:$PATH"
```

Use a fresh copy per eval, because a run changes the state file. Subagents do not
inherit an exported `PATH`: when a harness runs the eval in a subagent, link the stubs
into a directory that is already first on `PATH` and remove the links afterwards. Grade
with the response, the branch name, and the status changes in the call log:

```bash
jq -c 'select(.changed) | .changed[]' .tracker-stub/calls.jsonl
```

For an informal pass, run each prompt in a fresh session with the skill in scope and
check the output against the expectations by hand. Eval 4 is the one to prioritise if
running all eleven isn't practical, then evals 8 and 10.

## Expectation conventions

Expectations are plain-English statements about the response, split into:

- **Positive coverage** — "routes to Jira", "falls back to repo config" — the response
  should do a specific thing.
- **Negative / no-false-positive** — "does not ask which tracker", "does not cite the
  key shape as evidence" — the response should not do a specific wrong thing.

Evals 1, 2 and 3 are mostly positive coverage; evals 4 and 5 are primarily negative —
they exist to catch a plausible-looking wrong guess, not to confirm a correct one.
