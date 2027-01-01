# A guided tour of the sample

Date: 2027-01-01. The owner shares SignalOps on LinkedIn. Someone who opens the sample workspace today lands on a list of
24 to 36 drafts and has to work out the idea alone. The tour shows it on the real screens, in about a minute.

## Approaches

| Chosen | Turned down |
| --- | --- |
| A bar at the foot of the real app that walks through four real screens | A video: goes out of date with every change, and nobody can touch it |
| | Pop-ups with arrows over a dimmed page: they cover what they explain, and work badly on phones and with a keyboard |
| | A separate demo page: a second copy of the screens to keep honest |

## The four steps

| Step | Screen | What it points at |
| --- | --- | --- |
| 1. Start with a reason to write | The best sample account | The quote behind its first signal |
| 2. Check every line of the email | Its email in the Studio | The lines and what backs them |
| 3. No reason, no message | Review, on an account where nothing was found | Why its drafts are held |
| 4. A person decides | Review, on the first account's email | The approve bar |

- Accounts are chosen from the drafts that wait, and only simulated ones. A step whose account is missing is left out.
  They are chosen again before every page, because making a copy or approving a draft changes them. When no sample email
  waits, the bar says so and offers **Try again**. Without simulated accounts there is no tour, so a company that
  registered never sees it.
- In the shared sample, step 4 points at **Make my own copy**, since nobody can change the sample. In a visitor's own
  copy it points at the approve button.

## How it behaves

- It starts only when asked: from the landing page's sample section, from a line on the demo's overview, or from a link
  to `/app?tour=1`, which is the one to share.
- The address holds the step (`?tour=3`), so reloading, going back and sharing work. Nothing is stored, and nothing is
  counted. Any other value opens step 1. An address naming an account this person does not have opens the step on theirs.
- The bar has **Back**, **Next** and **End tour**. People can use the app meanwhile. When they leave a step's screen, or
  open another draft or channel on it, the bar offers **Back to the tour**. Leaving the last step's page ends the tour.
- The bar takes its own room: the page's own action bar and messages sit above it, and it never covers what it explains.
- What a step points at gets an ink outline, not a colour: colours mean sources here.
- Each step moves the focus to its title, so a screen reader reads it. Nothing in the tour moves by itself.

Not in scope: tours of other features, and measuring who takes it.
