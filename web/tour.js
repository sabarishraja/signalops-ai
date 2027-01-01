import { button, html } from './ui.js';
import { needsSource } from './lines.js';
import { path, sharedSample } from './workspace.js';

/** The steps this person can take, from the sample drafts that wait for review. `review` is the stop to open there. */
export function tourSteps(state) {
  const waiting = state.review.filter(account => account.mode === 'demo');
  const best = waiting.find(account => account.signals.length && !needsSource(account) && account.drafts.some(draft => draft.channel === 'email'));
  const held = waiting.find(needsSource);
  if (!best) return [];
  const pages = best.evidence.length;
  return [
    { hash: path('account', best.id), target: '.fact-row .quote', title: 'Start with a reason to write',
      text: 'SignalOps read ' + pages + (pages === 1 ? ' page' : ' pages') + ' about ' + best.name + ', a fictional company. The yellow sentence is why now is a good time to write.' },
    { hash: path('outreach', best.id) + '?channel=email', target: '.lines', title: 'Check every line of the email',
      text: 'Yellow lines come from a page, quoted beside them. Lilac lines come from the seller’s own profile. The rest are greetings and questions.' },
    held && { hash: path('review'), review: held.id, target: '.held-facts', title: 'No reason, no message',
      text: 'Nothing on ' + held.name + '’s pages gives a reason to write. So every draft is held, and nobody can approve one until there is a source.' },
    { hash: path('review'), review: best.drafts.find(draft => draft.channel === 'email').id, target: '.action-bar', title: 'A person decides',
      text: 'SignalOps never sends anything. ' + (sharedSample(state, best) ? 'Everyone shares this sample, so make your own copy to edit and approve its drafts.' : 'Read the lines, then approve the draft or change it in the Studio.') }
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
  let seen = location.search;

  const at = () => {
    const number = Number(new URLSearchParams(location.search).get('tour'));
    return Number.isInteger(number) && number >= 1 && number <= steps.length ? number - 1 : 0;
  };
  const running = () => asked() && steps.length > 0;
  const onStep = () => running() && steps[at()].hash === location.hash;
  const address = index => location.pathname + '?tour=' + (index + 1) + steps[index].hash;

  function open(index) {
    steps = tourSteps(state);  // They may have made their own copy, or approved something, since the last step.
    if (!steps.length) { end(); return; }
    history.pushState(null, '', address(Math.max(0, Math.min(steps.length - 1, index))));
    seen = location.search;
    arrive();
  }

  function end() {
    history.replaceState(null, '', location.pathname + location.hash);
    seen = location.search;
    draw();
  }

  /** Redraw the bar and point at this step's part of the page. Runs after each drawing of the page. */
  function draw() {
    main.querySelector('.tour-target')?.classList.remove('tour-target');
    bar.hidden = !running();
    if (bar.hidden) { bar.replaceChildren(); return; }
    const index = at();
    const here = onStep();
    const last = index === steps.length - 1;
    const step = steps[index];
    const now = [index, here, step.title].join();
    if (bar.dataset.now !== now || !bar.firstChild) {  // Redrawing it each time would take the focus from its buttons.
      bar.dataset.now = now;
      bar.innerHTML = '<div class="tour-words"><h2 id="tour-title" tabindex="-1"><span>' + (index + 1) + ' of ' + steps.length + '</span> ' + html(step.title) + '</h2><p>' +
        html(here ? step.text : 'Look around as long as you like. The tour waits here.') + '</p></div><div class="tour-actions">' +
        (here && last ? '' : button('End tour', { action: 'tour-end' })) +
        (here ? (index ? button('Back', { action: 'tour-back' }) : '') + button(last ? 'Finish' : 'Next', { action: last ? 'tour-end' : 'tour-next', style: 'primary' })
          : button('Back to the tour', { action: 'tour-return', style: 'primary' })) + '</div>';
    }
    if (here) main.querySelector(step.target)?.classList.add('tour-target');
  }

  // Back and Forward between two steps on one page change only the query, which no hashchange reports.
  window.addEventListener('popstate', () => {
    if (location.search === seen) return;
    seen = location.search;
    arrive();
  });

  return {
    draw,
    /** After the data has loaded: find the steps, and open the one the address names unless it also names a page.
     *  True when that changed the address. */
    start() {
      if (!asked()) return false;
      steps = tourSteps(state);
      if (!steps.length) { end(); return false; }
      const opens = !location.hash;
      if (opens) history.replaceState(null, '', address(at()));
      seen = location.search;
      this.prepare();
      return opens;
    },
    /** Before a step's page is drawn: open its stop in the review queue. */
    prepare() {
      if (onStep() && steps[at()].review) state.reviewId = steps[at()].review;
    },
    /** After a new page: show the step and move the focus to its title. False when no step is on screen. */
    show() {
      if (running() && !onStep() && at() === steps.length - 1) end();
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
