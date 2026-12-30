# Landing page motion

Date: 2026-12-29. Status: requested by the owner ("add animations", "extraordinary"). Decisions below are the builder's.

**Idea.** SignalOps promises that every line traces to a source, so the page shows it literally: threads run from draft lines to the sentences behind them. One idea, used twice; everything else stays still.

- **Hero: threads.** Two stored sources on the left, a draft on the right, a thread between each line and what backs it. The unsupported line's thread hangs loose. Visitors can drag its end to a source, which refuses it, or press **Look for a source**. Threads are simulated (rope physics), sleep when still, and stop off screen.
- **How a run goes: one sentence's journey.** The five steps scroll beside one fixed sheet. A stored page is read, the sentence that counts is highlighted and a plan is turned down, it is matched and scored, it becomes a draft with labels, and a person approves.
- **Approaches turned down.** Fade-ins on every section (generic, slows reading), a 3D or particle hero (says nothing about the product), a video (heavy, not accessible).

**Rules.** The example is fictional and says so. No third-party code or requests. Text is in the HTML and readable without JavaScript. With reduced motion, threads are drawn still and steps change at once. Everything a pointer can do, a button can do. No layout shift. Works at 360 px.
