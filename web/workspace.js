import { alert, badge, button, count, duration, empty, html, icon, isCustomer, isReadOnly, label, options, pageHead, panel, safeLink, shortDay, textButton, when } from './ui.js';
import { retentionPanel } from './retention.js';
import { writingRulesPanel } from './writing.js';
import { budgetPanel, integrationsPanel, scopedUrl, workspacePanel } from './workspaces.js';
import { alertEntry, freshEvidence, watchLine } from './monitoring.js';
import { changeAsked } from './feedback.js';
import { needsSource, origin, quoted, sourceButton, tally } from './lines.js';
import { ssoPanel } from './sso.js';
import { isOwner } from './team.js';
import { agentLine, agentsField } from './agents.js';
import { doNotContactPanel } from './contacts.js';

/** The menu: [section, [page, title, icon]...]. A section opens its first page and shows that page's icon. All its pages are links at the top of each. */
export const navigation = [
  ['Overview', ['overview','Overview','overview'], ['results','Results','check']],
  ['Review', ['review','Waiting for review','shield'], ['outreach','Outreach Studio','outreach']],
  ['Campaigns', ['campaigns','Campaigns','campaigns']],
  ['Accounts', ['accounts','Accounts','accounts'], ['signals','Buying signals','signals'], ['monitoring','Monitoring','bell']],
  ['Agents', ['agents','Agents','agents'], ['activity','Activity','activity']],
  ['Settings', ['settings','Settings','settings'], ['company','Your company','company'], ['team','Team','people'], ['audit','Audit log','log']]
];
const operatorSection = ['Companies', ['companies','Companies','people']];
export const pages = [...[...navigation,operatorSection].flatMap(([, ...items]) => items), ['me','Your account']];

/** The menu for this person: a team needs accounts, and the audit log is for owners. */
export function menuFor(state) {
  const hidden = new Set();
  if (!state.session?.user) hidden.add('team');
  if (state.public?.enabled || !isOwner(state)) hidden.add('audit');
  const own = navigation.map(([section, ...items]) => [section,...items.filter(([page]) => !hidden.has(page))]);
  return state.session?.operator ? [operatorSection,...own] : own;
}

/** The section a page belongs to, also when this person's menu leaves the page out. "Your account" has none. */
export function sectionOf(page) {
  const key = page === 'account' ? 'accounts' : page;
  return [...navigation,operatorSection].find(([, ...items]) => items.some(([item]) => item === key));
}

export const activeRun = run => ['queued', 'running', 'cancelling'].includes(run?.status);
const failedRun = run => ['failed','partial','cancelled','interrupted','partial_failure'].includes(run.status);
export const path = (page, id) => '#' + page + (id ? '/' + encodeURIComponent(id) : '');

export const channelLabel = channel => ({ email: 'Email', linkedin: 'LinkedIn', cold_call: 'Cold call', follow_up: 'Follow-up', objections: 'Objection handling', handoff: 'AE handoff' })[channel] ?? label(channel);

export function anchor(text, href, glyph, style = 'secondary') {
  if (isReadOnly() && href.startsWith('#campaigns/new')) return '';
  // API links (downloads) name this tab's workspace, since a plain link cannot send the header.
  const target = href.startsWith('/api/') ? scopedUrl(href) : href;
  return '<a class="button ' + style + '" href="' + html(target) + '">' + (glyph ? icon(glyph,16) : '') + html(text) + '</a>';
}

function draftNote(state, account) {
  const queued = state.review.find(item => item.id === account.id);
  if (!queued) return account.outreach_status === 'approved' ? ['ok','All approved',''] : ['plain','No drafts',''];
  const { ready, check, held } = tally(queued.drafts,changeAsked(state));
  if (needsSource(queued)) return ['warn',held + ' held, needs a source',''];
  if (check) return ['bad',ready + check + held + ' waiting, ' + check + ' to check','review'];
  return held ? ['warn',ready + held + ' waiting, ' + held + ' held','review'] : ['strong',ready + ' ready','review'];
}

function accountTable(state, accounts) {
  if (!accounts.length) return empty('No matching accounts','Run a campaign, or change the filters.');
  return '<table class="accounts" aria-label="Accounts"><thead><tr><th scope="col">Account</th><th scope="col">Strongest signal</th><th scope="col">Fit</th><th scope="col">Drafts</th><th scope="col">Action</th></tr></thead><tbody>' +
    accounts.map(account => {
      const [tone, note, review] = draftNote(state,account);
      const name = '<span class="sr-only"> ' + html(account.name) + '</span>';
      return '<tr data-testid="account-row"><td class="cell-name"><a href="' + path('account',account.id) + '">' + html(account.name) + '</a><small>' + html(account.industry && account.industry !== 'Unknown' ? account.industry : account.domain) + '</small></td>' +
        '<td class="cell-signal">' + html(account.strongest_signal || 'None found') + '</td><td class="cell-fit"><strong>' + html(account.score) + '</strong><span> fit</span></td>' +
        '<td class="cell-drafts"><span class="status ' + tone + '">' + note + '</span></td><td class="cell-action">' +
        (review ? '<button type="button" class="button text" data-action="review-account" data-value="' + html(account.id) + '">Review' + name + '</button>' : '<a class="link" href="' + path('account',account.id) + '">Open' + name + '</a>') + '</td></tr>';
    }).join('') + '</tbody></table><p class="fine muted">Fit orders your research. It does not predict a purchase.</p>';
}

const newCampaign = (style = 'primary') => anchor('New campaign',path('campaigns','new'),'plus',style);

function hero(state) {
  const { ready, check, held } = tally(state.review.flatMap(account => account.drafts),changeAsked(state));
  const total = ready + check + held;
  const running = state.runs.some(activeRun);
  let title, text, action;
  if (total) {
    title = (total === 1 ? '1 draft is' : total + ' drafts are') + ' waiting for ' + (isReadOnly() ? 'review' : 'you');
    text = [ready && ready + ' passed ' + (ready === 1 ? 'its' : 'their') + ' checks.', check && check + (check === 1 ? ' has a line' : ' have lines') + ' with no source.',
      held && held + (held === 1 ? ' is' : ' are') + ' held until an account has better sources.'].filter(Boolean).join(' ');
    action = '<a class="button hero-button" href="' + path('review') + '">' + (isReadOnly() ? 'Read them ' : 'Start reviewing ') + icon('arrow',18) + '</a>';
  } else if (running) {
    title = 'Research is running';
    text = 'Drafts are ready to review when the run ends.';
    action = '<a class="button hero-button" href="' + path('campaigns') + '">See progress ' + icon('arrow',18) + '</a>';
  } else if (state.accounts.length) {
    title = 'Nothing is waiting for you';
    text = 'Every draft here is approved and ready to export.';
    action = button('Export',{action:'export',style:'hero-button',icon:'download'});
  } else {
    title = 'Find accounts with a reason to talk';
    text = 'Run a campaign to research companies and draft outreach. Each line comes with whatever backs it.';
    action = isReadOnly() ? '' : '<div class="cluster"><a class="button hero-button" href="' + path('campaigns','new') + '">New campaign ' + icon('arrow',18) + '</a>' + button('Try it with sample companies',{action:'try-sample',style:'hero-quiet'}) + '</div>';
  }
  return '<section class="hero"><div><h1>' + title + '</h1><p>' + text + '</p></div>' + action + '</section>';
}

function missingLiveSources(campaign, settings) {
  return campaign?.mode === 'live' && settings.search_configured === false
    && !campaign.urls?.length && !campaign.companies?.length;
}

/** Why a campaign's latest run needs a person, in a sentence, with the control that fixes it. */
function runProblem(state, campaign, run) {
  const busy = state.runs.some(activeRun);
  if (missingLiveSources(campaign,state.settings) && !run.steps?.length) {
    return { none:true, action:button('Add research sources',{action:'add-research-sources',value:campaign.id + '~' + run.id,disabled:busy}) };
  }
  const failed = (run.steps ?? []).filter(step => step.status === 'failed');
  const text = run.status === 'cancelled' ? 'The run was stopped before it finished.' : failed.at(-1)?.error || 'The run stopped before it finished.';
  return { text, action:(campaign.mode === 'live' ? button('Add research sources',{action:'add-research-sources',value:campaign.id + '~' + run.id,disabled:busy}) : '') +
    button('Retry failed stages',{action:'retry-run',value:run.id,disabled:busy}) };
}

const latestRun = (state, campaign) => state.runs.find(run => run.campaign_id === campaign.id);

export function overview(state) {
  const accounts = [...state.accounts].sort((a,b) => (b.score ?? -1) - (a.score ?? -1) || a.name.localeCompare(b.name)).slice(0,8);
  const broken = state.campaigns.map(campaign => ({ campaign, run:latestRun(state,campaign) })).filter(({run}) => run && ['failed','partial'].includes(run.status)).slice(0,3);
  const published = item => state.details.find(account => account.id === item.account_id)?.evidence.filter(record => item.evidence_ids.includes(record.id)).map(record => record.published_at ?? '').sort().at(-1) ?? '';
  const changes = (state.alerts ?? []).filter(item => !item.read).slice(0,3).sort((a,b) => published(b).localeCompare(published(a)));
  const side = (broken.length ? panel('Needs fixing',broken.map(({campaign,run}) => {
    const problem = runProblem(state,campaign,run);
    return '<div class="fix"><h3>' + icon('alert',18) + (run.status === 'partial' ? 'Research run incomplete' : 'Research run failed') + '</h3><p>' + (problem.none ? html(campaign.name) + ' stopped before its first stage because it has no sources to read.' : '<strong>' + html(campaign.name) + '.</strong> ' + html(problem.text)) +
      '</p><div class="cluster">' + problem.action + '</div></div>';
  }).join('')) : '') + (changes.length ? panel('New since the last check',changes.map(item => alertEntry(item,state)).join(''),{action:'<a class="link" href="' + path('monitoring') + '">Monitoring</a>'}) : '');
  return hero(state) + (accounts.length || side ? '<div class="split' + (side ? '' : ' single') + '"><div>' +
    panel('Accounts by fit',accountTable(state,accounts),{action:'<a class="link" href="' + path('accounts') + '">All accounts</a>'}) + '</div>' + (side ? '<div>' + side + '</div>' : '') + '</div>' : '');
}

// The stages a person cares about, and the workflow steps each one covers.
const stages = [
  ['Find accounts',['Campaign created','Account Discovery'],'Finding accounts'], ['Read pages',['Company Research'],'Reading pages'],
  ['Spot signals',['Buying Signal Detection'],'Looking for signals'], ['Match product',['Product Matching','Persona Intelligence'],'Matching a product'],
  ['Write',['Outreach Generation'],'Writing drafts'], ['Check',['Quality Verification','Strategy and Prioritization','Human Review'],'Checking drafts']
];
const stageOf = step => stages.findIndex(([, names]) => names.includes(step.name));

/** How far a run is: accounts move in parallel, so it is as far as the one furthest behind. */
export function runStage(run) {
  const reached = new Map();
  for (const step of run.steps ?? []) if (step.account_id) reached.set(step.account_id,Math.max(reached.get(step.account_id) ?? 0,stageOf(step)));
  return reached.size ? Math.min(...reached.values()) : 0;
}

function progress(state, run) {
  const current = runStage(run);
  const step = (run.steps ?? []).findLast(item => item.status === 'running' && stageOf(item) === current);
  const account = state.accounts.find(item => item.id === step?.account_id);
  return '<div class="progress" role="progressbar" aria-valuenow="' + (current + 1) + '" aria-valuemin="0" aria-valuemax="6" aria-label="Research progress">' +
    stages.map(([name],index) => '<span class="' + (index < current ? 'done' : index === current ? 'done now' : '') + '">' + name + '</span>').join('') + '</div><p>' +
    stages[current][2] + (account ? ' at ' + html(account.name) : '') + '. You can leave this page. Drafts are ready to review when the run ends.</p>';
}

function campaignSection(state, campaign) {
  const run = latestRun(state,campaign);
  const running = activeRun(run);
  const busy = state.runs.some(activeRun);
  const metrics = state.campaignMetrics?.[campaign.id];
  const seller = (state.settings.sellers ?? []).find(item => item.id === campaign.seller_profile);
  const live = campaign.mode === 'live';
  const accounts = path('accounts') + '?campaign=' + encodeURIComponent(campaign.id);
  const facts = [seller && 'For ' + seller.name,campaign.industry,campaign.geography,campaign.company_size].filter(item => item && !item.startsWith('Any ')).join(', ');
  let status = badge('pending','Not run yet'), body = '', actions = '';
  const problem = run && failedRun(run) ? runProblem(state,campaign,run) : null;
  if (running) {
    status = badge('running',run.steps?.length ? 'Running, stage ' + (runStage(run) + 1) + ' of 6' : 'Starting');
    body = progress(state,run);
    actions = button('Stop run',{action:'cancel-run',value:run.id});
  } else {
    if (run) status = '<span data-testid="run-status">' + badge(run.status,{partial:'Incomplete',cancelled:'Stopped'}[run.status]) + '</span>';
    if (problem) {
      body += '<p>' + (problem.none ? 'Stopped before the first stage: there are no pages to read. Add company domains or page links, then run it again. No drafts were made.' : html(problem.text)) + '</p>';
      actions += problem.action;
    }
    if (metrics?.accounts_discovered) {
      const { outreach_drafts_generated:drafts, drafts_awaiting_review:waiting } = metrics;
      body += '<p><a class="link" href="' + accounts + '">' + count(metrics.accounts_discovered,'account') + '</a>, ' + count(metrics.buying_signals_detected,'signal') + ', ' + count(drafts,'draft') + '. ' + (drafts - waiting) + ' approved, ' + waiting + ' waiting.</p>';
      actions += anchor('Client report','/api/campaigns/' + encodeURIComponent(campaign.id) + '/report');
    }
    if (!problem) actions += button(run ? 'Run again' : 'Run campaign',{action:'run-campaign',value:campaign.id,style:run ? 'secondary' : 'primary',disabled:busy || missingLiveSources(campaign,state.settings)});
    if (metrics?.drafts_awaiting_review) actions += button('Review drafts',{action:'review-campaign',value:campaign.id,style:'primary'});
    if (live && !problem) body += '<p>' + textButton('Add research sources','add-research-sources',campaign.id) + '</p>';
    const watch = watchLine(campaign,state);
    if (watch && !problem) body += '<p>' + watch + '</p>';
    const agents = agentLine(state,campaign,isReadOnly() || (state.public?.enabled && campaign.is_sample));
    if (agents) body += '<p>' + agents + '</p>';
  }
  return '<section class="campaign" data-testid="campaign"><div><div class="campaign-title"><h2>' + html(campaign.name) + '</h2>' + status + '</div><p class="muted">' + (campaign.objective ? html(campaign.objective.replace(/([^.!?])$/,'$1.')) + ' ' : '') +
    (live ? 'Live research, limit ' + count(campaign.account_limit,'account') : 'Sample data') + (facts ? '. ' + html(facts) : '') + '</p><div class="campaign-body">' + body + '</div></div><div class="campaign-actions">' + actions + '</div></section>';
}

/** In the public demo everyone reads the same sample, so nobody may change it. A visitor's own copy is theirs. */
export const sharedSample = (state, account) => Boolean(state.public?.enabled && state.campaigns.find(item => item.id === account.campaign_id)?.is_sample);
export const sampleNote = 'Every visitor sees this sample, so it stays as it is. Make your own copy to edit and approve its drafts. It is free and takes a few seconds.';
export const ownSample = () => button('Make my own copy',{action:'own-sample',style:'primary'});

export const limitNotice = state => state.public?.enabled && state.public.live_runs_left === 0
  ? '<div class="notice warning" role="status">' + icon('alert',18) + '<span><strong>Today’s live research limit is used up.</strong> It resets tomorrow. You can still review drafts and run sample companies.</span></div>' : '';

export function campaignsPage(state) {
  return pageHead('Campaigns','Choose who to research and what to look for.',newCampaign()) + limitNotice(state) +
    (state.campaigns.length ? '<div class="campaigns">' + state.campaigns.map(campaign => campaignSection(state,campaign)).join('') + '</div>'
      : empty('No campaigns yet',isCustomer() ? 'Create one to start research.' : 'Create one, or see how it works with sample companies.',button('Try it with sample companies',{action:'try-sample'})));
}

const input = (title, name, attributes = '') => '<label class="field"><span>' + title + '</span><input name="' + name + '" ' + attributes + '></label>';

export const productOptions = (state, sellerId) => {
  const seller = (state.settings.sellers ?? []).find(item => item.id === sellerId);
  return options([['','Any product'],...(seller?.products ?? []).map(product => [product.id ?? product.name,product.name])],'');
};

export function newCampaignPage(state, query) {
  if (isReadOnly()) return empty('Viewers cannot make campaigns','Ask an owner or member of this workspace.',anchor('All campaigns','#campaigns'));
  const sellers = state.settings.sellers ?? [];
  const wanted = query.get('seller');
  const seller = sellers.some(item => item.id === wanted) ? wanted : sellers.some(item => item.id === 'kong') ? 'kong' : sellers[0]?.id ?? '';
  const spent = state.public?.enabled && state.public.live_runs_left === 0;
  const live = !spent && query.get('mode') !== 'demo';
  const most = state.settings.limits?.max_accounts ?? 12;
  const choice = (value, title, text, checked, disabled = false) => '<label class="choice"><input type="radio" name="mode" value="' + value + '"' + (checked ? ' checked' : '') + (disabled ? ' disabled' : '') + '><span><strong>' + title + '</strong><small>' + text + '</small></span></label>';
  const chosen = sellers.find(item => item.id === seller);
  return '<div class="narrow">' + pageHead('New campaign',wanted && chosen ? 'Finding accounts for ' + chosen.name + '.' : 'Three answers are enough to start.') + limitNotice(state) +
    '<form id="campaign-form" class="stack">' + input('Campaign name','name','placeholder="AI platform teams" required minlength="2" maxlength="100" autocomplete="off"') +
    '<div class="field"><label for="campaign-companies">Companies to research</label><textarea id="campaign-companies" name="companies" rows="4" maxlength="4000" placeholder="One company domain per line" aria-describedby="companies-hint"></textarea>' +
    '<div class="field-foot"><p id="companies-hint"><span data-mode="live">Domains work best. You can also paste page links. Up to ' + most + ' accounts per run. ' + textButton('Use two example pages','suggest-public-urls') + '</span>' +
    (isCustomer() ? '' : '<span data-mode="demo">Leave empty to research all of the fictional companies.</span>') + '</p>' +
    '<label class="button secondary small file-button">Import a CSV<input type="file" id="campaign-csv" accept=".csv,text/csv,text/plain" aria-label="Import a CSV"></label></div>' +
    '<p class="fine muted" id="campaign-csv-status" role="status"></p></div>' +
    (isCustomer() ? '<input type="hidden" name="mode" value="live">' : '<fieldset class="choices"><legend>Research</legend><div>' + choice('live','Live public pages',spent ? 'Used up for today' : 'Uses search and model credits',live,spent) + choice('demo','Sample companies','Free, with fictional data',!live) + '</div></fieldset>') +
    '<details class="more"><summary><span>Narrow the search <span class="muted">· optional</span></span>' + icon('plus',20) + '</summary><div class="form-grid">' +
    input('Industry','industry','placeholder="Any industry" maxlength="80"') + input('Geography','geography','placeholder="Any geography" maxlength="80"') +
    input('Company size','company_size','placeholder="Any size" maxlength="60"') + input('Technology interests','technology_interests','placeholder="Kubernetes, API platforms" maxlength="200"') +
    '<label class="field"><span>Seller profile</span><select name="seller_profile" id="campaign-seller">' + options(sellers.map(item => [item.id,item.name]),seller) + '</select></label>' +
    '<label class="field"><span>Product focus</span><select name="product_focus" id="campaign-focus">' + productOptions(state,seller) + '</select></label>' +
    input('Account limit','account_limit','type="number" min="1" max="' + html(most) + '" value="' + Math.min(6,most) + '" required') +
    input('Objective','objective','placeholder="What the outreach is for" maxlength="500"') + '</div></details>' + agentsField(state) +
    '<p class="form-error" id="campaign-error" role="alert"></p><div class="cluster">' + button('Run campaign',{type:'submit',name:'then',value:'run',style:'primary',disabled:state.runs.some(activeRun)}) +
    button('Save for later',{type:'submit',name:'then',value:'save'}) + '</div></form></div>';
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
  return panel(count(accounts.length,'account'),accountTable(state,accounts));
}

const picker = (title, id, entries, value) => '<label class="field"><span>' + title + '</span><select id="' + id + '">' + options(entries,value) + '</select></label>';

export function accountsPage(state) {
  const { search, priority, sort, campaign } = state.filters;
  return pageHead('Accounts','Compare companies by fit, signal and draft status.',newCampaign()) +
    '<div class="filters"><label class="field search"><span>Search</span><input id="account-search" type="search" placeholder="Company, industry or product" value="' + html(search) + '"></label>' +
    picker('Priority','priority-filter',[['','All priorities'],['high','High'],['medium','Medium'],['low','Low']],priority) +
    (state.campaigns.length > 1 ? picker('Campaign','campaign-filter',[['','All campaigns'],...state.campaigns.map(item => [item.id,item.name])],campaign) : '') +
    picker('Sort by','sort-filter',[['score','Fit score'],['name','Company name']],sort) + '</div><div id="account-results" aria-live="polite">' + accountResults(state) + '</div>';
}

/** One row per source that shows a signal, so every row has a date and the words behind it. */
function signalRows(state) {
  const { account:wanted, kind, sort } = state.signalFilters;
  const rows = state.details.flatMap(account => account.signals.flatMap(signal =>
    account.evidence.filter(item => signal.evidence_ids.map(String).includes(String(item.id))).map(record => ({ account, signal, record }))));
  const direction = sort === 'oldest' ? 1 : -1;
  return rows.filter(row => (!wanted || row.account.id === wanted) && (!kind || row.signal.category === kind))
    .sort((a,b) => sort === 'account' && a.account.name.localeCompare(b.account.name) || direction * (a.record.published_at ?? '').localeCompare(b.record.published_at ?? ''));
}

export function signalResults(state) {
  const rows = signalRows(state);
  const fresh = freshEvidence(state);
  if (!rows.length) return empty('No signals match','Choose another account or kind.');
  return '<table class="signals" aria-label="Buying signals"><thead><tr><th scope="col">Published</th><th scope="col">Signal</th><th scope="col">What the source says</th><th scope="col">What it may mean</th></tr></thead><tbody>' +
    rows.map(({account,signal,record}) => '<tr data-testid="signal-row"><td><strong>' + shortDay(record.published_at) + '</strong>' + (fresh.has(String(record.id)) ? '<small class="new">New</small>' : '') + '</td>' +
      '<td><strong>' + html(signal.category) + '</strong><br><a class="link plain" href="' + path('account',account.id) + '">' + html(account.name) + '</a></td>' +
      '<td>“' + quoted(record,signal.grounds?.find(item => item.evidence_id === record.id)?.quote) + '”<div class="signal-source">' + sourceButton(account,record) + ' · ' + origin(record,account).replace(' source','') + '</div></td><td>' + html(signal.implication || signal.explanation) + '</td></tr>').join('') + '</tbody></table>';
}

export function signalsPage(state) {
  const { account, kind, sort } = state.signalFilters;
  const found = state.details.filter(item => item.signals.length);
  const kinds = [...new Set(found.flatMap(item => item.signals.map(signal => signal.category)))].sort();
  const head = pageHead('Buying signals','Dated reasons to get in touch, each with the words it came from.');
  if (!found.length) return head + empty('No buying signals yet','Run a campaign to look for them.',newCampaign());
  return head + '<div class="filters">' + picker('Account','signal-account',[['','All accounts'],...found.map(item => [item.id,item.name])],account) +
    picker('Signal','signal-kind',[['','All kinds'],...kinds.map(item => [item,item])],kind) +
    picker('Sort by','signal-sort',[['newest','Newest first'],['oldest','Oldest first'],['account','Account']],sort) + '</div><div id="signal-results" aria-live="polite">' + signalResults(state) + '</div>';
}

function shortSummary(value) {
  if (!value) return '';
  if (typeof value === 'string') return value;
  if (Array.isArray(value)) return value.map(shortSummary).filter(Boolean).join(' · ');
  return Object.entries(value).map(([key,val]) => label(key) + ' ' + (typeof val === 'object' ? shortSummary(val) : String(val))).join(' · ');
}

export function activityPage(state) {
  return pageHead('Agent activity','What each agent did, stage by stage, and where a run failed.') +
    (state.runs.length ? '<div class="sections">' + state.runs.map(run => {
      const campaign = state.campaigns.find(item => item.id === run.campaign_id);
      const results = !activeRun(run) && state.accounts.some(account => account.campaign_id === run.campaign_id)
        ? anchor('View researched accounts',path('accounts') + '?campaign=' + encodeURIComponent(run.campaign_id),'') : '';
      const canRetry = failedRun(run) && state.runs.find(item => item.campaign_id === run.campaign_id)?.id === run.id;
      const missingSources = missingLiveSources(campaign,state.settings);
      const busy = state.runs.some(activeRun);
      const controls = results + (activeRun(run) ? button('Cancel run',{action:'cancel-run',value:run.id}) : '') +
        (canRetry && campaign?.mode === 'live'
          ? button('Add research sources',{action:'add-research-sources',value:campaign.id + '~' + run.id,style:missingSources ? 'primary' : 'secondary',disabled:busy}) : '') +
        (canRetry && !missingSources
          ? button('Retry failed stages',{action:'retry-run',value:run.id,style:'primary',disabled:busy}) : '');
      const elapsed = run.finished_at ? Math.max(0,new Date(run.finished_at) - new Date(run.started_at)) : null;
      return panel(campaign?.name || 'Campaign run','<div class="panel-body"><div class="run-head"><p class="fine muted">' + when(run.started_at) +
        (elapsed !== null ? ' · ' + duration(elapsed) + ' total' : '') + '</p><div class="cluster">' + controls + '</div></div>' +
        ((run.steps ?? []).length ? '<div>' + run.steps.map((step, index) => {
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
        }).join('') + '</div>' : '<p class="fine muted">' + (activeRun(run) ? 'Waiting for the first stage.' : 'This run stopped before its first stage.') + '</p>') + '</div>', {action:'<span class="cluster">' + (campaign?.mode ? badge(campaign.mode,campaign.mode === 'demo' ? 'Sample data' : 'Live research') : '') +
          '<span data-testid="run-status">' + badge(run.status) + '</span></span>'});
    }).join('') + '</div>' : empty('No agent runs yet','Run a campaign to see each stage here.',anchor('View campaigns',path('campaigns'))));
}

export function settingsPage(state) {
  const settings = state.settings;
  const products = Array.isArray(settings.products) ? settings.products : Object.values(settings.products ?? {});
  if (isCustomer()) return pageHead('Settings','This workspace, its limits and the tools it sends to.') + '<div class="split even"><div>' + workspacePanel(state) + writingRulesPanel(state.writingRules) + retentionPanel(state) + doNotContactPanel(state.doNotContact) + '</div><div>' + budgetPanel(state) + integrationsPanel(state) + ssoPanel(state) + '</div></div>';
  const sellers = settings.sellers?.length ? settings.sellers : [{ id: 'kong', name: 'Products', description: '', products }];
  const limits = Object.entries(settings.limits ?? {});
  return pageHead('Settings','Research providers, integrations, limits and seller profiles.') +
    '<div class="split even"><div>' + workspacePanel(state) + writingRulesPanel(state.writingRules) + budgetPanel(state) + retentionPanel(state) +
    panel('Research & model','<div class="panel-body"><dl class="facts-grid"><dt>Default mode</dt><dd>' + badge(settings.mode || 'demo',settings.mode === 'live' ? 'Live research' : 'Sample data') +
      '</dd><dt>Live research</dt><dd>Choose Live research on a campaign and provide authorized public URLs or domains.</dd><dt>Search provider</dt><dd>' +
      (settings.search_configured ? badge('ready','Configured') : badge('pending','Not configured')) + '</dd><dt>Model provider</dt><dd>' +
      (settings.model_configured ? badge('ready','Configured') : badge('pending','Not configured')) + '</dd><dt>Model</dt><dd>' + html(settings.model || 'Built-in templates') +
      '</dd></dl></div>') +
    integrationsPanel(state) + doNotContactPanel(state.doNotContact) +
    panel('Research limits','<div class="panel-body">' + (limits.length ? '<dl class="facts-grid">' + limits.map(([key,value]) => '<dt>' + html(label(key)) + '</dt><dd>' + html(shortSummary(value) || String(value)) + '</dd>').join('') + '</dl>' : '<p class="muted fine">See the project README for account and provider request limits.</p>') + '</div>') +
    (state.public?.enabled
      ? panel('Demo data','<div class="panel-body"><p class="muted fine">This public demo resets itself daily. Campaigns you create are removed after 24 hours.</p></div>')
      : state.session?.user && (!isOwner(state) || state.workspace !== 'default') ? '' : panel('Demo data','<div class="panel-body stack"><p class="muted fine">Restore the fictional demo campaign and its original drafts.</p><div>' + button('Reset demo',{action:'reset-demo',style:'danger',disabled:state.runs.some(activeRun)}) + '</div></div>')) +
    '</div><div>' +
    sellers.map(seller => panel(seller.name,'<div class="panel-body stack">' +
      (seller.description ? '<p class="muted fine">' + html(seller.description) + '</p>' : '') +
      (seller.products.length ? seller.products.map(product => {
        const url = safeLink(product.url ?? product.docs_url ?? product.source_url);
        return '<article class="record"><h3>' + html(product.name ?? product.product ?? '') + '</h3><p class="muted">' + html(product.description ?? product.summary ?? '') + '</p>' +
          (url ? '<a class="link" href="' + html(url) + '" target="_blank" rel="noopener noreferrer">Product page</a>' : '') + '</article>';
      }).join('') : '<p class="muted fine">This profile has no products.</p>') + '</div>',{text:'Seller profile · add more with SIGNALOPS_SELLER_DIR.'})).join('') +
    '</div></div>';
}
