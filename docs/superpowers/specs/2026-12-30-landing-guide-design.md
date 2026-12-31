# Landing page: a guide, a try and a picture of accuracy

Requested by the owner: "more animations, exciting stuff, that helps someone view the website", and professional. The decisions are the builder's. It extends `2026-12-29-landing-motion-design.md`, and its rules hold.

**The brief.** Each animation helps a visitor understand the page or get around it. All of them come from the idea the page already has: a thread from a line to its source.

1. **Write your own line** (hero). A visitor types a sentence about the fictional Aster Relay, or picks an example. The real rule-based Fact-checker labels it. The loose thread then ties itself to the source that backs the line, or asks both and falls. `POST /api/try-line` stores and logs nothing, costs nothing, and takes at most 160 characters.
2. **The guiding thread** (wide screens). One thread leaves the board and runs down the left margin as the page is read. It ties a knot at each section and ends at the last button. It is moved by the scroll position alone. The header stays, and a short line under its links moves to the section being read. Narrow screens have no margin for the thread and leave it out.
3. **Accuracy you can count.** One square for each signal in the unseen set: 4 flagged but wrong, 17 found, 6 missed. One bracket spans what it flagged (precision), another what was there (recall). Two buttons show real misses and mistakes, word for word. The numbers and examples are recomputed by a test.

**Turned down:** entrances on every section, a moving background, cards that tilt, a headline that types itself, and smooth-scroll hijacking. They move without telling anybody anything.

**Rules.** Works by keyboard. With reduced motion all of it is there at once, without travel. Without scripts the page reads whole. Nothing runs while nothing changes. No layout shift.
