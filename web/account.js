import { alert, badge, button, count, empty, html, icon, label, list, options, pageHead, panel, safeLink, when, isReadOnly } from './ui.js';
import { draftState, lineTable, needsSource, partsOf, quoteBlock, sourceButton, unsourced } from './lines.js';
import { activeRun, anchor, channelLabel, ownSample, path, sampleNote, sharedSample } from './workspace.js';
import { freshEvidence } from './monitoring.js';
import { feedbackPanel, openRequests } from './feedback.js';
import { approver } from './team.js';
import { groundNote, leftOut, nearMissPanel, verdictLine, visitsPanel } from './agents.js';
import { contactsPanel } from './contacts.js';
import { outcomeNote, outcomePanel } from './results.js';

export const channels = ['email','linkedin','cold_call','follow_up','objections','handoff'];

/** The dialog body for one stored page: everything known about it. */
export function evidenceRecord(record, account) {
  const simulated = record.simulated ?? account.mode === 'demo';
  const url = safeLink(record.url);
  return '<article class="source-record"><h3>' + html(record.title || 'Source') + '</h3><blockquote>“' + html(record.excerpt) + '”</blockquote>' +
    '<dl class="facts-grid"><dt>Kind</dt><dd>' + (simulated ? 'Simulated source' : 'Public source') + '</dd><dt>Type</dt><dd>' + html(label(record.source_type || 'Unknown')) +
    '</dd><dt>Published</dt><dd>' + when(record.published_at) + '</dd><dt>Retrieved</dt><dd>' + when(record.retrieved_at) + '</dd></dl>' +
    (url && !simulated ? '<p><a class="link" href="' + html(url) + '" target="_blank" rel="noopener noreferrer">Open public source ' + icon('link',14) + '</a></p>'
      : record.url && simulated ? '<p class="muted break">' + html(record.url) + '</p>' : '') + '</article>';
}

const row = (name, aside, body) => '<div class="fact-row"><div><h3>' + html(name) + '</h3>' + (aside ? '<p>' + html(aside) + '</p>' : '') + '</div><div>' + body + '</div></div>';
const confidence = value => value == null || value === '' ? 'Confidence unknown'
  : (typeof value === 'number' ? Math.round(value * 100) + '%' : label(value)) + ' confidence';

function whyNow(state, account) {
  const verdicts = state.verdicts ?? [];
  const fixed = sharedSample(state,account);
  const out = leftOut(account,verdicts,fixed);
  if (!account.signals.length && out) {
    return panel('Why now','<div class="none-found"><h3>No signal is claimed.</h3><p>SignalOps stored ' + count(account.evidence.length,'public page') +
      ' for this company. Apart from what people here marked wrong, nothing in ' + (account.evidence.length === 1 ? 'it shows' : 'them shows') + ' an initiative or a business event worth writing about.</p>' + out + '</div>');
  }
  if (!account.signals.length) {
    return panel('Why now','<div class="none-found"><h3>No signal traces to a source, so none is claimed.</h3><p>SignalOps stored ' + count(account.evidence.length,'public page') +
      ' for this company. ' + (account.evidence.length === 1 ? 'It does' : 'They do') + ' not show an initiative or a business event worth writing about.</p></div>');
  }
  const fresh = freshEvidence(state);
  const used = new Set(account.signals.flatMap(signal => signal.evidence_ids.map(String)));
  return panel('Why now',account.signals.map(signal => row(signal.category,confidence(signal.confidence) + (signal.points ? ' · ' + count(signal.points,'point') : ''),
    account.evidence.filter(item => signal.evidence_ids.map(String).includes(String(item.id))).map(item => {
      const ground = signal.grounds?.find(found => found.evidence_id === item.id);
      return quoteBlock(account,item,{fresh:fresh.has(String(item.id)),ground:ground?.quote,note:groundNote(ground)});
    }).join('') +
    (signal.implication ? '<p><strong>What it may mean:</strong> ' + html(signal.implication) + '</p>' : '') + verdictLine(account,signal,verdicts,fixed))).join('') + out,
    {text:count(account.signals.length,'signal') + ' from ' + count(used.size,'source') + '. Buying intent is unknown.'});
}

const lowerFirst = text => /^[A-Z][a-z]/.test(text) ? text[0].toLowerCase() + text.slice(1) : text;

function productFit(account) {
  if (!account.recommendations.length) return panel('Where the product may fit','<p class="section-text">Unknown. Collect stronger evidence before suggesting a product.</p>');
  return panel('Where the product may fit',account.recommendations.map(item => {
    const docs = safeLink(item.url);
    return row(item.product,'','<span class="chip chip-sel">Seller claim</span><p class="fit-text">' + html(item.problem) + ' ' + html(item.value) + '</p>' +
      (item.disqualifiers?.length ? '<p><strong>Weak fit if:</strong> ' + html(lowerFirst(item.disqualifiers.join(' '))) + '</p>' : '') +
      (item.questions?.length ? '<p><strong>Worth asking:</strong> ' + html(item.questions.join(' ')) + '</p>' : '') +
      (docs ? '<p><a class="link" href="' + html(docs) + '" target="_blank" rel="noopener noreferrer">Product page</a></p>' : ''));
  }).join(''),{text:'Hypothesis to test in conversation'});
}

/** Pages that back no signal. They are stored, so they are shown. */
function otherPages(account) {
  const used = new Set(account.signals.flatMap(signal => signal.evidence_ids.map(String)));
  const rest = account.evidence.filter(item => !used.has(String(item.id)));
  if (!rest.length) return '';
  return panel(account.signals.length ? 'Other stored pages' : 'Stored pages','<div class="section-text">' + rest.map(item => quoteBlock(account,item)).join('') + '</div>');
}

const statusText = {
  approved: () => '<span class="status ok">Approved</span>', ready: () => '<span class="status strong">Ready</span>', held: () => '<span class="status warn">Held</span>',
  check: draft => '<span class="status bad">' + count(unsourced(draft.review).length,'line') + ', no source</span>'
};
const statusOf = draft => statusText[draft.status === 'approved' ? 'approved' : draftState(draft)](draft);

function draftList(state, account) {
  if (!account.drafts.length) return panel('Drafts','<p class="section-text muted">Drafts appear when research finds enough to write from.</p>');
  if (needsSource(account)) {
    return panel('Drafts','<p class="section-text"><strong class="warn">' + account.drafts.length + ' held.</strong> None passed the checks, so none can be approved. <a class="link" href="' + path('outreach',account.id) + '">Open in Studio</a></p>');
  }
  return panel('Drafts','<ul class="draft-list">' + account.drafts.map(draft => '<li><a href="' + path('outreach',account.id) + '?channel=' + encodeURIComponent(draft.channel) + '">' +
    html(channelLabel(draft.channel)) + '</a><span>' + statusOf(draft) + outcomeNote(state,draft) + '</span></li>').join('') + '</ul>');
}

function scorePanel(account) {
  const rows = account.score_breakdown;
  return panel('Fit score',rows.length ? '<div class="scores">' + rows.map(item => {
    const percent = Math.max(0,Math.min(100,Math.round(Number(item.points) / Number(item.max) * 100))) || 0;
    return '<div class="score-row" data-testid="score-dimension"><span>' + html(item.label) + '</span><span class="bar" aria-hidden="true"><span style="width:' + percent + '%"></span></span><strong>' +
      html(item.points) + ' / ' + html(item.max) + '</strong></div>';
  }).join('') + '</div><p class="fine muted">A guide to what to research first. It does not predict a purchase.</p><details class="reasons"><summary>Why these points</summary>' +
    list(rows.map(item => item.label + ': ' + item.reason)) + '</details>' : '<p class="section-text muted">Scored after research finishes.</p>',
    {action:'<p class="score-total"><strong>' + html(account.score) + '</strong> of 100</p>'});
}

function sideNotes(state, account) {
  const gaps = account.action?.gaps ?? [];
  return contactsPanel(state,account,state.contacts,sharedSample(state,account)) +
    (gaps.length && account.signals.length ? panel('Still to confirm',list(gaps)) : '') +
    (account.research_notes?.length ? panel('Research notes',list(account.research_notes)) : '');
}

export function accountPage(state, account) {
  const waiting = account.drafts.filter(draft => draft.status !== 'approved');
  const weak = needsSource(account);
  const action = weak || !account.drafts.length ? button('Add a source',{action:'add-source',value:account.id,icon:'plus',style:'primary'})
    : waiting.length ? button('Review ' + count(waiting.length,'draft'),{action:'review-account',value:account.id,style:'primary'})
      : anchor('Open in Studio',path('outreach',account.id),'','primary');
  const facts = [account.industry,account.geography,account.size && (/\d$/.test(account.size) ? account.size + ' people' : account.size),account.domain,account.mode === 'demo' ? 'Simulated account' : 'Live research'].filter(item => item && item !== 'Unknown');
  return '<a class="link back-link" href="' + path('accounts') + '">All accounts</a><div class="page-head account-head"><div><h1>' + html(account.name) + '</h1><p>' + html(facts.join(' · ')) + '</p></div><div class="page-actions">' + action + '</div></div>' +
    '<div class="split wide-gap"><div>' + whyNow(state,account) + productFit(account) +
    (account.signals.length ? '' : panel('What to do next',list(['Add a relevant company page, such as a launch, a job post or an engineering note','Run the research again','Leave this account out if nothing turns up']))) +
    nearMissPanel(account,sourceButton) + otherPages(account) + visitsPanel(account) + '</div><div>' + draftList(state,account) + scorePanel(account) + sideNotes(state,account) + '</div></div>';
}

function channelTabs(account, selected) {
  return '<div class="tabs" role="tablist" aria-label="Channels">' + channels.map(key => {
    const draft = account.drafts.find(item => item.channel === key);
    const status = draft?.status === 'approved' ? 'approved' : draft ? draftState(draft) : '';
    const note = status === 'approved' ? badge('approved') : status === 'check' ? '<span class="status bad">' + unsourced(draft.review).length + ' no source</span>'
      : status === 'held' ? '<span class="status warn">Held</span>' : '';
    return '<button type="button" class="tab" role="tab" id="studio-tab-' + key + '" aria-controls="studio-tab-panel" aria-selected="' + (selected === key) + '" tabindex="' + (selected === key ? 0 : -1) +
      '" data-action="studio-tab" data-value="' + key + '">' + html(channelLabel(key)) + note + '</button>';
  }).join('') + '</div>';
}

/** Undo is offered only while an approval has not left SignalOps. */
export const canUndo = state => !state.settings.webhook?.configured && !state.settings.crm?.configured;

export function studioActions(state, account, draft) {
  if (sharedSample(state,account)) return '<div class="cluster">' + button('Copy text',{action:'copy-draft'}) + '</div><div class="cluster">' + ownSample() + '</div>';
  const running = state.runs.some(run => run.campaign_id === account.campaign_id && activeRun(run));
  const left = button('Copy text',{action:'copy-draft'}) + button('Write it again',{action:'regenerate-draft',value:draft.id,disabled:running});
  let right;
  if (state.edits.has(draft.id)) {
    right = '<span class="status warn" role="status">Unsaved edits. Save before you approve.</span>' + button('Discard edits',{action:'discard-edits',value:draft.id}) +
      button('Save and check',{action:'save-draft',value:draft.id,style:'primary',icon:'check',disabled:running});
  } else if (draft.status === 'approved') {
    right = '<span class="status ok" role="status">Approved ' + (approver(state,draft.approved_by) ? 'by ' + html(approver(state,draft.approved_by)) + ' · ' : '') + html(when(draft.approved_at)) + '</span>' +
      (canUndo(state) ? button('Undo approval',{action:'undo-approval',value:draft.id,disabled:running}) : '');
  } else {
    const status = draftState(draft);
    right = '<span class="send-note">' + (status === 'held' ? 'Held until the checks pass' : openRequests(state,draft.id).length ? 'Held until the request for a change is resolved' : 'Nothing is sent from SignalOps') + '</span>' +
      button(status === 'check' ? 'Review and approve' : 'Approve draft',{action:'approve-draft',value:draft.id,style:'primary',icon:'check',disabled:running || status === 'held' || openRequests(state,draft.id).length > 0});
  }
  return '<div class="cluster">' + left + '</div><div class="cluster">' + right + '</div>';
}

export function studioPage(state, account) {
  if (!account) return pageHead('Outreach Studio','Edit drafts line by line.') + empty('No drafts yet','Run a campaign to research accounts and draft outreach.',anchor('View campaigns',path('campaigns')));
  const channel = state.studioTab;
  const draft = account.drafts.find(item => item.channel === channel);
  const running = state.runs.some(run => run.campaign_id === account.campaign_id && activeRun(run));
  const picker = '<label class="picker"><span class="sr-only">Account</span><select id="studio-account">' + options(state.accounts.map(item => [item.id,item.name]),account.id) + '</select></label>';
  const fixed = sharedSample(state,account);
  const fix = (line, name) => fixed ? '' : button('Cite a source',{action:'cite-source',value:line,small:true}) +
    (name === 'Subject' ? '' : button('Remove line',{action:'remove-line',value:line,small:true}));
  return '<div class="studio">' + pageHead(account.name,isReadOnly() || fixed ? 'Each line, beside what backs it.' : 'Edit any line in place. Its label is checked again when you save.',picker + anchor('Open account',path('account',account.id))) +
    channelTabs(account,channel) + '<div role="tabpanel" id="studio-tab-panel" aria-labelledby="studio-tab-' + channel + '">' + (draft
      ? (running ? alert('A campaign run is updating this account. Save and approve after it finishes.') : '') + (fixed ? alert(sampleNote) : '') + (draft.review.issues ?? []).map(issue => alert(issue,'warning')).join('') +
        lineTable(account,draft,{heading:channelLabel(channel) + ' draft',edit:state.edits.get(draft.id) ?? partsOf(draft.body,draft.review.lines),editing:!fixed,fix}) +
        (fixed ? '' : '<div class="line-add">' + button('Add a line',{action:'add-line',icon:'plus',small:true}) + '</div>') +
        ((draft.review.rounds ?? 1) > 1 ? '<p class="fine muted">The writer revised this once after the fact-check.</p>' : '') + crmLine(state,account,draft) + outcomePanel(state,draft,fixed) + feedbackPanel(state,draft) +
        '<p class="form-error" id="draft-error" role="alert"></p>'
      : empty('No ' + channelLabel(channel).toLowerCase() + ' draft','Outreach needs account evidence and an angle for the conversation.')) + '</div>' +
    (draft ? '<footer class="action-bar" id="studio-actions" data-draft-id="' + html(draft.id) + '">' + studioActions(state,account,draft) + '</footer>' : '') + '</div>';
}

/** The stored quotes a writer can put in place of a line. The checker still decides the label. */
export function citeDialog(account, index) {
  if (!account.evidence.length) return '<p>No pages are stored for ' + html(account.name) + ' yet. Add a source from its account page.</p>';
  return '<ul class="cite-list">' + account.evidence.map(item => '<li><p>“' + html(item.excerpt) + '”</p><div>' + sourceButton(account,item) +
    button('Use these words',{action:'use-quote',value:index + '~' + item.id,small:true}) + '</div></li>').join('') + '</ul>';
}

function crmLine(state, account, draft) {
  if (!state.settings.crm?.configured) return '';
  let text;
  if (account.mode !== 'live') text = 'Demo accounts are fictional and are not sent to HubSpot.';
  else if (draft.status !== 'approved') text = 'When approved, this draft is added to HubSpot as a note on the company, with its sources.';
  else if ((state.crmSyncs ?? []).some(sync => sync.draft_id === draft.id && sync.version === draft.version)) text = 'In HubSpot: added as a note on the company.';
  else return '<div class="cluster" data-testid="crm-status"><span class="fine muted">Not in HubSpot yet.</span>' + button('Send to HubSpot',{action:'sync-crm',value:draft.id,small:true}) + '</div>';
  return '<p class="fine muted" data-testid="crm-status">' + html(text) + '</p>';
}
