# Adapter: GitHub Issues

No standalone skill for this tracker — `gh issue` covers the whole path, and it's
already a dependency of `ship-story` for PRs and CI. For anything unusual, `gh issue
--help` and `gh api` are the escape hatches.

## Resolve the key

The issue number, e.g. `123`, or a bare `#123` in conversation. A full
`github.com/<owner>/<repo>/issues/123` URL resolves the same issue in a different repo
than the one checked out — confirm you're in the right repo before acting on it.

## Read the work item

```bash
gh issue view 123 --json title,body,state,labels,assignees,parent,subIssues
```

**Acceptance criteria live in the body, often as a markdown task list, with no dedicated
field to fall back on.** If the body doesn't state them, or the task list is empty or
vague, stop and ask — there's nowhere else to look.

## Branch

```bash
gh issue develop 123 --checkout
```

Creates a branch linked to the issue and checks it out. `gh` names it from the issue
unless you pass `--name` — leave it to `gh` rather than overriding it, so the branch
stays linked in GitHub's UI.

GitHub Issues has no in-progress state of its own. If the project tracks status with
labels or a project board, `CLAUDE.md` says how to mark the issue in progress; otherwise
there is nothing to move.

## Commit

Reference the issue number in the first line:

```
#123 Add server-side validation to the contact form
```

## Pull request

```bash
gh pr create --title "#123 <summary>" --body-file pr-body.md
```

Per `ship-story` step 5, `pr-body.md` needs the reference, the change description and
the verification checklist. Reference the issue with **`Refs #123`**, not `Closes #123`.
A closing keyword closes the issue the moment the PR merges into the default branch,
which is before the deploy and before verification, so a story that then fails would
already show as done.

That is not the only automatic close. A branch created with `gh issue develop` is
*linked* to the issue, and GitHub also closes an issue when a linked branch or PR merges
into the default branch. So the issue may close on merge whatever the PR body says. The
Close step below handles both cases.

## Comment

```bash
gh issue comment 123 --body "…"
```

## Close

After verification, never before. Read the actual state first. The merge may already
have closed the issue through the linked branch:

```bash
gh issue view 123 --json state,stateReason
```

| Verification | Issue state | Do |
|---|---|---|
| all passed | open | `gh issue close 123 --comment "…" --reason completed` |
| all passed | closed | `gh issue comment 123 --body "…"` only. Don't re-close |
| a criterion failed | open | `gh issue comment 123 --body "…"` and leave it open |
| a criterion failed | closed | `gh issue reopen 123 --comment "Reopened: <criterion> failed verification after merge. …"` |

The comment goes on once: the `--comment` on close or reopen *is* the verification
comment. If `gh issue reopen` is refused, don't retry around it. Report that the issue
is closed although verification failed. Read the state back to confirm.

## Anything deeper

There's no adapter beyond this. `gh issue create`, `gh issue edit`, and `gh issue
develop --list` cover creating and managing issues directly; `gh api` covers anything
`gh issue` doesn't expose a flag for.
