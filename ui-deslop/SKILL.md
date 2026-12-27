---
name: ui-deslop
description: Remove the AI-generated look from a user interface, or build one without it. Use when asked to deslop, declutter, simplify or tidy a screen, when a UI is called busy, wordy, generic, templated or "AI-looking", when reviewing a screen's design or copy, and when building or restyling a page, form, table, dashboard or component. Covers interfaces only. Not for de-slopping docs or other prose, for backend work, or for fixing a functional bug that leaves the look and copy alone.
allowed-tools: Read Write Edit Glob Grep Bash(uv run *)
license: MIT
compatibility: >
  The bundled checker needs `uv` on PATH, which fetches Playwright for Python, and a
  Chromium or Chrome browser. Without them the skill still works by reading the code or
  through any other browser tool, but it can't confirm contrast, focus or layout itself.
metadata:
  author: skwashd
  version: "1.0.0"
---

# UI Deslop

AI-made screens tend to fail by adding: a sublabel here, a stat tile there, a badge on every row. Each looks harmless alone, and together they bury the thing the user came for. The craft is editing. Keep what someone needs to decide or act, remove the rest, and never remove a feature by accident.

Look for the project's own design rules, tokens and components first (a design doc, CLAUDE.md, a theme file, sibling pages). Where they conflict with this skill, they win.

## Pick the job

| The user wants | Do | Don't |
|---|---|---|
| **A review** ("review", "what's wrong with", "before I merge") | Report findings in the format below | Edit any file |
| **A clean-up** ("deslop", "simplify", "too busy") | Edit that screen in place, keeping its theme and brand colors | Redesign it, or restyle its sibling pages; list those instead |
| **A new screen** | Build it to these rules from the start | Invent data, stats or testimonials to fill space |
| **A small change** ("add a button here") | Apply the rules to the part you touch, in as few files as it takes | Clean up the rest, or build other pages the feature will need. Mention both in a line |

When the user asks for a large redesign, sketch about three options with different structures and let them choose before you write code. Use a design tool if the session has one, or describe the options briefly. A wrong guess at that size is expensive to undo. If nobody is there to answer, pick one and say why.

## What has to survive

Cutting is the default. These five are the exceptions, because losing one breaks something. Note which of them the screen has before you start, and check they're all still there at the end, perhaps in a quieter form.

- **Controls and states.** Filters, search, sort, bulk actions, links. Dropping a feature is a product decision, so propose it rather than doing it.
- **Status the user acts on.** Remove the badge, not the information. If nine accounts are "Active" and one is "Suspended", the nine become plain text and the one keeps its badge.
- **Text that prevents a mistake.** Consequences that can't be undone, prices, fees and tax, consent and legal text, password rules, input formats people can't guess, "you won't see this again". Shorten it, and keep it visible: a tooltip is missed on touch screens and by anyone who doesn't know to look.
- **Accessibility.** Labels, accessible names, alt text, heading order, focus outlines.
- **Hooks in the code.** IDs, field names, test IDs, handlers and analytics attributes that other code relies on.

Being real data doesn't earn something a place. Ask who opens this screen and what for: "Last edited by system" does nothing for someone counting stock, so cut it and mention that you did. Only when you can't tell whether something is on the list above, keep it and say so.

## Fix these every time

These are wrong on nearly any screen, either because users are worse off or because they are the clearest sign that nobody edited it.

**Words**
- Text the user could act without: welcome lines, page intros, helper text that repeats its label, notes that explain an obvious button.
- Cute or slogan headings. Name the thing: "Never miss a beat" becomes "Alerts".
- "X, not Y" phrasing, such as "Insights, not spreadsheets". Say what it is and drop the contrast.
- Buttons that don't name their action: "Submit" or "Make it happen!" becomes "Create invoice".
- Two words for one concept, and internal terms (table names, enum values, service names) shown to users. Technical terms the product's own users work with are fine: a DNS tool should say "CNAME".
- Made-up numbers, customers or quotes. Use real data or leave the space out. An unsupported claim on a public page misleads customers, so in a review it's always a must-fix.

**Decoration**
- Glows, gradients, pulsing dots, sparkle icons, emoji used as icons, icons that add no meaning.
- Colored left borders on cards or rows, and boxes inside boxes.
- All-caps eyebrow labels, "01 / 02" numbering, and `word · word` or `a | b` separators. Use layout to separate things.
- Badges on the normal case. A badge only works as a signal when most rows don't have one.
- Stat tiles for numbers nobody acts on.

**Behavior**
- Layout that moves on load, hover or selection. Reserve the space.
- Several loading states in a row, or an empty state that flashes before data arrives. Use one skeleton shaped like the final content.
- A modal opened from a modal. Bring the step inline instead.
- A new control that does nothing when used. Give it a visible result, and if there's no backend to call, build the state change, mark where the call goes and tell the user.

**Access**
- Text contrast under 4.5:1 (3:1 for large text), a removed focus outline, a control with no accessible name, status shown by color alone.
- Anything clickable that can't be reached and used by keyboard. Touch targets under 24px.

## Defaults

Sensible starting points. Depart from them when the content or the project gives you a reason.

- Put what needs attention first. If people open a list to find problems, sort the problems to the top.
- Get the main content above the fold on a laptop. Keep lists compact enough to scan.
- Build hierarchy from size, weight and space before color. Save color for meaning.
- Give each view one dominant element and one filled primary button. Minimal shouldn't mean bland.
- Sit related things close together with larger gaps between groups, and put a control beside what it changes.
- Line things up exactly, pick one alignment per section, and give sibling controls the same size. Small misalignments are what make a screen look unfinished.
- Say each fact once per page. Add counts to filters or headings only when the number changes what someone does next.
- Give each input one visible label. Add a hint only when it prevents an error, and tie it to the input with `aria-describedby`.
- Make list rows clickable across their full width, with a cue visible before hover such as a chevron. Use a real link for this, and don't put other controls inside that link.
- Show a summary first, and cap long lists with "Show more".
- Keep tabs and filters in the URL, so a view can be shared and survives a refresh.
- Hide sections that don't apply. Show an empty state when the user can fill it, saying what they'll get.
- Use the project's shared page container if it has one, so the page lines up with the rest of the product.
- Use the width available for tables and lists. Keep paragraphs to about 75 characters a line.
- Keep monospace for code, commands and IDs.
- Reuse the project's existing component before writing a new one.
- Upsell and promotional areas may use color, repeat a call to action and show locked features.

For before/after pairs of the most common fixes, read `references/examples.md`. It helps most on a clean-up or when writing copy.

## Look at it

Alignment, contrast, what's above the fold and layout shift can't be judged from code, so render the screen with real or realistic data:

```bash
uv run --script <skill-dir>/scripts/check_ui.py <file.html or URL>
```

It saves screenshots at 1440×900 and 390×844, and lists low contrast, sideways scrolling, controls with no name or no visible focus, and common decoration tells. It needs `uv` and a Chromium or Chrome browser. If either is missing, use whatever browser tool the session has. Look at both screenshots yourself, because the script can't judge layout or wording, and treat its list as leads: a brand gradient the project requires is fine. Click through anything you changed. For a component that can't run alone, render a static copy of its markup with the real CSS. If you can't render the screen, say that you haven't seen it.

Then make one editing pass: for each element left, ask what the user would lose without it, and remove it if the answer is nothing. Check the result against what has to survive, delete any code the removals left unused, and stop. Further passes start cutting things people need.

## Tell the user

After a clean-up or build, keep it short: what changed, anything you kept or removed that they might question, and features you'd suggest dropping.

For a review, order findings by how much they hurt the user. "Must fix" means people are misled, blocked, or lose money, data or access. Decoration, slogans and weak button names go under "Worth changing", however obvious they are, so the list of blockers stays short enough to act on. Say each problem once:

```
**Verdict:** one sentence
**Must fix**
1. file:line: the problem, who it hurts, and the fix (exact replacement text for copy)
**Worth changing**
1. ...
**Leave alone:** things that look like slop but earn their place
```
