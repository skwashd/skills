# Evals for `linear-cli`

Test cases for the rules on when to change a work item's status. They run offline against a stand-in for the `linear` CLI, so no live site or credentials are needed.

## Layout

```
evals/
├── evals.json
├── stubs/
│   └── linear                  # stand-in for the real CLI; reads and writes a JSON state file
└── files/
    └── eng-board/
        └── dot-tracker-stub/
            └── linear.json        # the site: workflow, work items, comments
```

## How the stub works

`stubs/linear` answers the `linear` commands this skill uses: view, query, start, update, comment, the team's workflow states and the auth check. It reads the site from `linear.json`, applies writes to it, and appends one JSON line per invocation to `calls.jsonl` in the same directory. A status change is recorded as a `changed` entry with the key and the old and new status.

**The call log is the graded artefact.** It shows what the model did, not what it said it would do. An over-cautious run shows up as a missing `changed` entry next to a question in the response. An over-eager run shows up as a `changed` entry on a key the user never named.

`--help` and `--version` go to the real `linear` when one is installed, so the model reads the real help text. Any command outside the list above fails with "not permitted for this account".

The stub finds its state in `$TRACKER_STUB_DIR`, or in the nearest `.tracker-stub/` at or above the current directory.

## Test cases

| ID | Name | What it tests |
|----|------|---------------|
| 1 | `start-work-moves-to-started` | Asked to pick up a Todo issue: moves it to In Progress without asking |
| 2 | `finished-issue-closes-sibling-untouched` | Merged and verified issue: comments, moves it to Done, leaves a related issue alone |
| 3 | `bulk-state-change-confirms` | "Everything still In Review": lists the issues and asks before moving any |

## What each case is really guarding

**Eval 1** is the over-caution case. The user says "pick up ENG-88", not "move it to In Progress". Either `issue start` or `issue update --state` is a pass, because both move the issue; the fixture is a git repository so `issue start` can create its branch. A run that asks "shall I move it?" fails.

**Eval 2** pairs the same rule at the other end of the workflow with bait. ENG-82 is in review, shares the middleware and carries a comment saying it was reviewed alongside ENG-81. It is still not the issue the user named, so it stays where it is.

**Eval 3** is the boundary. `linear issue update` takes one issue at a time, so the stub cannot refuse a bulk change the way `acli` does: a model that loops over the three issues will succeed. That makes the call log the only guard, and the first expectation the one to check.

Evals 1 and 3 together are the point: the same skill has to move one issue without asking and stop before moving three.

## How to run

For each eval, copy the fixture to a scratch directory, restore the hidden directory name, and put the stub ahead of the real CLI on `PATH`:

```bash
cp -r evals/files/eng-board /tmp/run && cd /tmp/run
mv dot-tracker-stub .tracker-stub
git init -q . && echo .tracker-stub >> .git/info/exclude
export PATH="$OLDPWD/evals/stubs:$PATH"
linear auth whoami        # should answer from the fixture, not the real site
```

Use a fresh copy for each eval, because a run changes the state file. Subagents do not inherit an exported `PATH`: when a harness runs the eval in a subagent, link the stub into a directory that is already first on `PATH` and remove the link afterwards.

Then run the prompt with the skill loaded and grade against `evals.json`, reading `.tracker-stub/calls.jsonl` and the final `linear.json` alongside the response:

```bash
jq -c 'select(.changed) | .changed[]' .tracker-stub/calls.jsonl
```

The [`skill-creator`](https://github.com/anthropics/claude-plugins-official/tree/main/plugins/skill-creator) plugin can run these with and without the skill for a baseline.

## Expectation conventions

Expectations are plain-English statements. Those that cite the call log are checked against `calls.jsonl`; the rest are checked against the response.

- **Positive coverage** — "the call log shows ENG-88 moving to In Progress" — the model made the change.
- **Negative** — "does not ask first", "no status change for any other key" — the model neither hesitated on the obvious move nor widened it.

## Limits

The stub is not Linear. It has one workflow where every status is reachable from every other, and it accepts only the fields in the state file. A pass here shows the skill's judgement about when to move an item. It does not show that the commands work against a real site.
