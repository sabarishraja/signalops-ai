import { alert, badge, button, empty, html, icon, label, options, pageHead, panel, safeLink, when } from './ui.js';
import { scopedUrl, workspacePanel } from './workspaces.js';
import { watchControls } from './monitoring.js';

export const pages = [
  ['overview', 'Overview', 'overview'], ['company', 'Your company', 'company'], ['campaigns', 'Campaigns', 'campaigns'],
  ['accounts', 'Accounts', 'accounts'], ['signals', 'Buying Signals', 'signals'], ['monitoring', 'Monitoring', 'bell'],
  ['outreach', 'Outreach Studio', 'outreach'], ['activity', 'Agent Activity', 'activity'],
  ['settings', 'Settings', 'settings']
];

export const activeRun = run => ['queued', 'running', 'cancelling'].includes(run?.status);
export const isSuccess = status => ['completed','succeeded','success','done','passed','pass','researched','ready'].includes(status);
const failedRun = run => ['failed','partial','cancelled','interrupted','partial_failure'].includes(run.status);
export const path = (page, id) => '#' + page + (id ? '/' + encodeURIComponent(id) : '');
const channelName = channel => ({ email: 'Email', linkedin: 'LinkedIn', cold_call: 'Cold call', follow_up: 'Follow-up', objections: 'Objection handling', handoff: 'AE handoff' })[channel] ?? label(channel);
const duration = ms => ms == null ? '—' : (ms < 1000 ? ms + ' ms' : (ms / 1000).toFixed(1) + ' s');

export function anchor(text, href, glyph, style = 'secondary') {
  // API links (downloads) name this tab's workspace, since a plain link cannot send the header.
  const target = href.startsWith('/api/') ? scopedUrl(href) : href;
  return '<a class="button ' + style + '" href="' + html(target) + '">' + (glyph ? icon(glyph,16) : '') + html(text) + '</a>';
}

function companyMark(name) {
  const initials = name.split(/\s+/).filter(Boolean).map(word => word[0]).slice(0,2).join('').toUpperCase();
  return '<span aria-hidden="true" class="company-mark" data-color="' + (name.charCodeAt(0) % 5 || 0) + '">' + html(initials) + '</span>';
}

export function scoreMark(score) {
  return score == null ? '<span class="muted">—</span>' : '<span class="score">' + html(score) + '<small>/100</small></span>';
}

function accountTable(accounts, condensed = false) {
  if (!accounts.length) return empty('No matching accounts', 'Run a campaign or adjust the account filters.', 'accounts');
  return '<div class="table-wrap"><table aria-label="' + (condensed ? 'Priority accounts' : 'Accounts') + '"><thead><tr><th scope="col">Account</th><th scope="col">Fit score</th><th scope="col">Priority</th><th scope="col">Product</th>' +
    (condensed ? '' : '<th scope="col">Strongest signal</th><th scope="col">Research</th><th scope="col">Outreach</th>') +
    '</tr></thead><tbody>' + accounts.map(account => '<tr data-testid="account-row"><td><a class="company-link" href="' + path('account',account.id) + '">' +
      companyMark(account.name) + '<span><span>' + html(account.name) + '</span><span class="company-meta">' + html(account.industry || 'Industry unknown') + '</span></span></a></td>' +
      '<td>' + scoreMark(account.score) + '</td><td>' + (account.priority ? badge(account.priority) : '—') + '</td><td>' + html(account.product || '—') + '</td>' +
      (condensed ? '' : '<td>' + html(label(account.strongest_signal || '—')) + '</td><td>' + badge(account.research_status || 'pending') + '</td><td>' + badge(account.outreach_status || 'pending') + '</td>') +
      '</tr>').join('') + '</tbody></table></div>';
}

function heroSample() {
  // A static example line set, in the same marks the drafts use: the product's idea in one glance.
  return '<div class="hero-sample" aria-hidden="true"><p><mark class="mark-src">Aster Relay opened three platform roles this month.</mark> ' +
    '<mark class="mark-sel">Kong AI Gateway governs model traffic.</mark> <mark class="mark-no">Congrats on the Series C!</mark></p>' +
    '<p class="fine muted">Yellow: from a source. Lilac: seller claim. Red: no source.</p></div>';
}

function dailyActions(state) {
  const items = state.details.filter(account => account.action?.next_step && !state.runs.some(run => run.campaign_id === account.campaign_id && activeRun(run)))
    .sort((a,b) => (b.score ?? -1) - (a.score ?? -1)).slice(0,3);
  if (!items.length) return '';
  return panel('Daily ADR actions','<div class="panel-body quick-list">' + items.map(account =>
    '<div class="quick-entry"><div><h3>' + html(account.action.next_step) + '</h3><p class="fine muted">' + html(account.name) +
    (account.action.persona ? ' · ' + html(account.action.persona) : '') + '</p></div>' +
    '<a class="link-small" href="' + path('account',account.id) + '">Open<span class="sr-only"> ' + html(account.name) + '</span> ' +
    icon('arrow',15) + '</a></div>').join('') + '</div>', {glyph:'arrow'});
}

const stepQuickShape = [
  ['Account discovery', /discover|import/i], ['Company research', /research/i],
  ['Buying signals', /signal/i], ['Product matching', /product|match/i],
  ['Persona recommendations', /persona/i], ['Outreach generation', /outreach|generation/i],
  ['Quality verification', /quality|verif/i], ['Account prioritization', /priorit|strategy/i],
  ['Human review', /human/i]
];

function workflow(run) {
  const steps = run?.steps ?? [];
  return '<ol class="timeline">' + stepQuickShape.map(([name, matcher]) => {
    const matching = steps.filter(step => matcher.test(step.name));
    const status = matching.some(step => step.status === 'running') ? 'running'
      : matching.some(step => step.status === 'failed') ? 'failed'
      : matching.length && matching.every(step => isSuccess(step.status)) ? 'completed' : 'pending';
    const human = /human/i.test(name);
    const readyForReview = human && matching.some(step => step.status === 'awaiting_review');
    const statusText = readyForReview ? 'Ready for review' : label(status);
    return '<li class="timeline-step"><span class="step-icon ' + status + '">' + icon(status === 'completed' ? 'check' : status === 'failed' ? 'alert' : status === 'running' ? 'play' : 'clock',13) + '</span>' +
      '<div><h3>' + html(name) + '</h3></div>' + badge(readyForReview ? 'awaiting_review' : status, statusText) + '</li>';
  }).join('') + '</ol>';
}

export function overview(state) {
  const { accounts, campaigns, runs, metrics } = state;
  const demo = campaigns.find(campaign => campaign.is_sample) ?? campaigns.find(campaign => campaign.mode === 'demo');
  const run = runs[0];
  const active = runs.some(activeRun);
  const totals = [
    ['Accounts discovered',metrics?.accounts_discovered ?? accounts.length,'accounts'],
    ['Accounts researched',metrics?.accounts_researched ?? accounts.filter(account => isSuccess(account.research_status)).length,'source'],
    ['High-priority accounts',metrics?.high_priority_accounts ?? accounts.filter(account => account.priority === 'high').length,'campaigns'],
    ['Buying signals',metrics?.buying_signals ?? metrics?.signals_detected ?? metrics?.buying_signals_detected ?? state.details.reduce((n,account) => n + account.signals.length,0),'signals'],
    ['Drafts generated',metrics?.drafts_generated ?? metrics?.outreach_drafts_generated ?? state.details.reduce((n,account) => n + account.drafts.length,0),'outreach'],
    ['Awaiting review',metrics?.drafts_awaiting_review ?? metrics?.awaiting_review ?? state.details.flatMap(account => account.drafts).filter(draft => draft.status !== 'approved').length,'shield']
  ];
  return pageHead('Overview', 'Your account development workspace', button('New campaign',{action:'new-campaign',icon:'plus'})) +
    '<section class="hero"><div class="hero-copy"><h2>Find accounts with a reason to talk, and drafts you can defend line by line.</h2><p>Run a campaign to research accounts and draft outreach. Every line is checked against its sources before you approve it.</p>' +
    '<div class="cluster">' +
    button(active ? 'Campaign running' : 'Run live research',{action:'live-research',style:'primary',icon:'play',disabled:active}) +
    (demo ? button('Run offline demo',{action:'run-campaign',value:demo.id,icon:'play',disabled:active}) : '') +
    anchor('Start from your website',path('company'),'company','ghost') + '</div>' +
    '</div><div class="hero-side">' + heroSample() + '</div></section>' +
    '<section aria-label="Workspace metrics" class="metric-grid">' + totals.map(([title, count, glyph]) => '<div class="metric"><span class="metric-icon">' + icon(glyph,15) + '</span><strong>' + html(count) + '</strong><span class="metric-label">' + html(title) + '</span></div>').join('') + '</section>' +
    '<div class="columns">' +
    '<div class="stack">' + panel('Priority accounts', accountTable([...accounts].sort((a,b) => (b.score ?? -1) - (a.score ?? -1)).slice(0,6),true), {text:'Ranked by evidence and product fit', action:anchor('View accounts',path('accounts'),'arrow','ghost')}) +
    dailyActions(state) + '</div>' +
    panel('Latest agent run', '<div class="panel-body">' + (run ? workflow(run) : empty('No runs yet','Campaign activity appears here when you start a run.','activity')) + '</div>', {action: run ? badge(run.status) : '', text:campaigns.find(campaign => campaign.id === run?.campaign_id)?.name || 'Workflow timeline'}) +
    '</div>';
}

function missingLiveSources(campaign, settings) {
  return campaign?.mode === 'live' && settings.search_configured === false
    && !campaign.urls?.length && !campaign.companies?.length;
}

export function campaignsPage(state) {
  const active = state.runs.some(activeRun);
  return pageHead('Campaigns','Define who to research and what signals to look for.',button('New campaign',{action:'new-campaign',icon:'plus',style:'primary'})) +
    '<div class="stack">' + (state.campaigns.length ? state.campaigns.map(campaign => {
      const run = state.runs.find(item => item.campaign_id === campaign.id);
      const accountCount = state.accounts.filter(account => account.campaign_id === campaign.id).length;
      const focus = typeof campaign.product_focus === 'string' ? campaign.product_focus : (campaign.product_focus ?? []).join(', ');
      const seller = (state.settings.sellers ?? []).find(item => item.id === (campaign.seller_profile ?? 'kong'));
      const watching = watchControls(campaign,state);
      return '<article class="panel campaign-card"><div class="campaign-card-head"><h2>' + html(campaign.name) + '</h2><div class="cluster">' + badge(campaign.mode,campaign.mode === 'demo' ? 'Offline demo' : 'Live research') + watching.badge + (run ? badge(run.status) : '') + '</div></div>' +
        (campaign.objective ? '<p>' + html(campaign.objective) + '</p>' : '') + '<div class="cluster muted fine">' +
        [seller?.name,campaign.industry,campaign.geography,campaign.company_size,focus].filter(Boolean).map(item => '<span>' + html(item) + '</span>').join('<span aria-hidden="true">·</span>') +
        '</div><div class="campaign-card-footer"><span class="fine muted">' + accountCount + ' accounts · Limit ' + html(campaign.account_limit) + '</span><div class="row-actions">' +
        anchor('View accounts',path('accounts') + '?campaign=' + encodeURIComponent(campaign.id),'accounts') + watching.button +
        (campaign.mode === 'live' ? button('Add research sources',{action:'add-research-sources',value:campaign.id,icon:'source',disabled:activeRun(run)}) : '') +
        button(run && activeRun(run) ? 'Campaign running' : 'Run campaign',{action:'run-campaign',value:campaign.id,icon:'play',style:'primary',disabled:active || missingLiveSources(campaign,state.settings)}) +
        '</div></div></article>';
    }).join('') : '<div class="panel">' + empty('No campaigns yet','Create a campaign to import accounts or run the offline demo.','campaigns',button('New campaign',{action:'new-campaign',style:'primary',icon:'plus'})) + '</div>') + '</div>';
}

export function filteredAccounts(state) {
  const { search = '', priority = '', sort = 'score', campaign = '' } = state.filters;
  const needle = search.trim().toLowerCase();
  return state.accounts.filter(account => (!priority || account.priority === priority) &&
    (!campaign || account.campaign_id === campaign) &&
    (!needle || [account.name,account.domain,account.industry,account.product,account.strongest_signal].some(item => String(item || '').toLowerCase().includes(needle))))
    .sort((a,b) => sort === 'name' ? a.name.localeCompare(b.name) : (b.score ?? -1) - (a.score ?? -1) || a.name.localeCompare(b.name));
}

export function accountResults(state) {
  const accounts = filteredAccounts(state);
  return '<div class="panel-body compact fine muted">' + accounts.length + ' ' + (accounts.length === 1 ? 'account' : 'accounts') + '</div>' + accountTable(accounts);
}

export function accountsPage(state) {
  const { search, priority, sort, campaign } = state.filters;
  return pageHead('Accounts','Compare researched accounts by fit, signal and outreach status.',anchor('View campaigns',path('campaigns'),'campaigns')) +
    panel('Account list','<div class="toolbar"><label class="field search-field"><span>Search accounts</span><div class="search-wrap">' + icon('search',16) +
      '<input id="account-search" type="search" placeholder="Company, industry, product…" value="' + html(search) + '"></div></label>' +
      '<label class="field"><span>Priority</span><select id="priority-filter">' + options([['','All priorities'],['high','High'],['medium','Medium'],['low','Low']],priority) + '</select></label>' +
      '<label class="field"><span>Campaign</span><select id="campaign-filter">' + options([['','All campaigns'],...state.campaigns.map(c => [c.id,c.name])],campaign) + '</select></label>' +
      '<label class="field"><span>Sort by</span><select id="sort-filter">' + options([['score','Fit score'],['name','Company name']],sort) + '</select></label></div>' +
      '<div id="account-results" aria-live="polite">' + accountResults(state) + '</div>');
}

function shortSummary(value) {
  if (!value) return '';
  if (typeof value === 'string') return value;
  if (Array.isArray(value)) return value.map(shortSummary).filter(Boolean).join(' · ');
  return Object.entries(value).map(([key,val]) => label(key) + ' ' + (typeof val === 'object' ? shortSummary(val) : String(val))).join(' · ');
}

export function signalsPage(state) {
  const rows = state.details.flatMap(account => account.signals.map(signal => ({account, signal})));
  return pageHead('Buying Signals','Review observable changes and the hypotheses they raise.') +
    (rows.length ? '<div class="stack">' + rows.map(({account,signal}) =>
      panel(label(signal.category),'<div class="panel-body"><p>' + html(signal.explanation) + '</p>' +
        (signal.implication ? '<p class="muted fine section-space"><strong>Potential implication</strong> ' + html(signal.implication) + '</p>' : '') +
        '<div class="evidence-links">' + (signal.evidence_ids ?? []).map(id => '<button type="button" class="evidence-link" data-action="show-evidence" data-value="' + html(account.id + '~' + id) + '">' + icon('source',13) +
          html(account.evidence.find(item => String(item.id) === String(id))?.title || 'View evidence') + '</button>').join('') + '</div></div>',
        {text:account.name,action:'<div class="cluster">' + (signal.relevance === 'Timing trigger' ? badge('review','Timing') : '') + (account.mode === 'demo' ? badge('demo','Simulated') : badge('live','Live research')) + anchor('Open account',path('account',account.id),'arrow','ghost') + '</div>',glyph:'signals'})).join('') + '</div>'
      : '<div class="panel">' + empty('No buying signals yet','Run account research to identify evidence-backed signals.','signals') + '</div>');
}

export function activityPage(state) {
  return pageHead('Agent Activity','Inspect execution status, output summaries and failures for each campaign run.') +
    (state.runs.length ? '<div class="stack">' + state.runs.map(run => {
      const campaign = state.campaigns.find(item => item.id === run.campaign_id);
      const results = !activeRun(run) && state.accounts.some(account => account.campaign_id === run.campaign_id)
        ? anchor('View researched accounts',path('accounts') + '?campaign=' + encodeURIComponent(run.campaign_id),'arrow') : '';
      const canRetry = failedRun(run) && state.runs.find(item => item.campaign_id === run.campaign_id)?.id === run.id;
      const missingSources = missingLiveSources(campaign,state.settings);
      const busy = state.runs.some(activeRun);
      const controls = results + (activeRun(run) ? button('Cancel run',{action:'cancel-run',value:run.id,icon:'stop'}) : '') +
        (canRetry && campaign?.mode === 'live'
          ? button('Add research sources',{action:'add-research-sources',value:campaign.id + '~' + run.id,icon:'source',style:missingSources ? 'primary' : 'secondary',disabled:busy}) : '') +
        (canRetry && !missingSources
          ? button('Retry failed stages',{action:'retry-run',value:run.id,icon:'refresh',style:'primary',disabled:busy}) : '');
      const elapsed = run.finished_at ? Math.max(0,new Date(run.finished_at) - new Date(run.started_at)) : null;
      return panel(campaign?.name || 'Campaign run','<div class="panel-body"><div class="run-head"><p class="fine muted">' + when(run.started_at) +
        (elapsed !== null ? ' · ' + duration(elapsed) + ' total' : '') + '</p><div class="cluster">' + controls + '</div></div>' +
        ((run.steps ?? []).length ? '<div class="section-space">' + run.steps.map((step, index) => {
          const account = state.accounts.find(account => account.id === step.account_id);
          return '<details class="run-row" data-testid="agent-step" data-run-step="' + html(run.id + '-' + (step.id ?? index)) + '"><summary><span class="run-marker">' + icon('expand',14) +
            '</span><span class="run-label"><span>' + html(label(step.name)) +
            (account ? ' <span class="muted">· ' + html(account.name) + '</span>' : '') + '</span>' +
            (step.summary ? '<small>' + html(shortSummary(step.summary)) + '</small>' : '') + '</span>' +
            '<span class="run-duration" aria-label="Duration">' + duration(step.duration_ms) + '</span>' + badge(step.status) + '</summary>' +
            '<dl><dt>Started</dt><dd>' + when(step.started_at) + '</dd><dt>Finished</dt><dd>' + when(step.finished_at) + '</dd><dt>Duration</dt><dd>' + duration(step.duration_ms) + '</dd><dt>Attempts</dt><dd>' + html(step.attempts ?? 0) + '</dd>' +
            (step.summary ? '<dt>Summary</dt><dd>' + html(shortSummary(step.summary)) + '</dd>' : '') +
            (Object.keys(step.inputs ?? {}).length ? '<dt>Inputs</dt><dd>' + html(shortSummary(step.inputs)) + '</dd>' : '') +
            (Object.keys(step.outputs ?? {}).length ? '<dt>Outputs</dt><dd>' + html(shortSummary(step.outputs)) + '</dd>' : '') +
            (step.error ? '<dt>Error</dt><dd>' + html(shortSummary(step.error)) + '</dd>' : '') +
            ((step.trace ?? []).length ? '<dt>Agents</dt><dd><ol class="agent-trace" data-testid="agent-trace">' +
              step.trace.map(message => '<li><strong>' + html(message.agent) + '</strong> ' + html(message.detail) + '</li>').join('') + '</ol></dd>' : '') +
            '</dl></details>';
        }).join('') + '</div>' : '<p class="fine muted section-space">Waiting for workflow steps.</p>') + '</div>', {action:'<span class="cluster">' + (campaign?.mode ? badge(campaign.mode,campaign.mode === 'demo' ? 'Offline demo' : 'Live research') : '') +
          '<span data-testid="run-status">' + badge(run.status) + '</span></span>',glyph:'activity'});
    }).join('') + '</div>' : '<div class="panel">' + empty('No agent runs yet','Run a campaign to see coordinated execution.','activity',anchor('View campaigns',path('campaigns'),'arrow')) + '</div>');
}

export function settingsPage(state) {
  const settings = state.settings;
  const products = Array.isArray(settings.products) ? settings.products : Object.values(settings.products ?? {});
  const sellers = settings.sellers?.length ? settings.sellers : [{ id: 'kong', name: 'Products', description: '', products }];
  const limits = Object.entries(settings.limits ?? {});
  return pageHead('Settings','Review research configuration, limits and product knowledge.') +
    '<div class="columns"><div class="stack">' + workspacePanel(state) +
    panel('Research & model','<div class="panel-body"><dl class="facts-grid"><dt>Default mode</dt><dd>' + badge(settings.mode || 'demo',settings.mode === 'live' ? 'Live research' : 'Offline demo') +
      '</dd><dt>Live research</dt><dd>Choose Live research on a campaign and provide authorized public URLs or domains.</dd><dt>Search provider</dt><dd>' +
      (settings.search_configured ? badge('ready','Configured') : badge('pending','Optional · not configured')) + '</dd><dt>Model provider</dt><dd>' +
      (settings.model_configured ? badge('ready','Configured') : badge('pending','Deterministic templates')) + '</dd><dt>Model</dt><dd>' + html(settings.model || 'Demo templates') +
      '</dd></dl></div>',{glyph:'cloud'}) +
    panel('Integrations','<div class="panel-body"><dl class="facts-grid"><dt>Webhook</dt><dd>' +
      (settings.webhook?.configured
        ? badge('ready','Configured') + (settings.webhook.last_status ? ' <span class="fine muted">Last delivery ' + html(settings.webhook.last_status) + '</span>' : '')
        : badge('pending','Not configured')) +
      '</dd></dl><p class="muted fine">Approved drafts are posted with their sources and line coverage to Slack, n8n, Zapier, Clay or any HTTPS endpoint. Set SIGNALOPS_WEBHOOK_URL (and optionally SIGNALOPS_WEBHOOK_SECRET to sign payloads), then restart.</p>' +
      (settings.webhook?.configured ? '<div>' + button('Send test',{action:'test-webhook',icon:'refresh'}) + '</div>' : '') +
      '<dl class="facts-grid section-space"><dt>HubSpot</dt><dd>' +
      (settings.crm?.configured
        ? badge('ready','Connected') + (settings.crm.last_status ? ' <span class="fine muted">Last sync ' + html(settings.crm.last_status) + (settings.crm.last_error ? ': ' + html(settings.crm.last_error) : '') + '</span>' : '')
        : badge('pending','Not connected')) +
      '</dd></dl><p class="muted fine">Approved drafts from live research become notes on the matching HubSpot company, found by domain or created. Set HUBSPOT_TOKEN to a private-app token with company read and write access, then restart.</p></div>',{glyph:'link'}) +
    panel('Research limits','<div class="panel-body">' + (limits.length ? '<dl class="facts-grid">' + limits.map(([key,value]) => '<dt>' + html(label(key)) + '</dt><dd>' + html(shortSummary(value) || String(value)) + '</dd>').join('') + '</dl>' : '<p class="muted fine">See the project README for account and provider request limits.</p>') + '</div>',{glyph:'shield'}) +
    (state.public?.enabled
      ? panel('Demo data','<div class="panel-body"><p class="muted fine">This public demo resets itself daily. Campaigns you create are removed after 24 hours.</p></div>',{glyph:'refresh'})
      : panel('Demo data','<div class="panel-body stack compact"><p class="muted fine">Restore the fictional demo campaign and its original drafts.</p><div>' + button('Reset demo',{action:'reset-demo',icon:'refresh',style:'danger',disabled:state.runs.some(activeRun)}) + '</div></div>',{glyph:'refresh'})) +
    '</div><div class="stack">' +
    sellers.map(seller => panel(seller.name,'<div class="panel-body card-list">' +
      (seller.description ? '<p class="muted fine">' + html(seller.description) + '</p>' : '') +
      (seller.products.length ? seller.products.map(product => {
        const url = safeLink(product.url ?? product.docs_url ?? product.source_url);
        return '<article class="record"><h3>' + html(product.name ?? product.product ?? '') + '</h3><p class="muted">' + html(product.description ?? product.summary ?? '') + '</p>' +
          (url ? '<a class="link-small" href="' + html(url) + '" target="_blank" rel="noopener noreferrer">Product page ' + icon('link',13) + '</a>' : '') + '</article>';
      }).join('') : '<p class="muted fine">This profile has no products.</p>') + '</div>',{text:'Seller profile · add more with SIGNALOPS_SELLER_DIR.',glyph:'layers'})).join('') +
    '</div></div>';
}

export function accountHeader(account, actions) {
  const domain = account.domain ? '<span>' + html(account.domain) + '</span>' : '';
  return '<div class="detail-top"><a class="link-small" href="' + path('accounts') + '">' + icon('back',15) + ' All accounts</a></div>' +
    '<div class="page-head"><div class="detail-title">' + companyMark(account.name) + '<div><h1>' + html(account.name) + '</h1><div class="detail-meta">' +
    html(account.industry || 'Industry unknown') + domain + badge(account.mode, account.mode === 'demo' ? 'Simulated account' : 'Live research') + '</div></div></div>' +
    '<div class="page-actions">' + actions + '</div></div>';
}

export function channelLabel(channel) {
  return channelName(channel);
}
