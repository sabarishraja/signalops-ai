# Old news, other companies' news, and agencies offered as targets

**Found in** the first research run with real keys (three companies).

1. **Old news.** Veeva's 2024 press release, with its date only in the text, counted as an AI launch. A press dateline now dates a source that has no other date. A launch or another business event published more than a year ago is no reason to write now: it becomes a near miss that says so. Hiring and technical work are left alone, because careers and documentation pages keep old dates while their content stays true.
2. **Another company's news.** "Microsoft's 2026 Wave 1 release…" on a partner's site counted as the partner's launch. A sentence that opens with a large vendor's own news is turned down, for the rules and the model alike, unless it also names the account or speaks as "we". So is a later sentence about "this release" in the same text.
3. **Agencies as targets.** A "software development company" was offered as a customer. The model is told more plainly to leave these out, and code drops a company that the result itself calls an agency, a consultancy or a development firm. A campaign whose industry asks for them keeps them, and imported companies are never dropped.

**Limits.** The vendor list is short and fixed, so news about a smaller company is still caught only by a reader. An undated page stays undated: nothing is guessed. Customers' own agents keep their rules.

The holdout set was not used to choose any of this.

## Second run: three campaigns, nine companies, about $0.35

The first fixes held. Four more problems showed.

4. **Loose signals from the model.** It was given bare names such as `ai_scale` and attached "Generative AI scaling" to a notice about product availability. Each category now comes with its meaning, and code turns down a model quote whose sentence never mentions the category's subject (`agents.SUBJECT`).
5. **An agency got through** because the result that named it did not introduce it. Every search result is now read for that, and if the research itself finds it, the account's next step is to check that it buys and does not compete.
6. **Whole emails lost to a subject line.** A vague AI subject ("Major Update from Physitrack") has no source, so the template replaced the whole draft. Now only the subject is replaced when it is the only untraced line.
7. **A true sentence rejected.** The AI checker called a line unsupported that was in the source word for word. It no longer judges a line that only repeats its source, unless that sentence is a plan or a hedge.
8. **A sentence cut off in the middle.** An email said "the provider of a sol." because the writer was shown sources cut at 600 characters. It now sees whole sentences, and a first email leads with something that happened instead of what the company is.
9. **An invented pitch.** With no product that fits, the model made one up. Those accounts now get the plain template and no model call.

**Measured with the real model as second vote**, one run each, before and after point 4: tuning set 98% precision and 96% recall, then 98% and 98%. Unseen set 84% and 91%, then 85% and 96%. The published numbers stay those of the rules alone.
