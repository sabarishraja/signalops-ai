# Writing rules: a company's own style, checked on every draft

Date: 2026-12-29. Status: decided while the owner was away. First part of step C in the product plan.

## Why

The Fact-checker says whether a line is true. It does not say whether the company would ever write it. Each company has
phrases it bans ("just circling back") and its own idea of how long an email may be. Today a person has to spot these in
every draft, for every client.

## Decisions

- **Three rules, one set for each workspace:** up to 40 phrases to avoid, the most words in an email or follow-up (30 to
  125, never looser than the built-in limits), and no exclamation marks. Agencies keep one workspace for each client, so each
  client has its own.
- **Code checks them, not a model.** A phrase matches whole words, in any letter case, across line breaks, with straight or
  curly apostrophes. The result is the same every time and costs nothing.
- **What is checked:** the five messages a prospect reads or hears. The AE handoff is an internal note, so it is not.
- **A broken rule holds the draft,** as a failed check does, and says which rule. A person rewords the line in the Studio.
  Nobody can wave a broken rule through; they can change the rule.
- **Facts come before style.** With a model, broken rules go back to the Writer in the same single revision, so the limit of
  four calls stands. A revision that follows the rules but loses a source is not kept.
- **Saving checks waiting drafts at once** and says how many are held. Approved drafts keep their approval, also on
  the next run: a person approved that text under the rules of the time. An approval that is undone meets the new rules.
- **Approval always checks the current rules,** inside its own transaction, whatever a run stored earlier.
- **Who:** members and owners change them, viewers read them. The change is in the audit log. In the public demo each
  visitor has their own rules, which never touch the shared sample and are deleted after a day.
- **Storage:** a `writing_rules` table. Broken rules are stored in the review's existing `issues`, starting with
  "Writing rule:", so the previous release can still read every draft.

## Rejected

- Tone rules judged by a model ("sound friendly"): there is no measure of whether it judges well. It needs evals first.
- Rewriting drafts when a rule changes: it would throw away edits people made.
- Replacing a banned phrase automatically: nobody would have read the new sentence.
