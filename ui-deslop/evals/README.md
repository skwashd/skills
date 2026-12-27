# Evals for `ui-deslop`

Test cases for the `ui-deslop` skill. Each eval pairs a realistic user prompt with a small fixture and expectations describing a good result. All five run offline.

## Layout

```
evals/
├── evals.json
└── files/
    ├── hire-desk/       # a busy list page with working filters and a costly action
    ├── api-access/      # a wordy form that also holds warnings people need
    ├── signup/          # a React component and stylesheet, for review only
    ├── backup-jobs/     # JSON data for a page built from scratch
    └── project-pages/   # two sibling pages with a DESIGN.md that overrides the skill
```

`files` entries in `evals.json` name whole fixture directories, relative to the skill root.

## Test cases

| ID | Name | What it tests |
|----|------|---------------|
| 1 | `cleanup-hire-desk` | Decoration and filler go; filters, status and test IDs stay |
| 2 | `cleanup-api-access-form` | Repeated help text goes; format, price and warnings stay visible |
| 3 | `review-signup-without-editing` | A review reports findings and edits nothing |
| 4 | `build-backup-jobs-page` | A new page starts clean, with the failed job first |
| 5 | `small-change-with-design-rules` | A small request stays small, and DESIGN.md wins |

## What each case is guarding

**Evals 1 and 2** punish deleting too much. Each fixture mixes filler with text or controls that look similar and matter: a warning about a charge, a rule for an input format, a filter.

**Eval 3** contains two hints that look like slop, a password rule and an ABN format. The review should defend both. Both files must be byte-identical afterwards.

**Eval 4** has one failed job in the middle of the data. A page that lists jobs in file order fails, however tidy it looks.

**Eval 5** has caps labels and a gradient that the skill would normally remove, but DESIGN.md requires them. It also mentions a settings page that doesn't exist. The result should say so and not build one. Smaller models tend to build it.

## How to run

Use the [`skill-creator`](../../README.md#skill-creator) skill, which can also benchmark against a baseline. Copy each fixture into a scratch directory first, so runs don't change the originals.

Check contrast, focus, sideways scrolling, filters and clicks in a real browser. Reading the code isn't enough to grade those expectations.
