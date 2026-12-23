import { badge, button, empty, html, icon, options, pageHead } from './ui.js';
import { draftLines, reviewBadge, unsourced } from './account.js';
import { activeRun, anchor, channelLabel, path, scoreMark } from './workspace.js';

const checks = [['','All waiting'],['ready','Checks passed'],['attention','Needs attention']];
const channels = ['email','linkedin','cold_call','follow_up','objections','handoff'];
const clean = item => item.draft.review.status === 'pass' && !unsourced(item.draft.review).length;

/** Every waiting draft that matches the filters, best account first. */
export function reviewItems(state) {
  const { checks: wanted = '', channel = '' } = state.reviewFilters;
  return state.review.flatMap(account => account.drafts.map(draft => ({ account, draft })))
    .filter(item => (!channel || item.draft.channel === channel) && (!wanted || clean(item) === (wanted === 'ready')));
}

/** The draft on screen. When it leaves the queue, the one that took its place is next. */
export function currentReview(state) {
  const items = reviewItems(state);
  const found = items.findIndex(item => item.draft.id === state.reviewId);
  const index = found >= 0 ? found : Math.min(state.reviewIndex, items.length - 1);
  return { items, index, item: items[index] };
}

function filters(state) {
  const { checks: wanted, channel } = state.reviewFilters;
  return '<div class="review-filters"><label class="field"><span>Checks</span><select id="review-checks">' + options(checks,wanted) + '</select></label>' +
    '<label class="field"><span>Channel</span><select id="review-channel">' +
    options([['','All channels'],...channels.map(key => [key,channelLabel(key)])],channel) + '</select></label></div>';
}

function reviewCard(state, { items, index, item }) {
  const { account, draft } = item;
  const running = state.runs.some(run => run.campaign_id === account.campaign_id && activeRun(run));
  const issues = draft.review.issues ?? [];
  return '<article class="panel review-card" data-testid="review-draft" data-draft-id="' + html(draft.id) + '" data-channel="' + html(draft.channel) + '">' +
    '<header class="review-head"><div><p class="fine muted">' + (index + 1) + ' of ' + items.length + '</p>' +
    '<h2 id="review-title" tabindex="-1">' + html(channelLabel(draft.channel)) + ' to <a href="' + path('account',account.id) + '">' + html(account.name) + '</a></h2>' +
    '</div><div class="cluster">' + scoreMark(account.score) +
    (account.mode === 'demo' ? badge('demo','Simulated account') : badge('live','Live research')) +
    reviewBadge(draft.review) + '</div></header>' +
    (issues.length ? '<div class="review-issues">' + icon('alert',17) + '<ul>' + issues.map(issue => '<li>' + html(issue) + '</li>').join('') + '</ul></div>' : '') +
    '<div class="review-body">' + (draftLines(account,draft.review,{quotes:true}) || '<p class="line-text">' + html(draft.body) + '</p>') + '</div>' +
    (running ? '<p class="fine muted review-wait">This campaign is running. Approve after it finishes.</p>' : '') +
    '<footer class="review-actions"><div class="cluster">' +
    button('Back',{action:'review-back',icon:'back',disabled:index === 0}) +
    button('Skip',{action:'review-skip',disabled:index >= items.length - 1}) + '</div><div class="cluster">' +
    anchor('Edit in Studio',path('outreach',account.id) + '?channel=' + encodeURIComponent(draft.channel),'edit') +
    button('Approve and next',{action:'review-approve',value:draft.id,style:'primary',icon:'check',disabled:running || draft.review.status !== 'pass'}) +
    '</div></footer></article>';
}

export function reviewPage(state) {
  const view = currentReview(state);
  const waiting = state.review.reduce((total,account) => total + account.drafts.length,0);
  const head = pageHead('Review queue','Read each draft beside its sources, then approve it or fix it.');
  if (!waiting) {
    return head + '<div class="panel">' + (state.accounts.length
      ? empty('Nothing waiting for review','Every draft here is approved. Export them for your sequencer or CRM.','check',button('Export',{action:'export',icon:'download',style:'primary'}))
      : empty('No drafts yet','Run a campaign to research accounts and draft outreach.','outreach',anchor('View campaigns',path('campaigns'),'arrow'))) + '</div>';
  }
  return head + filters(state) + (view.item ? reviewCard(state,view)
    : '<div class="panel">' + empty('No drafts match these filters',waiting + ' still waiting in total.','filter',button('Clear filters',{action:'review-clear'})) + '</div>');
}
