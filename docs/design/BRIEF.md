# SignalOps design brief

Everything needed to redesign SignalOps. Run `python tools/design_capture.py` to refresh the screenshots, sample data and styles that go with it, in `artifacts/design-handoff/`.

## The product in one paragraph

SignalOps researches target companies from public pages, finds reasons to contact them now, and drafts outreach. Every line of a draft is labeled: it came from a source, it is the seller's own claim, it is a question, or nothing backs it. A person approves every draft. SignalOps never sends anything.

**Promise:** every line in your outreach traces to a source.

## Who uses it

| Person | Comes to | Needs to feel |
| --- | --- | --- |
| Founder who still sells | Find a few good accounts and send careful messages | "I can defend every sentence" |
| Small agency, several clients | Clear a review queue, hand each client a report | "Nothing leaks between clients, and the work looks professional" |
| Visitor with 30 seconds | Judge whether this is real | "I get it, and it's honest" |

The main loop is **run a campaign → review drafts beside their sources → approve → export or report**. Review is where people spend their time, so design it first.

## What must stay

- **Three marks, one meaning each:** yellow for a source, lilac for a seller claim, a red wavy underline for no source. They are the only strong colors. Never use them for decoration, and always pair them with a text label.
- **One approval at a time.** No bulk approve. An unsourced line needs its own confirmation.
- **Honest labels:** simulated accounts, hypotheses and the fit score's limits stay visible.
- **The non-affiliation line** on public pages.
- **Technical limits:** plain HTML, CSS and browser JavaScript, with no React, Tailwind or build step. Inline scripts and third-party requests are blocked, so fonts, icons and images must be self-hosted.
- **Accessibility:** WCAG 2.2 AA, full keyboard use, visible focus, reduced motion, and no sideways page scroll at 390 px.

Type, spacing, layout, navigation, neutral colors, icons and component shapes are open to change. Today's type is Schibsted Grotesk for the interface and Source Serif 4 for draft text only.

## Current tokens

| Token | Value | Use |
| --- | --- | --- |
| `--ink` / `--mute` | `#22262B` / `#5C626A` | Text |
| `--line` / `--wash` / `--paper` | `#E4E4E1` / `#F5F5F2` / `#FFFFFF` | Borders and surfaces |
| `--src` / `--sel` / `--no` | `#FFE873` / `#DCD6FF` / `#E0483E` | The three marks |
| `--ok` / `--warn-ink` | `#1F6B47` / `#7A5200` | Status text |

## Screens, and what is weak today

This table describes the design before the December 23 redesign. See `docs/superpowers/specs/2026-12-23-redesign.md` for what changed.

Numbers match the files in `screens/desktop` and `screens/mobile`.

| Screen | Job | Weak today |
| --- | --- | --- |
| 01 Front page | Explain the idea, open the demo | Says little about the review queue, monitoring or client reports |
| 02 Overview | What should I do now? | Six equal counters and a repeated pitch; "Awaiting review" should lead |
| 03 Your company | Build and correct a seller profile | The edit dialog is one very long form |
| 04 Campaigns | Set up and run research | New campaign shows about 12 fields at once; most are optional |
| 05 Accounts | Compare and pick | On phones the table hides most columns off to the side |
| 06 Account | Understand one company | Cards inside cards; the quote behind a signal is one tab away |
| 07 Buying signals | Scan reasons to reach out | Tall repeated panels say "The stored source describes…" and hide the quote |
| 08 Monitoring | See what changed | Changes sit below the schedule table |
| 09 Review queue | Read, judge, approve | New and plain; no overview of the whole queue |
| 10 Outreach Studio | Edit a draft | The text and its line marks are two separate copies; on phones they are a screen apart |
| 11 Agent activity | Trust and debug a run | Dozens of equal rows; failures and time spent don't stand out |
| 12 Settings | Connect tools | Product lists crowd it, and it shows environment-variable names to non-technical people |
| 13 Workspaces | Switch client | Fine, but nothing signals which client you are in beyond a name |
| 14 Export | Hand off | Four similar buttons; not reachable on phones |
| 15 Client report | Show a client the work | No place for the agency's own name or logo |

**Navigation:** ten flat links mix daily work (Review queue) with setup (Your company) and debugging (Agent activity). Group them by the main loop.

## States to design

| State | Files |
| --- | --- |
| Empty workspace, every page | `20-empty-*` |
| Weak evidence, nothing claimed | `06f` |
| Draft ready, blocked, with an unsourced line, approved | `10c`, `09b`, `10b`, `10` |
| Confirm an unsourced line | `10d` |
| Server unreachable | `16` |
| Public demo with a run limit | `17`, `17b` |
| Failed run | `11` |
| No model configured | `03b` |

Not captured, but needed: a run in progress, unsaved edits, a daily limit reached, and very long company names or drafts.

## Content to design with

Use `data/*.json`. It is real output from the app about fictional companies, with real lengths. Six channels exist: email, LinkedIn, cold call, follow-up, objection handling and AE handoff. Published accuracy on unseen examples is 81% precision and 74% recall. Don't round these up or show only the higher tuning numbers.

## Suggested order

1. Review queue and the line marks. This sets the visual language.
2. Outreach Studio, with marks in the editable text or right beside it.
3. Navigation and Overview.
4. Account and Buying signals.
5. Client report.
6. Front page, last, so it shows the finished product.

## Prompt to start with

> Redesign SignalOps using the attached brief, screenshots, sample data and current styles. Start with the Review queue at 1440 px and 390 px. Show the ready, unsourced-line, blocked and empty states. A reviewer must be able to judge a sourced line without opening anything. Keep the three marks and their meanings exactly. Everything else about the look is open. Give me two clearly different directions before refining one.

## Check a design against this

- Can someone tell in five seconds which lines are backed, and by what?
- Is the next action obvious on every screen?
- Do the marks still work in grayscale and for color-blind readers?
- Does every state above have a design?
- Can it be built with plain HTML and CSS?
