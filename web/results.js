import { alert, button, count, html, icon, isReadOnly, options, pageHead, panel, when } from './ui.js';
import { anchor, channelLabel, path } from './workspace.js';
import { approver } from './team.js';

const kinds = [['sent','Sent, no answer yet'],['replied','Replied'],['meeting','Meeting booked'],['declined','Said no']];
const wordFor = kind => kinds.find(([key]) => key === kind)?.[1] ?? kind;
const sentChannels = ['email','linkedin','cold_call','follow_up'];
export const ENOUGH = 20;  // Below this many sent messages a percentage says more than the numbers do.

export const outcomeOf = (state, draft) => (state.outcomes ?? []).find(item => item.draft_id === draft.id);

/** The words beside a draft in a list, when something is recorded. */
export function outcomeNote(state, draft) {
  const found = outcomeOf(state,draft);
  return found ? '<span class="muted"> · ' + html(wordFor(found.kind)) + '</span>' : '';
}

/** In the Studio, under the draft. `fixed` is the sample nobody changes. */
export function outcomePanel(state, draft, fixed) {
  const found = outcomeOf(state,draft);
  if (fixed || !sentChannels.includes(draft.channel) || (!found && (draft.status !== 'approved' || isReadOnly()))) return '';
  const who = found && approver(state,found.actor);
  const about = !found ? '' : found.version !== draft.version
    ? 'This is about version ' + found.version + ', which was sent before the draft changed.' + (draft.status === 'approved' ? ' To record this version instead, clear it first.' : '') + ' It still counts.'
    : draft.status !== 'approved' ? 'The approval was taken back after this was recorded. The message had already gone out, so it still counts.' : '';
  const choices = isReadOnly() ? '<p><strong>' + html(wordFor(found.kind)) + '</strong></p>'
    : '<div class="outcomes" role="group" aria-label="What happened">' + kinds.map(([kind, text]) =>
      '<button type="button" class="button secondary" data-action="record-outcome" data-value="' + html([draft.id,kind,draft.version].join('~')) + '" aria-pressed="' + (found?.kind === kind) + '">' + (found?.kind === kind ? icon('check',16) : '') + html(text) + '</button>').join('') + '</div>';
  return panel('What happened',choices + '<div class="outcome-foot fine muted"><p>' + (found
    ? 'Recorded as “' + html(wordFor(found.kind)) + '”' + (who ? ' by ' + html(who) : '') + ' · ' + html(when(found.recorded_at)) + '.' + (about ? ' ' + html(about) : '')
    : 'Choose one after you send this message yourself. SignalOps does not send it or read your mail.') + '</p>' +
    (found && !isReadOnly() ? button('Clear',{action:'clear-outcome',value:draft.id,small:true}) : '') + '</div>',{className:'outcome-panel'});
}

const share = row => row.sent < ENOUGH ? '<span class="muted">Too few to compare</span>' : '<strong>' + Math.round(row.replied / row.sent * 100) + '%</strong>';

/** The roles repeat what a table says already. On a phone its parts are laid out as blocks, and some browsers then forget. */
function table(name, first, rows) {
  const most = Math.max(...rows.map(row => row.sent));
  const cell = (title, value, style = '') => '<td role="cell" data-label="' + title + '"' + style + '>' + value + '</td>';
  return '<table class="results" role="table" aria-label="' + name + '"><thead role="rowgroup"><tr role="row">' + [first,'Sent','Answered','Meetings','Said no','Share answered'].map(title =>
    '<th scope="col" role="columnheader">' + title + '</th>').join('') + '</tr></thead><tbody role="rowgroup">' + rows.map(row => '<tr role="row" data-testid="result-row"><th scope="row" role="rowheader">' + html(row.label ?? row.name) + '</th>' +
    cell('Sent','<span class="sent"><span>' + row.sent + '</span><span class="bar" aria-hidden="true"><span style="width:' + Math.round(row.sent / most * 100) + '%"></span></span></span>') +
    cell('Answered',row.replied) + cell('Meetings',row.meetings) + cell('Said no',row.declined) + cell('Share answered',share(row)) + '</tr>').join('') + '</tbody></table>';
}

/** What to do next. `empty` in ui.js starts at h3, and here nothing stands between it and the h1. */
const first = (title, text, action) => panel(title,'<div class="section-text"><p>' + html(text) + '</p></div><div class="panel-body">' + action + '</div>');

function nothing(state, found) {
  if (!found.approved) return first('No approved messages yet','Approve a draft, send it yourself, then record what happened to it.',anchor('Open the review queue',path('review'),'','primary'));
  // Simulated companies are left out once a live campaign is in view, so do not point at one of them.
  const seen = state.accounts.filter(item => state.details.find(({id}) => id === item.id)?.drafts.some(draft => draft.status === 'approved' && sentChannels.includes(draft.channel)) && (!state.resultsCampaign || item.campaign_id === state.resultsCampaign) && (found.simulated || item.mode === 'live'));
  return first('Nothing recorded yet',(found.approved === 1 ? '1 message is' : found.approved + ' messages are') + ' approved. After you send a message, open it in Outreach Studio and choose what happened.',
    anchor(seen.length ? 'Open ' + seen[0].name : 'Open accounts',seen.length ? path('account',seen[0].id) : path('accounts'),'','primary'));
}

export function resultsPage(state) {
  const found = state.results;
  const filter = state.campaigns.length > 1 ? '<label class="picker"><span class="sr-only">Campaign</span><select id="results-campaign">' +
    options([['','All campaigns'],...state.campaigns.map(item => [item.id,item.name])],state.resultsCampaign) + '</select></label>' : '';
  return pageHead('Results','What happened to the messages you sent.',filter) +
    (found.simulated ? alert('These companies are simulated, so the numbers only show how this page works.') : '') + (found.sent
      ? '<p class="results-said">' + count(found.sent,'message') + ' sent, ' + found.replied + ' answered, ' + count(found.meetings,'meeting') + '</p>' +
        '<p class="muted results-note">People record these by hand. They do not show that the signal caused the reply. ' + (found.approved === 1 ? '1 message is' : found.approved + ' messages are') + ' approved now.</p>' +
        '<div class="sections">' + panel('What opened conversations',table('Results by signal','Signal',found.by_signal),{text:'The strongest signal when the message was first recorded'}) +
        panel('Where',table('Results by channel','Channel',found.by_channel.map(row => ({ ...row, label:channelLabel(row.name) }))),{text:'An answer is a reply, a meeting or a no'}) + '</div>'
      : nothing(state,found));
}
