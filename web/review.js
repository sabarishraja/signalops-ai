import { alert, button, html, isReadOnly } from './ui.js';
import { chip, draftState, lineSummary, lineTable, needsSource, tally } from './lines.js';
import { changeAsked, feedbackPanel, openRequests } from './feedback.js';
import { activeRun, anchor, channelLabel, ownSample, path, sampleNote, sharedSample } from './workspace.js';

/** Every stop in the queue, best account first. An account with nothing to write about is one stop, not six. */
export function reviewStops(state) {
  return state.review.flatMap(account => needsSource(account) ? [{ account, id: account.id, held: true }]
    : account.drafts.map(draft => ({ account, draft, id: draft.id })));
}

/** The stop on screen. When its draft leaves the queue, the one that took its place is next. */
export function currentReview(state) {
  const items = reviewStops(state);
  const found = items.findIndex(item => item.id === state.reviewId);
  const index = found >= 0 ? found : Math.min(state.reviewIndex, items.length - 1);
  return { items, index, item: items[index] };
}

const rowStatus = { ready: ['ok', 'Ready'], check: ['bad', ''], held: ['warn', 'Held'] };

function draftStatus(state, draft) {
  if (openRequests(state, draft.id).length) return '<span class="status warn">Change asked</span>';
  const [tone, text] = rowStatus[draftState(draft)];
  return '<span class="status ' + tone + '">' + (text || draft.review.lines.filter(line => line.kind === 'unsupported').length + ' no source') + '</span>';
}

function accountStatus(state, account) {
  const { ready, check, held } = tally(account.drafts, changeAsked(state));
  if (check) return '<span class="status bad">' + check + ' to check</span>';
  if (held) return '<span class="status warn">' + held + ' held</span>';
  return '<span class="status plain">' + ready + ' ready</span>';
}

function queueList(state, stop) {
  const { ready, check, held } = tally(state.review.flatMap(account => account.drafts), changeAsked(state));
  return '<nav class="queue" aria-label="Drafts waiting"><header><h2>' + (ready + check + held) + ' waiting</h2><p>' + ready + ' ready · ' + (check + held) + ' need attention</p></header><ul>' +
    state.review.map(account => {
      const open = account.id === stop.account.id;
      const first = needsSource(account) ? account.id : account.drafts[0].id;
      const row = (id, current, body, extra = '') => '<button type="button" class="queue-row ' + extra + '" data-action="review-open" data-value="' + html(id) + '"' + (current ? ' aria-current="true"' : '') + '>' + body + '</button>';
      return '<li>' + row(first, open && stop.held, '<strong>' + html(account.name) + '</strong>' + accountStatus(state, account)) +
        (open && !stop.held ? '<ul>' + account.drafts.map(draft => '<li>' + row(draft.id, draft.id === stop.id, '<span>' + html(channelLabel(draft.channel)) + '</span>' + draftStatus(state, draft), 'inner') + '</li>').join('') + '</ul>' : '') + '</li>';
    }).join('') + '</ul></nav>';
}

function position(state, stop) {
  const before = state.review.slice(0, state.review.indexOf(stop.account)).reduce((total, account) => total + account.drafts.length, 0);
  const place = before + (stop.held ? 0 : stop.account.drafts.indexOf(stop.draft)) + 1;
  return '<p class="review-place">' + place + ' of ' + state.review.reduce((total, account) => total + account.drafts.length, 0) + ' waiting' + (stop.account.mode === 'demo' ? ' · Simulated account' : '') + '</p>';
}

const steps = (index, last) => button('Back', { action: 'review-back', disabled: index === 0 }) + button('Skip', { action: 'review-skip', disabled: last });

function heldView(state, { items, index, item }) {
  const { account } = item;
  const lines = account.drafts.flatMap(draft => draft.review.lines ?? []).filter(line => line.kind !== 'ask');
  const facts = [['Claim lines that trace to a source', lines.filter(line => line.kind === 'evidence').length + ' of ' + lines.length],
    ['Public pages stored', account.evidence.length], ['Buying signals found', 'None'], ['Fit score', account.score + ' of 100']];
  return '<article class="review-pane" data-testid="review-held">' + position(state, item) +
    '<h1 id="review-title" tabindex="-1">' + html(account.name) + ' needs a source first</h1>' +
    '<p class="review-lead">SignalOps found no reason to contact this company now, so none of its ' + account.drafts.length + ' drafts passed the checks. Approval is held for all of them.</p>' +
    '<dl class="held-facts">' + facts.map(([name, value]) => '<div><dt>' + name + '</dt><dd>' + html(value) + '</dd></div>').join('') + '</dl>' +
    '<p class="held-next">Add a page that shows a relevant initiative, such as a launch, a job post or an engineering note. Then run the research again.</p>' +
    '<div class="cluster">' + button('Add a source', { action: 'add-source', value: account.id, icon: 'plus', style: 'primary' }) + anchor('Open account', path('account', account.id)) + '</div>' +
    '<footer class="action-bar"><div class="cluster">' + steps(index, index >= items.length - 1) + '</div></footer></article>';
}

function draftView(state, { items, index, item }) {
  const { account, draft } = item;
  const running = state.runs.some(run => run.campaign_id === account.campaign_id && activeRun(run));
  const status = draftState(draft);
  const studio = path('outreach', account.id) + '?channel=' + encodeURIComponent(draft.channel);
  const fixed = sharedSample(state, account);
  const fix = (line, name) => fixed ? '' : (name === 'Subject' ? '' : button('Remove line', { action: 'review-remove-line', value: draft.id + '~' + line, small: true, disabled: running })) +
    anchor('Cite a source', studio + '&line=' + line, '', 'secondary small');
  return '<article class="review-pane" data-testid="review-draft" data-draft-id="' + html(draft.id) + '" data-channel="' + html(draft.channel) + '">' + position(state, item) +
    '<h1 id="review-title" tabindex="-1">' + html(channelLabel(draft.channel)) + ' to <a href="' + path('account', account.id) + '">' + html(account.name) + '</a></h1>' +
    '<p class="review-summary">' + lineSummary(draft.review) + '</p>' +
    (draft.review.issues ?? []).map(issue => alert(issue, 'warning')).join('') +
    (running ? alert('This campaign is running. Approve after it finishes.') : '') + (fixed ? alert(sampleNote) : '') +
    lineTable(account, draft, { fix }) + feedbackPanel(state, draft) +
    '<footer class="action-bar"><div class="cluster">' + steps(index, index >= items.length - 1) + '</div><div class="cluster">' +
    '<span class="send-note">Nothing is sent from SignalOps</span>' + anchor(isReadOnly() || fixed ? 'Open in Studio' : 'Edit in Studio', studio) +
    (fixed ? ownSample() : button(status === 'check' ? 'Review and approve' : 'Approve and next', { action: 'review-approve', value: draft.id, style: 'primary', icon: 'check', disabled: running || status === 'held' || openRequests(state, draft.id).length > 0 })) +
    '</div></footer></article>';
}

export function noDrafts(title = 'No drafts to review yet') {
  const rows = [['evidence', 'Traces to a public page, quoted beside the line.'], ['seller', 'Comes from your own company profile.'], ['unsupported', 'Nothing backs it. Fix it, or confirm it yourself.']];
  return '<section class="first-run"><h1>' + title + '</h1><p>Run a campaign and its drafts land here, one at a time, with each line beside whatever backs it.</p><ul>' +
    rows.map(([kind, text]) => '<li>' + chip(kind) + '<span>' + text + '</span></li>').join('') + '</ul><div class="cluster">' +
    anchor('New campaign', '#campaigns/new', 'plus', 'primary') + button('Try it with sample companies', { action: 'try-sample' }) + '</div></section>';
}

export function reviewPage(state) {
  const view = currentReview(state);
  if (view.item) return '<div class="review">' + queueList(state, view.item) + (view.item.held ? heldView(state, view) : draftView(state, view)) + '</div>';
  if (!state.accounts.length) return noDrafts();
  return '<section class="first-run"><h1 id="review-title" tabindex="-1">Nothing is waiting for review</h1><p>Every draft here is approved. Export them for your sequencer or CRM.</p><div class="cluster">' +
    button('Export', { action: 'export', icon: 'download', style: 'primary' }) + anchor('View accounts', path('accounts')) + '</div></section>';
}
