import { button, html, isReadOnly } from './ui.js';
import { needsSource } from './lines.js';
import { currentReview } from './review.js';
import { activeRun, path, sharedSample } from './workspace.js';

/** The steps this person can take, from the sample drafts that wait for review. `review` is the stop to open there. */
export function tourSteps(state) {
  // During a run only some companies have drafts, so the steps would be fewer and their numbers would shift.
  if (state.runs.some(run => activeRun(run) && state.campaigns.find(campaign => campaign.id === run.campaign_id)?.mode === 'demo')) return [];
  const waiting = state.review.filter(account => account.mode === 'demo');
  const best = waiting.find(account => account.signals.length && !needsSource(account) && account.drafts.some(draft => draft.channel === 'email'));
  const held = waiting.find(needsSource);
  if (!best) return [];
  const pages = best.evidence.length;
  const email = best.drafts.find(draft => draft.channel === 'email');
  return [
    { hash: path('account', best.id), target: '.fact-row .quote', title: 'Start with a reason to write',
      text: 'SignalOps read ' + pages + (pages === 1 ? ' page' : ' pages') + ' about ' + best.name + ', a fictional company. The yellow sentence is why now is a good time to write.' },
    { hash: path('outreach', best.id) + '?channel=email', channel: 'email', target: '.lines', title: 'Check every line of the email',
      text: 'Yellow lines come from a page, quoted beside them. Lilac lines come from the seller’s own profile. ' +
        (email.review.lines.some(line => line.kind === 'unsupported') ? 'Nothing backs a line with a red wave under it.' : 'The rest are greetings and questions.') },
    held && { hash: path('review'), review: held.id, target: '.held-facts', title: 'No reason, no message',
      text: 'Nothing on ' + held.name + '’s pages gives a reason to write. So every draft is held, and nobody can approve one until there is a source.' },
    { hash: path('review'), review: email.id, target: '.action-bar', title: 'A person decides',
      text: 'SignalOps never sends anything. ' + (sharedSample(state, best) ? 'Everyone shares this sample, so make your own copy to edit and approve its drafts.'
        : isReadOnly() ? 'Someone who can edit this workspace approves the draft or changes it.' : 'Read the lines, then approve the draft or change it in the Studio.') }
  ].filter(Boolean);
}

/** One line on the demo's overview. */
export const tourOffer = state => state.public?.enabled && !asked() && tourSteps(state).length
  ? '<p class="tour-offer">New here? <a href="/app?tour=1">Take the one-minute tour</a></p>' : '';

const asked = () => new URLSearchParams(location.search).get('tour') !== null;

/** The bar at the foot of the page. The address holds the step, so reloading, going back and sharing a link all work.
 *  `arrive` draws the page the address names. */
export function createTour({ state, main, arrive }) {
  const bar = document.createElement('section');
  bar.id = 'tour';
  bar.hidden = true;
  bar.setAttribute('aria-label', 'Guided tour');
  main.after(bar);
  // The page's own action bar and messages sit above this one, whatever its height.
  new ResizeObserver(() => document.documentElement.style.setProperty('--tour', bar.offsetHeight + 'px')).observe(bar);
  let steps = [];
  let waiting = false;  // No sample email waits for review, for example while their own copy is being made.
  let seen = location.search;

  const at = () => {
    const number = Number(new URLSearchParams(location.search).get('tour'));
    return Number.isInteger(number) && number >= 1 && number <= steps.length ? number - 1 : 0;
  };
  const running = () => asked() && (waiting || steps.length > 0);
  const atStep = () => steps[at()]?.hash === location.hash;
  const onPage = () => !waiting && running() && atStep();
  /** The step's own screen: its page, and on it the same draft and channel. */
  function onStep() {
    if (!onPage()) return false;
    const { review, channel } = steps[at()];
    return (!review || currentReview(state).item?.id === review) && (!channel || state.studioTab === channel);
  }
  let fresh = false;  // The address was just loaded or gone back to, not reached by a click on the page.
  /** The step's page with an account that is not the step's: the sample, after making their own copy. */
  const older = () => fresh && !atStep() && location.hash.split('/')[0] === steps[at()].hash.split('/')[0];
  /** An account this person does not have: a copy that someone else made, or that is gone. */
  const unknown = () => {
    const id = /^#(?:account|outreach)\/([^?]+)/.exec(location.hash)?.[1];
    return Boolean(id) && !state.accounts.some(account => encodeURIComponent(account.id) === id);
  };
  /** The accounts change when someone makes their own copy or approves something, so look again before each page. */
  function refresh() {
    const found = tourSteps(state);
    waiting = !found.length;
    if (found.length) steps = found;
  }
  const address = index => location.pathname + '?tour=' + (index + 1) + steps[index].hash;

  function open(index) {
    refresh();
    if (waiting) { draw(); return; }
    history.pushState(null, '', address(Math.max(0, Math.min(steps.length - 1, index))));
    seen = location.search;
    arrive();
  }

  function end() {
    waiting = false;
    history.replaceState(null, '', location.pathname + location.hash);
    seen = location.search;
    draw();
  }

  /** Redraw the bar and point at this step's part of the page. Runs after each drawing of the page. */
  function draw() {
    main.querySelector('.tour-target')?.classList.remove('tour-target');
    bar.hidden = !running();
    if (bar.hidden) { bar.replaceChildren(); return; }
    if (waiting) {
      bar.dataset.now = 'waiting';
      bar.innerHTML = '<div class="tour-words"><h2 id="tour-title" tabindex="-1">The tour is waiting for a draft</h2><p>It uses a sample email that waits for review, and there is none now. ' +
        'If research is running, try again in a few seconds.</p></div><div class="tour-actions">' + button('End tour', { action: 'tour-end' }) + button('Try again', { action: 'tour-return', style: 'primary' }) + '</div>';
      return;
    }
    const index = at();
    const here = onStep();
    const last = index === steps.length - 1;
    const done = last && !here && onPage();  // They approved or skipped the last step's draft.
    const step = steps[index];
    const now = [index, here, done, step.title, step.text].join();
    if (bar.dataset.now !== now || !bar.firstChild) {  // Redrawing it each time would take the focus from its buttons.
      bar.dataset.now = now;
      bar.innerHTML = '<div class="tour-words"><h2 id="tour-title" tabindex="-1"><span>' + (index + 1) + ' of ' + steps.length + '</span> ' + html(step.title) + '</h2><p>' +
        html(here ? step.text : done ? 'That is the whole tour. Keep going with the drafts, or finish here.' : 'Look around as long as you like. The tour waits here.') + '</p></div><div class="tour-actions">' +
        (here && last || done ? '' : button('End tour', { action: 'tour-end' })) +
        (here || done ? (index ? button('Back', { action: 'tour-back' }) : '') + button(last ? 'Finish' : 'Next', { action: last ? 'tour-end' : 'tour-next', style: 'primary' })
          : button('Back to the tour', { action: 'tour-return', style: 'primary' })) + '</div>';
    }
    if (here) main.querySelector(step.target)?.classList.add('tour-target');
  }

  // Back and Forward between two steps on one page change only the query, which no hashchange reports.
  window.addEventListener('popstate', () => {
    if (location.search === seen) return;
    seen = location.search;
    fresh = true;
    arrive();
  });

  return {
    draw,
    /** After the data has loaded: find the steps, and open the one the address names unless it also names a page.
     *  True when that changed the address. */
    start() {
      if (!asked()) return false;
      if (!state.accounts.some(account => account.mode === 'demo')) { end(); return false; }
      seen = location.search;
      fresh = true;
      return this.prepare();
    },
    /** Before a page is drawn: correct an address that cannot open, and open the step's stop in the review queue. */
    prepare() {
      if (!asked()) return false;
      refresh();
      if (waiting) {
        waiting = !steps.length || atStep();  // Away from the steps, the tour just waits for them to come back.
        return false;
      }
      const opens = !location.hash || unknown() || older();
      fresh = false;
      if (opens) history.replaceState(null, '', address(at()));
      if (onPage() && steps[at()].review) state.reviewId = steps[at()].review;
      return opens;
    },
    /** After a new page: show the step and move the focus to its title. False when no step is on screen. */
    show() {
      if (!waiting && running() && !onPage() && at() === steps.length - 1) end();
      if (!onStep()) return false;
      main.querySelector('.tour-target')?.scrollIntoView({ block: 'nearest' });
      document.getElementById('tour-title').focus({ preventScroll: true });
      return true;
    },
    act(action) {
      if (action === 'tour-end') { end(); main.focus({ preventScroll: true }); }
      else open(at() + ({ 'tour-next': 1, 'tour-back': -1 }[action] ?? 0));
    }
  };
}
