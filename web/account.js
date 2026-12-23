import { alert, badge, button, empty, html, icon, label, list, options, pageHead, panel, safeLink, when } from './ui.js';
import { accountHeader, activeRun, anchor, channelLabel, path, scoreMark } from './workspace.js';
import { alertRecord } from './monitoring.js';

const accountTabs = [['summary','Summary'],['evidence','Evidence'],['signals','Buying signals'],['products','Products & personas'],['outreach','Outreach & review']];
const studioTabs = ['email','linkedin','cold_call','follow_up','objections','handoff'].map(channel => [channel,channelLabel(channel)]);
const text = value => html(value || 'Unknown');
const level = value => {
  if (value == null || value === '') return 'Unknown';
  return typeof value === 'number' && value <= 1 ? Math.round(value * 100) + '%' : label(value);
};
const formatted = value => Array.isArray(value) ? value.join(' · ') : value;
const formatText = value => {
  if (typeof value === 'string') return value;
  return [value?.message ?? value?.text ?? value?.reason ?? value?.code, value?.critical ? '(critical)' : '', value?.severity ? '(' + value.severity + ')' : ''].filter(Boolean).join(' ');
};

function tabs(entries, selected, scope) {
  return '<div class="' + (scope === 'detail' ? 'detail-tabs' : 'studio-tabs') + '" role="tablist" aria-label="' + (scope === 'detail' ? 'Account details' : 'Outreach channels') + '">' +
    entries.map(([key,title]) => '<button type="button" class="tab" role="tab" id="' + scope + '-tab-' + key + '" aria-controls="' + scope + '-tab-panel" aria-selected="' + (selected === key) +
      '" tabindex="' + (selected === key ? '0' : '-1') + '" data-action="' + scope + '-tab" data-value="' + key + '">' + html(title) + '</button>').join('') + '</div>';
}

export function evidenceLinks(account, ids = []) {
  if (!ids.length) return '';
  return '<div class="evidence-links">' + ids.map(id => {
    const item = account.evidence.find(record => String(record.id) === String(id));
    if (!item) return '<span class="muted fine">Unknown evidence reference</span>';
    return '<button type="button" class="evidence-link" data-action="show-evidence" data-value="' + html(account.id + '~' + id) + '">' + icon('source',13) + html(item.title) + '</button>';
  }).join('') + '</div>';
}

export function evidenceRecord(record, account) {
  const simulated = record.simulated ?? account.mode === 'demo';
  const url = safeLink(record.url);
  const sourceBadge = simulated ? badge('demo','Simulated source') : badge('live','Public source');
  return '<article class="record"><div class="record-head"><h3>' + html(record.title || 'Source') + '</h3>' + sourceBadge + '</div>' +
    '<p class="muted">' + html(label(record.source_type || 'Source type unknown')) + ' · Published ' + when(record.published_at) + ' · Retrieved ' + when(record.retrieved_at) + '</p>' +
    '<blockquote>' + html(record.excerpt) + '</blockquote>' +
    (url && !simulated ? '<p><a class="link-small" href="' + html(url) + '" target="_blank" rel="noopener noreferrer">Open public source ' + icon('link',13) + '</a></p>'
      : record.url && simulated ? '<p class="muted break">' + html(record.url) + '</p>' : '') + '</article>';
}

function evidencePanel(account) {
  const notes = account.research_notes ?? [];
  return panel('Source evidence','<div class="panel-body card-list">' +
    (account.evidence.length ? account.evidence.map(record => evidenceRecord(record, account)).join('') :
      empty('No evidence collected','Add a research source or rerun this account when evidence becomes available.','source')) +
    (notes.length ? '<div class="record"><h3>Research notes</h3>' + list(notes) + '</div>' : '') +
    '</div>',{text:account.mode === 'demo' ? 'Simulated records from fictional company fixtures' : 'Source excerpts for the account and its buying signals',glyph:'source'});
}

function signalPanel(account, limit) {
  const signals = account.signals.slice(0,limit ?? account.signals.length);
  return panel('Buying signals','<div class="panel-body card-list">' +
    (signals.length ? signals.map(signal => '<article class="record"><div class="record-head"><h3>' + html(label(signal.category)) + '</h3><span class="cluster">' + (signal.relevance === 'Timing trigger' ? badge('review','Timing') : '') + badge('pending','Inference') + '</span></div>' +
      '<p>' + html(signal.explanation) + '</p>' + (signal.implication ? '<p><strong>Potential implication</strong> ' + html(signal.implication) + '</p>' : '') +
      '<p class="muted">Relevance ' + html(level(signal.relevance)) + ' · Confidence ' + html(level(signal.confidence)) + ' · Recency ' + text(signal.recency) + '</p>' +
      evidenceLinks(account,signal.evidence_ids) + '</article>').join('') :
      empty('No substantiated signals','Available sources offer too little evidence for a buying-signal hypothesis.','signals')) +
    '</div>',{text:'Observed changes can inform discovery questions. Buying intent remains unknown.',glyph:'signals'});
}

function scorePanel(account) {
  return panel('Fit score breakdown','<div class="score-box">' + scoreMark(account.score) + ' ' + (account.priority ? badge(account.priority) : '') + '</div>' +
    '<div class="panel-body">' + (account.score_breakdown.length ? account.score_breakdown.map(row => {
      const percent = Math.max(0, Math.min(100, Math.round((Number(row.points) / Number(row.max)) * 100))) || 0;
      return '<div class="score-row" data-testid="score-dimension"><span class="strong fine">' + html(row.label) + '</span><strong class="fine">' + html(row.points) + ' / ' + html(row.max) + '</strong>' +
        '<div class="bar" aria-hidden="true"><span style="width:' + percent + '%"></span></div><p class="fine muted">' + html(row.reason) + '</p></div>';
    }).join('') : '<p class="fine muted">Score dimensions appear after prioritization.</p>') + '</div>' +
    '<p class="detail-note">The score is a prioritization heuristic. Purchase likelihood remains unvalidated.</p>', {glyph:'campaigns'});
}

function actionPanel(account) {
  const action = account.action;
  return panel('Recommended next action','<div class="panel-body stack compact">' +
    (action?.next_step ? '<h3>' + html(action.next_step) + '</h3>' : '<p class="fine muted">Run account prioritization to get a next action.</p>') +
    (action?.reason ? '<p class="fine">' + html(action.reason) + '</p>' : '') +
    (action?.persona || action?.product ? '<dl class="facts-grid">' + (action.persona ? '<dt>Persona</dt><dd>' + html(action.persona) + '</dd>' : '') +
      (action.product ? '<dt>Product</dt><dd>' + html(action.product) + '</dd>' : '') + '</dl>' : '') +
    (action?.gaps?.length ? '<div class="fine"><strong>Research gaps</strong>' + list(action.gaps) + '</div>' : '') +
    '</div>',{glyph:'arrow'});
}

function productsPanel(account) {
  return panel('Product recommendations','<div class="panel-body card-list">' +
    (account.recommendations.length ? account.recommendations.map(rec => {
      const related = account.signals.filter(signal => (rec.signal_ids ?? []).map(String).includes(String(signal.id)));
      const ids = [...new Set(related.flatMap(signal => signal.evidence_ids || []))];
      const docs = safeLink(rec.url);
      return '<article class="record"><div class="record-head"><h3>' + text(rec.product) + '</h3>' + badge('pending','Hypothesis') + '</div>' +
        '<h4>Hypothesized problem</h4><p>' + html(rec.problem) + '</p><h4>Potential value</h4><p>' + html(rec.value) + '</p><p class="muted">Confidence ' + html(level(rec.confidence)) + '</p>' +
        (related.length ? '<h4>Supporting signals</h4>' + list(related.map(signal => label(signal.category))) : '') +
        evidenceLinks(account,ids) +
        (rec.questions?.length ? '<h4>Discovery questions</h4>' + list(rec.questions) : '') +
        (rec.disqualifiers?.length ? '<h4>When fit may be weak</h4>' + list(rec.disqualifiers) : '') +
        (docs ? '<p><a class="link-small" href="' + html(docs) + '" target="_blank" rel="noopener noreferrer">Product documentation ' + icon('link',13) + '</a></p>' : '') + '</article>';
    }).join('') : empty('Product fit is unknown','Collect stronger evidence before recommending a product.','layers')) + '</div>',{glyph:'layers'});
}

function personasPanel(account) {
  return panel('Target personas','<div class="panel-body card-list">' +
    (account.personas.length ? account.personas.map(persona => '<article class="record"><div class="record-head"><h3>' + text(persona.role) + '</h3>' + badge('pending','Role-based') + '</div>' +
      '<dl class="facts-grid"><dt>Responsibilities</dt><dd>' + text(formatted(persona.responsibilities)) + '</dd><dt>Priorities</dt><dd>' + text(formatted(persona.priorities)) +
      '</dd><dt>Concerns</dt><dd>' + text(formatted(persona.concerns)) + '</dd><dt>Conversation angle</dt><dd>' + text(persona.angle) + '</dd></dl>' +
      (persona.questions?.length ? '<h4>Discovery questions</h4>' + list(persona.questions) : '') + '</article>').join('') :
      empty('Persona fit is unknown','Complete product matching to identify plausible roles.','user')) + '</div>',{glyph:'user'});
}

function profilePanel(account) {
  const profileType = account.mode === 'demo' ? 'Simulated profile' : 'Account metadata';
  return panel('Company profile','<div class="panel-body stack compact">' +
    '<div>' + badge(account.mode === 'demo' ? 'demo' : 'pending',profileType) + '</div>' +
    '<dl class="facts-grid"><dt>Geography</dt><dd>' + text(account.geography) + '</dd><dt>Company size</dt><dd>' +
    text(account.size) + '</dd><dt>Origin</dt><dd>' + text(account.origin) + '</dd></dl>' +
    (account.discovery_reason ? '<p class="fine muted">' + html(account.discovery_reason) + '</p>' : '') +
    (account.research_notes?.length ? '<div class="fine"><h3>Research notes</h3>' + list(account.research_notes) + '</div>' : '') +
    '</div>',{glyph:'accounts'});
}

function outreachSummary(account) {
  return panel('Outreach drafts','<div class="panel-body card-list">' + (account.drafts.length ? account.drafts.map(draft =>
    '<article class="record"><div class="record-head"><h3>' + html(channelLabel(draft.channel)) + '</h3><div class="cluster">' +
      (draft.review ? reviewBadge(draft.review) : '') +
      badge(draft.status) + '</div></div><p class="muted break">' + html((draft.body ?? '').slice(0,180)) + ((draft.body?.length ?? 0) > 180 ? '…' : '') + '</p>' +
      '<div class="cluster">' + '<a class="link-small" href="' + path('outreach',account.id) + '?channel=' + encodeURIComponent(draft.channel) + '">Open ' + html(channelLabel(draft.channel)) + ' ' + icon('arrow',13) + '</a></div></article>').join('') :
    empty('No outreach drafts','Outreach drafts will appear once there is enough account evidence.','outreach')) + '</div>',{glyph:'outreach'});
}

function changesPanel(state, account) {
  const changes = (state.alerts ?? []).filter(alert => alert.account_id === account.id).slice(0,5);
  if (!changes.length) return '';
  // The account itself is loaded, so its evidence titles resolve without the Monitoring page's detail fetch.
  const view = { ...state, details: [account] };
  return panel('What changed','<div class="panel-body card-list">' + changes.map(alert => alertRecord(alert,view)).join('') + '</div>',
    {glyph:'bell',text:'Found by rerunning this account’s campaign',action:anchor('All changes',path('monitoring'),'arrow','ghost')});
}

export function accountPage(state, account) {
  const tab = state.accountTab;
  const actions = anchor('Edit outreach',path('outreach',account.id),'outreach','primary');
  let content;
  switch (tab) {
    case 'evidence': content = evidencePanel(account); break;
    case 'signals': content = signalPanel(account); break;
    case 'products': content = '<div class="columns">' + productsPanel(account) + personasPanel(account) + '</div>'; break;
    case 'outreach': content = outreachSummary(account); break;
    default: content = '<div class="detail-grid"><div class="stack">' + changesPanel(state,account) + signalPanel(account,3) + productsPanel(account) + '</div><div class="stack">' + scorePanel(account) + actionPanel(account) + profilePanel(account) + '</div></div>';
  }
  const hasOverview = Boolean(account.description);
  return accountHeader(account,actions) +
    (hasOverview ? '<div class="detail-summary"><p class="muted">' + html(account.description) + '</p></div>' : '') +
    tabs(accountTabs,tab,'detail') +
    '<div id="detail-tab-panel" tabindex="0" role="tabpanel" aria-labelledby="detail-tab-' + tab + '">' + content + '</div>';
}

const lineKinds = { evidence: 'Source', seller: 'Seller claim', ask: 'Question', unsupported: 'No source' };

export const unsourced = review => (review?.lines ?? []).filter(line => line.kind === 'unsupported');

/** One verdict for a review: a draft with an unsourced line never reads as simply passed. */
export function reviewBadge(review) {
  const count = unsourced(review).length;
  if (review.status !== 'pass') return badge(review.status,'Needs attention');
  return count ? badge('review',count + (count === 1 ? ' line' : ' lines') + ' without a source') : badge('pass','Checks passed');
}

/** Each line of a draft with its mark. `quotes` shows what the source says under the line, not just its topic. */
export function draftLines(account, review, { quotes = false } = {}) {
  const lines = review.lines ?? [];
  if (!lines.length) return '';
  const claims = lines.filter(line => line.kind !== 'ask');
  const traced = claims.filter(line => line.kind !== 'unsupported').length;
  return '<div class="fine"><h3>Line by line</h3><p class="muted">' + traced + ' of ' + claims.length + ' claim lines traced' +
    ((review.rounds ?? 1) > 1 ? ' · revised once after fact-check' : '') + '</p><ol class="draft-lines">' +
    lines.map(line => {
      const kind = lineKinds[line.kind] ? line.kind : 'unsupported';
      const number = account.evidence.findIndex(item => String(item.id) === String(line.evidence_id)) + 1;
      const source = kind === 'evidence' && number
        ? '<button type="button" class="evidence-link source-note" data-action="show-evidence" aria-label="Open source ' + number + '" data-value="' + html(account.id + '~' + line.evidence_id) + '"><span class="source-number">' + number + '</span>Open</button>' : '';
      const quote = quotes && kind === 'evidence' && number ? '“' + account.evidence[number - 1].excerpt + '”' : '';
      const note = quote || (kind === 'ask' ? '' : line.note);
      const name = kind === 'ask' && !line.text.trim().endsWith('?') ? 'Framing' : lineKinds[kind];
      const mark = {evidence:'mark-src',seller:'mark-sel',unsupported:'mark-no'}[kind];
      const text = mark ? '<mark class="' + mark + '">' + html(line.text) + '</mark>' : html(line.text);
      return '<li class="draft-line line-' + kind + '" data-testid="draft-line"><span class="line-kind">' + name + '</span>' +
        '<span class="line-text">' + text + (note ? '<small' + (quote ? ' class="line-quote"' : '') + '>' + html(note) + '</small>' : '') + '</span>' + source + '</li>';
    }).join('') + '</ol></div>';
}

function reviewPanel(account,draft) {
  const review = draft.review;
  if (!review) return panel('Quality verification','<div class="panel-body">' + empty('No quality review','Save the draft to run verification.','shield') + '</div>',{glyph:'shield'});
  const issues = (review.issues ?? []).map(formatText).filter(Boolean);
  const suggestions = (review.suggestions ?? []).map(formatText).filter(Boolean);
  return panel('Quality verification','<div class="panel-body stack compact"><div class="cluster">' +
    reviewBadge(review) +
    (review.score != null && !unsourced(review).length ? '<span class="strong fine">' + html(review.score) + ' / 100</span>' : '') + '</div>' +
    '<p class="fine muted">Automated checks flag common issues. Review the draft and open its evidence before approving.</p>' +
    (issues.length ? '<div class="fine"><h3>Issues</h3>' + list(issues) + '</div>' : '') +
    (suggestions.length ? '<div class="fine"><h3>Suggested corrections</h3>' + list(suggestions) + '</div>' : '') +
    draftLines(account,review) +
    evidenceLinks(account,review.evidence_ids ?? draft.evidence_ids) + '</div>',{glyph:'shield'});
}

export function studioPage(state, account) {
  const opts = state.accounts.map(item => [item.id,item.name]);
  const header = pageHead('Outreach Studio','Edit and verify evidence-backed drafts before approving them.',
    account ? anchor('Open account',path('account',account.id),'accounts') : '');
  if (!account) return header + '<div class="panel">' + empty('No accounts to review','Run a campaign to create account outreach drafts.','outreach',anchor('View campaigns',path('campaigns'),'arrow')) + '</div>';
  const channel = state.studioTab;
  const draft = account.drafts.find(item => item.channel === channel);
  const choose = '<label class="field outreach-select"><span>Account</span><select id="studio-account">' + options(opts,account.id) + '</select></label>';
  const controls = draft ? '<div class="cluster">' + badge(draft.status) + badge(account.mode,account.mode === 'demo' ? 'Simulated account' : 'Live research') + '</div>' : '';
  const running = state.runs.some(run => run.campaign_id === account.campaign_id && activeRun(run));
  const canApprove = !running && draft?.review?.status === 'pass' && draft.status !== 'approved';
  const editor = draft ? '<form id="draft-form" data-draft-id="' + html(draft.id) + '"><label class="field"><span>' + html(channelLabel(channel)) +
    ' draft</span><textarea class="draft-area" id="draft-body" name="body" required maxlength="4000" rows="10">' + html(state.edits.get(draft.id) ?? draft.body) + '</textarea></label>' +
    '<p class="fine muted" id="draft-edit-status">' + (state.edits.has(draft.id) ? 'Unsaved edits' : 'Saved draft') + '</p><p class="form-error" id="draft-error" role="alert"></p><div class="studio-actions"><div class="cluster">' +
    button('Copy',{action:'copy-draft',icon:'copy'}) + button('Regenerate',{action:'regenerate-draft',value:draft.id,icon:'refresh',disabled:running}) +
    '</div><div class="cluster">' + button('Save draft',{type:'submit',icon:'check',disabled:running}) +
    button('Approve draft',{action:'approve-draft',value:draft.id,style:'primary',icon:'shield',disabled:!canApprove || state.edits.has(draft.id)}) + '</div></div></form>' :
    empty('No ' + channelLabel(channel).toLowerCase() + ' draft','Outreach requires account evidence and a suitable conversation angle.','outreach');
  return header + '<div class="detail-grid"><section class="panel"><header class="studio-head">' + choose + controls + '</header>' + tabs(studioTabs,channel,'studio') +
    '<div class="studio-panel-body" role="tabpanel" id="studio-tab-panel" aria-labelledby="studio-tab-' + channel + '">' +
    (running ? '<div class="studio-warning">' + alert('A campaign run is updating this account. You can save and approve drafts after it finishes.') + '</div>' : '') +
    editor + '</div></section>' +
    '<div class="stack">' + (draft ? reviewPanel(account,draft) : '') +
    panel('Human review','<div class="panel-body stack compact"><p class="fine muted">Approval records your review locally. Export approved content for your workflow.</p><div class="cluster">' +
      anchor('Export approved CSV','/api/export?approved_only=true&format=csv','download') +
      anchor('Export approved JSON','/api/export?approved_only=true&format=json','download') +
      (draft?.status === 'approved' ? anchor('Export this draft','/api/export?approved_only=true&format=csv&draft_id=' + encodeURIComponent(draft.id),'download') : '') +
      '</div>' + crmLine(state,account,draft) + '</div>',{glyph:'user'}) + '</div></div>';
}

function crmLine(state, account, draft) {
  if (!state.settings.crm?.configured || !draft) return '';
  let text;
  if (account.mode !== 'live') text = 'Demo accounts are fictional and are not sent to HubSpot.';
  else if (draft.status !== 'approved') text = 'When approved, this draft is added to HubSpot as a note on the company, with its sources.';
  else if ((state.crmSyncs ?? []).some(sync => sync.draft_id === draft.id && sync.version === draft.version)) {
    return '<p class="fine" data-testid="crm-status">' + badge('ready','In HubSpot') + ' <span class="muted">Added as a note on the company.</span></p>';
  } else {
    return '<div class="cluster" data-testid="crm-status"><span class="fine muted">Not in HubSpot yet.</span>' + button('Send to HubSpot',{action:'sync-crm',value:draft.id,icon:'arrow'}) + '</div>';
  }
  return '<p class="fine muted" data-testid="crm-status">' + html(text) + '</p>';
}
