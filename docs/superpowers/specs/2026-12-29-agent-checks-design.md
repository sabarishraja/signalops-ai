# Checking an agent against its marks

Date: 2026-12-29. Status: decided while the owner was away. Second part of step C in the product plan.

## Why

People mark an agent's signals right or wrong. Today a wrong mark drops that one signal, and the agent makes the same
mistake at the next company. Whoever edits the phrases cannot see whether the change fixes past mistakes, or loses
signals people agreed with.

## Decisions

- **A mark keeps the sentence it judged,** for signals found by an agent the company made: the whole sentence around the
  quote, the kind of source, its title and address. The page itself can change on the next run. It is deleted with
  its account, as marks already are, and is part of the workspace download.
- **"Try it on stored pages" on a saved agent also checks its marks.** The words in the form are compared with the saved
  version. The result is counts, such as "finds 3 of 4 marked right, leaves out 1 of 2 marked wrong", and the sentences it
  gets wrong with the reason.
- **What passes.** A right mark passes when at least one of its sentences is found. A wrong mark passes when none is.
  The same mark on the same company in two campaigns counts once.
- **Only phrases are checked.** It is free and gives the same answer every time. A sentence that only a model found says so.
- **It advises and never blocks.** Saving works whatever the result.
- **Not called accuracy.** The phrases are edited while looking at these same sentences, so a good result does not show how
  the agent does on new pages. The page says so.
- **Marks made before this change** have no sentence. They are counted as not checked.
- **Who:** the people who can edit agents. Marks come only from campaigns the caller can see.

## Rejected

- Suggesting phrases with a model: it needs its own evals, and spends credits.
- Checking whole pages: a new match elsewhere on the page was never judged.
- Built-in signals: `evals/` measures those, on a set nobody tunes against.
