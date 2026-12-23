import { alert, badge, button, empty, html, icon, label, options, panel } from './ui.js';
import { accountPage, evidenceRecord, studioPage, unsourced } from './account.js';
import { companyPage, profileEditForm, readProfileEdit, setSignalTypes } from './company.js';
import { monitoringPage, unreadCount } from './monitoring.js';
import { companiesFromCsv } from './csv.js';
import { currentReview, reviewPage } from './review.js';
import { activeWorkspace, currentWorkspace, setActiveWorkspace, storeWorkspace, storedWorkspace, workspaceSwitch, workspacesDialog } from './workspaces.js';
import { accountResults, accountsPage, activeRun, activityPage, anchor, campaignsPage, overview, pages, path, settingsPage, signalsPage } from './workspace.js';

const main = document.querySelector('#main');
const sidebar = document.querySelector('#sidebar');
const header = document.querySelector('#header');
const dialog = document.querySelector('#dialog');
const notifyRegion = document.querySelector('#toast');
const announce = document.querySelector('#announce');
const defaultFilters = () => ({ search: '', priority: '', sort: 'score', campaign: '' });
// Only the source URLs are prefilled. Every run fetches the current pages.
const liveStarterUrls = [
  'https://www.zendesk.com/newsroom/press-releases/zendesk-introduces-specialized-ai-agents-purpose-built-for-your-business/',
  'https://www.atlassian.com/blog/company-news/team26-europe-ai-platform'
];
const state = {
  accounts: [], campaigns: [], details: [], runs: [], settings: {}, metrics: null, account: null, public: { enabled: false },
  watches: [], alerts: [], workspaces: [], workspace: storedWorkspace(),
  review: [], reviewFilters: { checks: '', channel: '' }, reviewId: '', reviewIndex: 0,
  filters: defaultFilters(), accountTab: 'summary', studioTab: 'email', edits: new Map(), busy: false
};

function route() {
  const value = (location.hash.slice(1) || 'overview').split('?');
  const [page, id] = value[0].split('/');
  return {
    page: page === 'account' || pages.some(([key]) => key === page) ? page : 'overview',
    id: id ? decodeSafe(id) : '',
    query: new URLSearchParams(value[1])
  };
}

function decodeSafe(value) {
  try {
    return decodeURIComponent(value);
  } catch {
    return '';
  }
}

function navigate(page, id) {
  const next = path(page,id);
  if (next !== location.hash) location.hash = next;
  else void refreshPage();
}

async function api(url, { method = 'GET', body } = {}) {
  let response;
  try {
    response = await fetch(url,{
      method,
      headers: { 'X-SignalOps-Workspace': activeWorkspace(), ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
      body: body === undefined ? undefined : JSON.stringify(body)
    });
  } catch {
    throw new Error('SignalOps AI is unavailable. Check that the local server is running and try again.');
  }
  const isJson = response.headers.get('content-type')?.includes('json');
  const data = isJson ? await response.json() : null;
  if (!response.ok) {
    const detail = data?.detail ?? data?.message;
    let message = response.status === 404 ? 'This record could not be found.' : 'The server could not complete this action.';
    if (typeof detail === 'string') message = detail;
    if (response.status === 404 && typeof detail === 'string' && detail.startsWith('Workspace was not found')) {
      // Deleted in another tab: fall back to the default workspace, and let the person retry there.
      selectWorkspace('default');
      message = 'That workspace no longer exists. Select Try again to open My workspace.';
    }
    else if (Array.isArray(detail)) message = detail.map(issue => label(issue.loc?.at(-1) ?? 'input') + ' ' + issue.msg).join('. ');
    else if (detail?.message) message = detail.message;
    throw new Error(message);
  }
  return data;
}

function navLink(page, title, glyph, current) {
  const count = page === 'monitoring' ? unreadCount(state) : page === 'review' ? state.metrics?.drafts_awaiting_review ?? 0 : 0;
  const meaning = page === 'monitoring' ? ' unread changes' : ' drafts waiting';
  return '<a class="nav-link" href="' + path(page) + '"' + (page === current ? ' aria-current="page"' : '') + '>' + icon(glyph) + html(title) +
    (count ? '<span class="nav-count" aria-label="' + count + meaning + '">' + count + '</span>' : '') + '</a>';
}

function renderShell(current, account) {
  const active = current === 'account' ? 'accounts' : current;
  const [,,settingsPageLink] = pages.find(([page]) => page === 'settings');
  sidebar.innerHTML = '<a class="brand" href="#overview"><span class="brand-mark">' + icon('logo',22) + '</span><span><strong>SignalOps AI</strong><small>Account development</small></span></a>' +
    workspaceSwitch(state) + '<nav aria-label="Main navigation"><p class="nav-label">Research</p><div class="nav-list">' +
    pages.slice(0,-1).map(([page,title,glyph]) => navLink(page,title,glyph,active)).join('') + '</div></nav>' +
    '<div class="sidebar-bottom"><nav aria-label="Workspace settings">' + navLink('settings','Settings',settingsPageLink,active) + '</nav>' +
    '<p class="sidebar-footnote">Independent portfolio project</p></div>';
  const name = pages.find(([page]) => page === active)?.[1] || 'Overview';
  const scopedAccount = current === 'account' || current === 'outreach' ? account : null;
  const knownModes = new Set(state.campaigns.map(campaign => campaign.mode));
  const workspaceMode = current === 'settings' ? state.settings.mode
    : knownModes.size > 1 ? 'mixed' : knownModes.values().next().value ?? state.settings.mode;
  const activityMode = current === 'activity'
    ? state.campaigns.find(campaign => campaign.id === state.runs[0]?.campaign_id)?.mode
    : null;
  const mode = scopedAccount?.mode ?? activityMode ?? workspaceMode;
  const modeText = { live:'Live research', mixed:'Mixed research modes' }[mode] ?? 'Offline demo';
  header.innerHTML = '<div class="breadcrumb"><button type="button" class="button secondary icon-only mobile-menu" data-action="toggle-menu" aria-expanded="' + sidebar.classList.contains('open') +
    '" aria-controls="sidebar" aria-label="Toggle navigation">' + icon('menu',18) + '</button><span class="workspace-label">' + html(currentWorkspace(state).name) + '</span><span class="workspace-chevron">' +
    icon('expand',13) + '</span><strong>' + html(name) + '</strong>' + (current === 'account' && account ? icon('expand',13) + '<strong>' + html(account.name) + '</strong>' : '') +
    '</div><div class="topbar-actions"><span class="mode-mark">' + modeText + '</span><span class="top-export">' +
    button('Export',{action:'export',icon:'download'}) + '</span></div>';
}

function notify(message, type = 'success') {
  const item = document.createElement('div');
  item.className = 'toast ' + (type === 'error' ? 'error' : '');
  item.innerHTML = icon(type === 'error' ? 'alert' : 'check',17) + '<span>' + html(message) + '</span>';
  notifyRegion.append(item);
  setTimeout(() => item.remove(),5600);
}

function showDialog(title, text, body, formId = '') {
  if (dialog.open) dialog.close();
  dialog.innerHTML = '<header class="dialog-head"><div><h2 id="dialog-title">' + html(title) + '</h2>' +
    (text ? '<p>' + html(text) + '</p>' : '') + '</div><button type="button" class="button icon-only secondary" data-action="close-dialog" aria-label="Close dialog">' +
    icon('close',17) + '</button></header><div class="dialog-body">' + (formId ? '<form id="' + formId + '">' + body + '</form>' : body) + '</div>';
  dialog.showModal();
}

function field(title, input, { full = false, hint = '' } = {}) {
  return '<label class="field' + (full ? ' full' : '') + '"><span>' + html(title) + '</span>' + input +
    (hint ? '<small>' + html(hint) + '</small>' : '') + '</label>';
}

function publicSourceFields() {
  return field('Public research URLs','<textarea name="urls" rows="3" maxlength="4000" placeholder="https://example.com/engineering"></textarea>',
    {full:true,hint:'Enter one public URL per line. Use pages you are authorized to access.'}) +
    button('Use suggested public URLs',{action:'suggest-public-urls',icon:'source'});
}

function sellerProducts(sellerId) {
  const seller = (state.settings.sellers ?? []).find(item => item.id === sellerId);
  return seller ? seller.products : (Array.isArray(state.settings.products) ? state.settings.products : Object.values(state.settings.products ?? {}));
}

function productFocusOptions(sellerId) {
  return options([['','Any product'],...sellerProducts(sellerId).map(product => [product.id ?? product.name, product.name])],'');
}

function campaignForm(preset = {}) {
  const sellers = state.settings.sellers ?? [];
  const defaultSeller = sellers.some(item => item.id === preset.seller) ? preset.seller
    : sellers.some(item => item.id === 'kong') ? 'kong' : sellers[0]?.id ?? '';
  const mode = preset.mode ?? 'demo';
  showDialog('New campaign','Choose a target audience and the research sources to use.', '<div class="form-grid">' +
    field('Campaign name','<input name="name" placeholder="AI platform teams" required minlength="2" maxlength="100" autofocus>',{full:true}) +
    field('Industry','<input name="industry" placeholder="Any industry" maxlength="80">') +
    field('Geography','<input name="geography" placeholder="Any geography" maxlength="80">') +
    field('Company size','<input name="company_size" placeholder="Any company size" maxlength="60">') +
    (sellers.length ? field('Seller profile','<select name="seller_profile" id="campaign-seller">' + options(sellers.map(item => [item.id, item.name]),defaultSeller) + '</select>',{hint:'Whose products the research should look for reasons to discuss.'}) : '') +
    field('Product focus','<select name="product_focus" id="campaign-focus">' + productFocusOptions(defaultSeller) + '</select>') +
    field('Account limit','<input name="account_limit" type="number" min="1" max="' + html(state.settings.limits?.max_accounts ?? state.settings.limits?.accounts_per_campaign ?? 20) + '" value="6" required>') +
    field('Research mode','<select name="mode" id="campaign-mode">' + options([['demo','Offline demo'],['live','Live research']],mode) + '</select>') +
    field('Companies or domains','<textarea name="companies" id="campaign-companies" rows="2" maxlength="4000" placeholder="Optional · one per line or comma separated"></textarea>',{full:true,hint:'Demo mode matches fictional fixture names or domains. Live research works best with domains.'}) +
    field('Import companies from a CSV','<input type="file" id="campaign-csv" accept=".csv,text/csv,text/plain">',{full:true,hint:'A CRM or spreadsheet export. The domain or website column is used, or the company name. The file stays in your browser.'}) +
    '<p class="fine muted full" id="campaign-csv-status" role="status"></p>' +
    '<div class="full" id="live-sources"' + (mode === 'live' ? '' : ' hidden') + '><p class="fine muted">' +
    (state.settings.search_configured ? 'Search is configured. Leave both fields empty to discover companies from the filters above, or type company names (for example Zendesk) and their official sites are resolved automatically.'
      : 'Add a company domain or public research URL to run live research without a search provider.') +
    '</p>' + publicSourceFields() + '</div>' +
    field('Technology interests','<input name="technology_interests" maxlength="200" placeholder="AI agents, Kubernetes, API platforms">',{full:true}) +
    field('Campaign objective','<textarea name="objective" rows="2" maxlength="500" placeholder="Prepare discovery conversations for API platform teams"></textarea>',{full:true}) +
    '</div><p class="form-error" id="campaign-error" role="alert"></p><div class="dialog-actions">' +
    button('Cancel',{action:'close-dialog'}) + button('Create campaign',{style:'primary',type:'submit',icon:'plus'}) + '</div>', 'campaign-form');
}

function addResearchSourcesForm(campaignId, runId) {
  const campaign = state.campaigns.find(item => item.id === campaignId);
  if (!campaign) return;
  showDialog('Add research sources',campaign.name,
    field('Company domains','<textarea name="companies" rows="2" maxlength="4000" placeholder="company.com"></textarea>',
      {full:true,hint:'Enter a domain or paste an official company page below.'}) +
    publicSourceFields() +
    '<p class="form-error" id="source-error" role="alert"></p><div class="dialog-actions">' +
    button('Cancel',{action:'close-dialog'}) + button(runId ? 'Save sources and retry' : 'Save sources',
      {type:'submit',style:'primary',icon:'check'}) + '</div>','research-sources-form');
  dialog.querySelector('form').dataset.campaignId = campaignId;
  if (runId) dialog.querySelector('form').dataset.runId = runId;
}

function liveResearchForm() {
  showDialog('Run live research', 'The agents fetch these public pages when you start the run.',
    field('Campaign name','<input name="name" value="Public AI launch research" required maxlength="100">',{full:true}) +
    field('Public research URLs','<textarea name="urls" rows="4" maxlength="4000" required>' + html(liveStarterUrls.join('\n')) + '</textarea>',
      {full:true,hint:'Enter one authorized public URL per line. Direct URL research works without provider keys.'}) +
    '<p class="form-error" id="live-research-error" role="alert"></p><div class="dialog-actions">' +
    button('Cancel',{action:'close-dialog'}) + button('Start live run',{type:'submit',style:'primary',icon:'play'}) +
    '</div>','live-research-form');
}

function exportDialog() {
  showDialog('Export ' + currentWorkspace(state).name,'Download this workspace\'s drafts for review or handoff.', '<div class="cluster">' +
    anchor('Export approved CSV','/api/export?approved_only=true&format=csv','download','primary') +
    anchor('Export for a sequencer','/api/export?format=sequencer','download') +
    anchor('Export approved JSON','/api/export?approved_only=true&format=json','download') +
    anchor('Export all JSON','/api/export?approved_only=false&format=json','download') +
    '</div><p class="fine muted section-space">The sequencer file has one row per account with its approved email, follow-up and LinkedIn text. Add the contact name and email yourself: SignalOps does not guess them.</p>');
}

function actionDialog(title, message, confirm, action, value) {
  showDialog(title,'','<p>' + html(message) + '</p><div class="dialog-actions">' +
    button('Cancel',{action:'close-dialog'}) + button(confirm,{action,value,style:'danger'}) + '</div>');
}

function selectWorkspace(id) {
  state.workspace = id;
  setActiveWorkspace(id);
  storeWorkspace(id);
}

async function fetchWorkspaces() {
  state.workspaces = await api('/api/workspaces');
  // Public mode has one workspace per visitor; locally, a workspace deleted elsewhere falls back to the default.
  if (!state.workspaces.some(item => item.id === state.workspace)) selectWorkspace(state.workspaces[0]?.id ?? 'default');
}

async function fetchBase() {
  await fetchWorkspaces();
  const [accounts,campaigns,runs,settings,metrics,publicMode,watches,alerts] = await Promise.all([
    api('/api/accounts'), api('/api/campaigns'), api('/api/runs'), api('/api/settings'), api('/api/metrics').catch(() => null),
    api('/api/public').catch(() => ({ enabled: false })), api('/api/watches').catch(() => []), api('/api/alerts').catch(() => [])
  ]);
  state.watches = watches;
  state.alerts = alerts;
  state.public = publicMode;
  state.accounts = accounts;
  state.campaigns = campaigns;
  state.runs = runs;
  state.settings = settings;
  setSignalTypes(settings.signal_types);
  state.metrics = metrics;
}

async function refreshPage() {
  const token = ++navigationVersion;
  try {
    const current = route();
    if (current.page === 'account' || current.page === 'outreach') {
      const id = current.id || [...state.accounts].sort((a,b) => (b.score ?? -1) - (a.score ?? -1)).find(account => account.outreach_status && account.outreach_status !== 'pending')?.id || state.accounts[0]?.id;
      const detail = id ? await api('/api/accounts/' + encodeURIComponent(id)) : null;
      const syncs = detail && state.settings.crm?.configured
        ? await api('/api/crm/syncs?account_id=' + encodeURIComponent(detail.id)).catch(() => []) : [];
      if (token !== navigationVersion) return;
      state.account = detail;
      state.crmSyncs = syncs;
    } else if (current.page === 'review') {
      const queue = await api('/api/review');
      if (token !== navigationVersion) return;
      state.review = queue;
      state.details = queue;  // Source buttons look their account up here.
    } else if (current.page === 'monitoring') {
      const ids = [...new Set(state.alerts.map(alert => alert.account_id))].slice(0,20);
      const details = await Promise.all(ids.map(id => api('/api/accounts/' + encodeURIComponent(id)).catch(() => null)));
      if (token !== navigationVersion) return;
      state.details = details.filter(Boolean);
    } else if (current.page === 'signals' || current.page === 'overview') {
      const accounts = current.page === 'overview' && state.metrics
        ? [...state.accounts].sort((a,b) => (b.score ?? -1) - (a.score ?? -1)).slice(0,3) : state.accounts;
      const details = await Promise.all(accounts.map(account => api('/api/accounts/' + encodeURIComponent(account.id))));
      if (token !== navigationVersion) return;
      state.details = details;
    }
    if (token === navigationVersion) render(current);
  } catch (error) {
    if (token === navigationVersion) showFailure(error);
  }
}

function publicBanner() {
  if (!state.public?.enabled) return '';
  return '<p class="public-banner" role="status">Public demo · data resets daily · live runs left today: ' + html(state.public.live_runs_left ?? 0) + '</p>';
}

let navigationVersion = 0;
function render(current = route(), { preserve = false } = {}) {
  if (!preserve) renderShell(current.page,state.account);
  const openSteps = preserve ? [...main.querySelectorAll('[data-run-step][open]')].map(item => item.dataset.runStep) : [];
  const focused = preserve ? document.activeElement?.closest('[data-run-step]')?.dataset.runStep : '';
  const view = () => {
    switch (current.page) {
      case 'account': return state.account ? accountPage(state,state.account) : empty('Account not found','Select an account from the account list.','accounts',anchor('All accounts',path('accounts'),'back'));
      case 'company': return companyPage(state);
      case 'campaigns': return campaignsPage(state);
      case 'accounts': return accountsPage(state);
      case 'signals': return signalsPage(state);
      case 'monitoring': return monitoringPage(state);
      case 'review': return reviewPage(state);
      case 'outreach': return studioPage(state,state.account);
      case 'activity': return activityPage(state);
      case 'settings': return settingsPage(state);
      default: return overview(state);
    }
  };
  main.innerHTML = publicBanner() + view();
  main.setAttribute('aria-busy','false');
  for (const details of main.querySelectorAll('[data-run-step]')) {
    if (openSteps.includes(details.dataset.runStep)) details.open = true;
    if (details.dataset.runStep === focused) details.querySelector('summary')?.focus();
  }
}

function showFailure(error) {
  main.innerHTML = panel('Workspace unavailable','<div class="panel-body">' + alert(error.message,'warning') + '<div class="section-space">' +
    button('Try again',{action:'refresh',icon:'refresh'}) + '</div></div>',{glyph:'alert'});
  main.setAttribute('aria-busy','false');
}

async function reload() {
  try {
    renderShell(route().page);
    await fetchBase();
    await refreshPage();
  } catch(error) {
    showFailure(error);
  }
}

async function mutation(callback, trigger, errorTarget) {
  if (state.busy) return;
  state.busy = true;
  if (trigger) trigger.disabled = true;
  if (errorTarget) errorTarget.textContent = '';
  try {
    await callback();
  } catch(error) {
    if (errorTarget?.isConnected) errorTarget.textContent = error.message;
    else notify(error.message,'error');
  } finally {
    state.busy = false;
    if (trigger?.isConnected) trigger.disabled = false;
  }
}

function panelTab(kind, value, focus = true) {
  if (kind === 'detail') state.accountTab = value;
  else state.studioTab = value;
  render(route(),{preserve:true});
  if (focus) document.getElementById(kind + '-tab-' + value)?.focus();
}

const splitList = raw => String(raw ?? '').split(/[\n,]/).map(item => item.trim()).filter(Boolean);
const splitUrls = raw => String(raw ?? '').split(/\r?\n/).map(url => url.trim()).filter(Boolean);
const post = (url,body) => api(url,{method:'POST',body});
const draftUrl = id => '/api/drafts/' + encodeURIComponent(id);

async function runAction(action, value, trigger) {
  const textarea = document.getElementById('draft-body');
  switch (action) {
    case 'toggle-menu': trigger.setAttribute('aria-expanded',sidebar.classList.toggle('open')); return;
    case 'refresh': await reload(); return;
    case 'new-campaign': campaignForm(); return;
    case 'campaign-for': campaignForm({seller:value,mode:'live'}); return;
    case 'edit-profile': {
      const profile = (state.settings.sellers ?? []).find(item => item.id === value);
      if (!profile) return;
      showDialog('Edit profile','Correct what the website draft got wrong. Searches are rebuilt from the signals you choose.',
        profileEditForm(profile) + '<div class="dialog-actions">' + button('Cancel',{action:'close-dialog'}) +
        button('Save profile',{type:'submit',style:'primary',icon:'check'}) + '</div>','profile-edit-form');
      dialog.querySelector('form').dataset.profileId = value;
      return;
    }
    case 'delete-profile': {
      const profile = (state.settings.sellers ?? []).find(item => item.id === value);
      if (!profile) return;
      showDialog('Delete ' + profile.name + '?','The profile is removed. Campaigns that use it must be gone first.',
        '<p class="form-error" id="profile-delete-error" role="alert"></p><div class="dialog-actions">' + button('Cancel',{action:'close-dialog'}) +
        button('Delete profile',{action:'confirm-delete-profile',value,style:'primary'}) + '</div>');
      return;
    }
    case 'confirm-delete-profile':
      // Already inside mutation(): report a refusal in the dialog rather than as a toast behind it.
      try {
        await api('/api/sellers/' + encodeURIComponent(value),{method:'DELETE'});
      } catch(error) {
        document.getElementById('profile-delete-error').textContent = error.message;
        return;
      }
      dialog.close();
      await fetchBase();
      render();
      notify('Profile deleted.');
      return;
    case 'live-research': liveResearchForm(); return;
    case 'add-research-sources': addResearchSourcesForm(...value.split('~')); return;
    case 'suggest-public-urls': {
      const urls = trigger.closest('form').elements.urls;
      urls.value = [...new Set([...splitUrls(urls.value), ...liveStarterUrls])].join('\n');
      urls.focus();
      return;
    }
    case 'close-dialog': dialog.close(); return;
    case 'export': exportDialog(); return;
    case 'workspaces':
      await fetchWorkspaces();
      showDialog('Workspaces','Each workspace keeps its own campaigns, profiles, watches and approvals.',workspacesDialog(state));
      return;
    case 'switch-workspace': await switchWorkspace(value); return;
    case 'delete-workspace': {
      const workspace = state.workspaces.find(item => item.id === value);
      if (!workspace) return;
      showDialog('Delete ' + workspace.name + '?','This deletes its ' + workspace.campaigns + ' campaign(s) with their accounts, drafts, approvals, watches and generated seller profiles. It cannot be undone.',
        '<p class="form-error" id="workspace-delete-error" role="alert"></p><div class="dialog-actions">' + button('Cancel',{action:'close-dialog'}) +
        button('Delete workspace',{action:'confirm-delete-workspace',value,style:'danger'}) + '</div>');
      return;
    }
    case 'confirm-delete-workspace':
      try {
        await api('/api/workspaces/' + encodeURIComponent(value),{method:'DELETE'});
      } catch(error) {
        document.getElementById('workspace-delete-error').textContent = error.message;
        return;
      }
      await switchWorkspace('default','Workspace deleted.');
      return;
    case 'detail-tab': panelTab('detail',value); return;
    case 'studio-tab': panelTab('studio',value); return;
    case 'show-evidence': {
      const [accountId,evidenceId] = value.split('~');
      const account = state.account?.id === accountId ? state.account : state.details.find(item => item.id === accountId);
      const evidence = account?.evidence.find(item => String(item.id) === evidenceId);
      if (evidence) showDialog('Source evidence',account.name,evidenceRecord(evidence,account));
      return;
    }
    case 'watch-campaign': {
      const campaign = state.campaigns.find(item => item.id === value);
      if (!campaign) return;
      showDialog('Watch ' + campaign.name,'SignalOps reruns the campaign on this schedule and lists new signals and sources on the Monitoring page.',
        field('How often','<select name="interval_hours">' + watchIntervals(campaign) + '</select>',
          {full:true,hint:state.public?.enabled ? 'Public demo campaigns last a day, so they are checked hourly. Offline demo checks are free.'
            : campaign.mode === 'live' ? 'Each check is a full live run and spends search and model credits.' : 'Offline demo checks are free.'}) +
        '<p class="form-error" id="watch-error" role="alert"></p><div class="dialog-actions">' + button('Cancel',{action:'close-dialog'}) +
        button('Start watching',{type:'submit',style:'primary',icon:'bell'}) + '</div>','watch-form');
      dialog.querySelector('form').dataset.campaignId = value;
      return;
    }
    case 'unwatch-campaign':
      await api('/api/campaigns/' + encodeURIComponent(value) + '/watch',{method:'DELETE'});
      await fetchBase();
      render();
      notify('Stopped watching.');
      return;
    case 'read-alerts':
      await post('/api/alerts/read',{});
      await fetchBase();
      render();
      notify('All changes marked as read.');
      return;
    case 'run-campaign':
      await post('/api/campaigns/' + encodeURIComponent(value) + '/run');
      await fetchBase();
      navigate('activity');
      notify('Campaign run started.');
      return;
    case 'retry-run':
      await post('/api/runs/' + encodeURIComponent(value) + '/retry');
      await fetchBase();
      render(route(),{preserve:true});
      notify('Workflow retry started.');
      return;
    case 'cancel-run':
      await post('/api/runs/' + encodeURIComponent(value) + '/cancel');
      await fetchBase();
      render(route(),{preserve:true});
      notify('Cancellation requested.');
      return;
    case 'reset-demo':
      actionDialog('Reset demo data?','This restores the sample demo campaign and discards its draft edits and approvals.','Restore demo data','confirm-reset');
      return;
    case 'clear-integration': {
      const body = { webhook: { webhook_url: '', webhook_secret: '' }, secret: { webhook_secret: '' }, hubspot: { hubspot_token: '' } }[value];
      if (!body) return;
      await api('/api/workspaces/' + encodeURIComponent(state.workspace) + '/integrations',{method:'PUT',body});
      await fetchBase();
      render();
      notify({ webhook: 'Webhook removed.', secret: 'Signing secret removed.', hubspot: 'HubSpot token removed.' }[value]);
      return;
    }
    case 'test-webhook': {
      const result = await post('/api/integrations/webhook/test');
      await fetchBase();
      render();
      notify(result.delivered ? 'Test event delivered.' : 'The webhook did not accept the test event.');
      return;
    }
    case 'confirm-reset':
      await post('/api/demo/reset');
      state.edits.clear();
      dialog.close();
      await fetchBase();
      navigate('overview');
      notify('Demo data restored.');
      return;
    case 'copy-draft':
      if (!textarea) return;
      try {
        await navigator.clipboard.writeText(textarea.value);
        notify('Draft copied.');
      } catch {
        textarea.focus();
        textarea.select();
        notify('Draft selected. Use your keyboard to copy it.');
      }
      return;
    case 'regenerate-draft':
      actionDialog('Regenerate this draft?','The regenerated draft replaces the current text and requires a new review.','Regenerate draft','confirm-regenerate',value);
      return;
    case 'confirm-regenerate':
      await post(draftUrl(value) + '/regenerate');
      state.edits.delete(value);
      dialog.close();
      await refreshPage();
      notify('Draft regenerated.');
      return;
    case 'sync-crm':
      await post(draftUrl(value) + '/crm');
      await refreshPage();
      notify('Added to HubSpot.');
      return;
    case 'review-back': moveReview(-1); return;
    case 'review-skip': moveReview(1); return;
    case 'review-clear':
      state.reviewFilters = { checks: '', channel: '' };
      moveReview(0);
      return;
    case 'review-approve':
    case 'approve-draft': {
      if (state.edits.has(value)) throw new Error('Save your edits before approving.');
      const drafts = route().page === 'review' ? state.review.flatMap(account => account.drafts) : state.account?.drafts ?? [];
      const missing = unsourced(drafts.find(draft => draft.id === value)?.review);
      if (!missing.length) { await approveDraft(value); return; }
      showDialog('Approve without a source?','SignalOps found nothing that backs ' + (missing.length === 1 ? 'this line.' : 'these lines.') + ' Approve only if you know it is true.',
        '<ul class="unsourced-lines">' + missing.map(line => '<li><mark class="mark-no">' + html(line.text) + '</mark></li>').join('') + '</ul><div class="dialog-actions">' +
        button('Go back',{action:'close-dialog'}) + button('Approve anyway',{action:'approve-unsourced',value,style:'danger'}) + '</div>');
      return;
    }
    case 'approve-unsourced':
      dialog.close();
      await approveDraft(value,true);
      return;
  }
}

async function approveDraft(id, acceptUnsourced = false) {
  const queued = route().page === 'review';
  if (queued) state.reviewIndex = currentReview(state).index;  // The next draft moves into this place.
  await post(draftUrl(id) + '/approve' + (acceptUnsourced ? '?accept_unsourced=true' : ''));
  if (queued) state.reviewId = '';
  await fetchBase();
  await refreshPage();
  if (queued) focusReview();
  notify('Draft approved.');
}

function focusReview() {
  (document.getElementById('review-title') ?? main).focus();
}

function moveReview(step) {
  const { items, index } = currentReview(state);
  state.reviewIndex = Math.max(0,Math.min(items.length - 1,index + step));
  state.reviewId = items[state.reviewIndex]?.draft.id ?? '';
  render(route(),{preserve:true});
  focusReview();
}

function filterReview(change) {
  Object.assign(state.reviewFilters,change);
  state.reviewId = '';
  state.reviewIndex = 0;
  const focused = document.activeElement?.id;
  render(route(),{preserve:true});
  document.getElementById(focused)?.focus();
}

async function switchWorkspace(id, message = '') {
  selectWorkspace(id);
  state.edits.clear();
  state.filters = defaultFilters();
  state.account = null;
  state.details = [];
  state.review = [];
  state.reviewId = '';
  state.reviewIndex = 0;
  if (dialog.open) dialog.close();
  await fetchBase();
  navigate('overview');
  notify(message || 'Opened ' + currentWorkspace(state).name + '.');
}

const readonlyActions = new Set(['review-back','review-skip','review-clear','workspaces','delete-workspace','new-campaign','edit-profile','delete-profile','live-research','add-research-sources','suggest-public-urls','close-dialog','detail-tab','studio-tab','show-evidence','copy-draft','toggle-menu','export','reset-demo','regenerate-draft']);
document.addEventListener('click', event => {
  const control = event.target.closest('button[data-action]');
  if (control?.disabled) return;
  if (control) {
    const { action, value } = control.dataset;
    const invoke = () => runAction(action,value,control);
    if (readonlyActions.has(action)) void invoke();
    else void mutation(invoke,control);
  } else if (!event.target.closest('#sidebar') || event.target.closest('.nav-link')) {
    sidebar.classList.remove('open');
    header.querySelector('.mobile-menu')?.setAttribute('aria-expanded','false');
  }
});

document.addEventListener('keydown',event => {
  const current = event.target.closest('[role="tab"]');
  if (!current || !['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
  const candidates = [...current.closest('[role="tablist"]').querySelectorAll('[role="tab"]')];
  const index = candidates.indexOf(current);
  const selected = event.key === 'Home' ? 0 : event.key === 'End' ? candidates.length - 1 :
    (index + (event.key === 'ArrowRight' ? 1 : -1) + candidates.length) % candidates.length;
  event.preventDefault();
  panelTab(current.dataset.action.split('-')[0],candidates[selected].dataset.value);
});

function updateAccountResults() {
  const target = document.getElementById('account-results');
  if (target) target.innerHTML = accountResults(state);
}

document.addEventListener('input',event => {
  const target = event.target;
  if (target.id === 'account-search') {
    state.filters.search = target.value;
    updateAccountResults();
  }
  if (target.id === 'draft-body') {
    const form = target.closest('form');
    const id = form.dataset.draftId;
    const draft = state.account?.drafts.find(item => item.id === id);
    const dirty = target.value !== draft?.body;
    if (dirty) state.edits.set(id,target.value);
    else state.edits.delete(id);
    document.getElementById('draft-edit-status').textContent = dirty ? 'Unsaved edits' : 'Saved draft';
    const running = state.runs.some(run => run.campaign_id === state.account?.campaign_id && activeRun(run));
    form.querySelector('[data-action="approve-draft"]').disabled = running || dirty || draft?.review?.status !== 'pass' || draft.status === 'approved';
  }
});

document.addEventListener('change',event => {
  const target = event.target;
  switch (target.id) {
    case 'campaign-mode': document.getElementById('live-sources').hidden = target.value !== 'live'; break;
    case 'campaign-seller': document.getElementById('campaign-focus').innerHTML = productFocusOptions(target.value); break;
    case 'campaign-csv': void importCompanies(target); break;
    case 'priority-filter': state.filters.priority = target.value; updateAccountResults(); break;
    case 'campaign-filter': state.filters.campaign = target.value; updateAccountResults(); break;
    case 'sort-filter': state.filters.sort = target.value; updateAccountResults(); break;
    case 'review-checks': filterReview({checks:target.value}); break;
    case 'review-channel': filterReview({channel:target.value}); break;
    case 'studio-account': navigate('outreach',target.value); break;
  }
});

document.addEventListener('submit',event => {
  const form = event.target;
  if (form.id === 'live-research-form') {
    event.preventDefault();
    const fields = new FormData(form);
    const urls = splitUrls(fields.get('urls'));
    void mutation(async () => {
      const campaign = await post('/api/campaigns',{
        name:fields.get('name'), mode:'live', urls, account_limit:6,
        objective:'Find public, evidence-backed reasons to ask about API or AI infrastructure.'
      });
      await post('/api/campaigns/' + encodeURIComponent(campaign.id) + '/run');
      dialog.close();
      await fetchBase();
      navigate('activity');
      notify('Live public-source research started.');
    },event.submitter,document.getElementById('live-research-error'));
  } else if (form.id === 'workspace-form') {
    event.preventDefault();
    const name = new FormData(form).get('name');
    void mutation(async () => {
      const created = await post('/api/workspaces',{name});
      await switchWorkspace(created.id,'Created ' + created.name + '.');
    },event.submitter,document.getElementById('workspace-error'));
  } else if (form.id === 'integrations-form') {
    event.preventDefault();
    const fields = new FormData(form);
    const body = {};
    for (const key of ['webhook_url','webhook_secret','hubspot_token']) {
      const value = String(fields.get(key) ?? '').trim();
      if (value) body[key] = value;  // Empty means keep; removing is a separate button.
    }
    if (!Object.keys(body).length) { document.getElementById('integrations-error').textContent = 'Enter a value to save.'; return; }
    void mutation(async () => {
      await api('/api/workspaces/' + encodeURIComponent(state.workspace) + '/integrations',{method:'PUT',body});
      await fetchBase();
      render();
      notify('Integrations saved for ' + currentWorkspace(state).name + '.');
    },event.submitter,document.getElementById('integrations-error'));
  } else if (form.id === 'workspace-rename-form') {
    event.preventDefault();
    const name = new FormData(form).get('name');
    void mutation(async () => {
      const renamed = await api('/api/workspaces/' + encodeURIComponent(state.workspace),{method:'PATCH',body:{name}});
      await fetchBase();
      render();
      notify('Renamed to ' + renamed.name + '.');
    },event.submitter,document.getElementById('workspace-rename-error'));
  } else if (form.id === 'research-sources-form') {
    event.preventDefault();
    const fields = new FormData(form);
    const { campaignId, runId } = form.dataset;
    void mutation(async () => {
      await post('/api/campaigns/' + encodeURIComponent(campaignId) + '/import',{
        companies:splitList(fields.get('companies')), urls:splitUrls(fields.get('urls'))
      });
      if (runId) await post('/api/runs/' + encodeURIComponent(runId) + '/retry');
      dialog.close();
      await fetchBase();
      await refreshPage();
      notify(runId ? 'Sources saved. Workflow retry started.' : 'Research sources saved.');
    },event.submitter,document.getElementById('source-error'));
  } else if (form.id === 'company-form') {
    event.preventDefault();
    const website = new FormData(form).get('website');
    const submit = event.submitter;
    const original = submit?.innerHTML;
    if (submit) submit.textContent = 'Reading your pages…';
    void mutation(async () => {
      try {
        const profile = await post('/api/sellers/generate',{website});
        await fetchBase();
        render();
        notify('Profile built for ' + profile.name + '. ' + profile.origin + '.');
      } finally {
        if (submit?.isConnected) submit.innerHTML = original;
      }
    },submit,document.getElementById('company-error'));
  } else if (form.id === 'watch-form') {
    event.preventDefault();
    const id = form.dataset.campaignId;
    const interval = Number(new FormData(form).get('interval_hours'));
    void mutation(async () => {
      await api('/api/campaigns/' + encodeURIComponent(id) + '/watch',{method:'PUT',body:{interval_hours:interval}});
      dialog.close();
      await fetchBase();
      render();
      notify(({1:'Watching hourly.',24:'Watching daily.',168:'Watching weekly.'})[interval] ?? 'Watching.');
    },event.submitter,document.getElementById('watch-error'));
  } else if (form.id === 'profile-edit-form') {
    event.preventDefault();
    const id = form.dataset.profileId;
    const profile = (state.settings.sellers ?? []).find(item => item.id === id);
    if (!profile) return;
    const body = readProfileEdit(form, profile);
    const error = document.getElementById('profile-edit-error');
    if (!body.products.length) { error.textContent = 'Keep at least one product.'; return; }
    const missing = body.products.find(item => !item.categories.length);
    if (missing) { error.textContent = 'Choose at least one signal for ' + missing.name + '.'; return; }
    void mutation(async () => {
      const saved = await api('/api/sellers/' + encodeURIComponent(id),{method:'PUT',body});
      dialog.close();
      await fetchBase();
      render();
      notify('Profile saved for ' + saved.name + '.');
    },event.submitter,error);
  } else if (form.id === 'campaign-form') {
    event.preventDefault();
    const fields = Object.fromEntries(new FormData(form));
    const values = {
      ...fields, companies: splitList(fields.companies), urls: fields.mode === 'live' ? splitUrls(fields.urls) : [],
      account_limit: Number(fields.account_limit)
    };
    void mutation(async () => {
      await post('/api/campaigns',values);
      dialog.close();
      await fetchBase();
      navigate('campaigns');
      notify('Campaign created.');
    },event.submitter,document.getElementById('campaign-error'));
  } else if (form.id === 'draft-form') {
    event.preventDefault();
    const id = form.dataset.draftId;
    const body = new FormData(form).get('body');
    void mutation(async () => {
      await api(draftUrl(id),{method:'PATCH',body:{body}});
      if (state.edits.get(id) === body) state.edits.delete(id);
      await fetchBase();
      await refreshPage();
      notify('Draft saved and checked.');
    },event.submitter,document.getElementById('draft-error'));
  }
});

function watchIntervals(campaign) {
  if (state.public?.enabled) return options([['1','Hourly']],'1');
  const choices = [['24','Daily'],['168','Weekly']];
  if (campaign.mode === 'demo') choices.unshift(['1','Hourly (offline demo)']);
  return options(choices,'168');
}

async function importCompanies(input) {
  const file = input.files?.[0];
  const status = document.getElementById('campaign-csv-status');
  if (!file) return;
  if (file.size > 2_000_000) { status.textContent = 'That file is over 2 MB. Export only the company columns.'; return; }
  // A campaign researches at most its account limit, so import no more than the largest limit allowed.
  const limit = document.querySelector('#campaign-form [name="account_limit"]');
  const most = Number(limit?.max) || 12;
  const { values, total, column } = companiesFromCsv(await file.text(), most);
  if (!values.length) { status.textContent = 'No companies found in that file.'; return; }
  document.getElementById('campaign-companies').value = values.join('\n');
  if (limit) limit.value = String(Math.max(Number(limit.value) || 1, values.length));
  status.textContent = 'Imported ' + values.length + (total > values.length ? ' of ' + total : '') + ' companies' +
    (column ? ' from the “' + column + '” column' : '') + (total > values.length ? '. A campaign takes up to ' + most + '.' : '.');
}

function setRouteOptions() {
  const current = route();
  if (current.page === 'account') state.accountTab = 'summary';
  if (current.page === 'accounts') state.filters.campaign = current.query.get('campaign') ?? '';
  if (current.page === 'outreach') {
    const channel = current.query.get('channel');
    if (['email','linkedin','cold_call','follow_up','objections','handoff'].includes(channel)) state.studioTab = channel;
  }
}

window.addEventListener('hashchange', () => {
  if (location.hash === '#main') {
    main.focus({preventScroll:true});
    return;
  }
  sidebar.classList.remove('open');
  setRouteOptions();
  window.scrollTo(0,0);
  void refreshPage().then(() => main.focus({preventScroll:true}));
});

let polling = false;
setInterval(async () => {
  if (polling || state.busy || !state.runs.some(activeRun)) return;
  polling = true;
  try {
    const prior = state.runs[0]?.status;
    const workspace = state.workspace;
    const [runs,accounts] = await Promise.all([api('/api/runs'),api('/api/accounts')]);
    if (workspace !== state.workspace) return;  // Switched while this poll was in flight.
    [state.runs,state.accounts] = [runs,accounts];
    const current = route();
    const completed = !state.runs.some(activeRun);
    if (completed) {
      await fetchBase();
      announce.textContent = 'Campaign run ' + (state.runs[0]?.status ?? 'updated') + '.';
    } else if (prior !== state.runs[0]?.status) {
      announce.textContent = 'Campaign run ' + state.runs[0].status + '.';
    }
    const visible = route();
    if (visible.page !== current.page || visible.id !== current.id) return;
    if (['overview','activity','campaigns'].includes(current.page)) render(current,{preserve:true});
    if (current.page === 'accounts') updateAccountResults();
    if (completed && ['overview','signals','account','outreach'].includes(current.page)) {
      const editor = current.page === 'outreach' && document.activeElement?.id === 'draft-body'
        ? [document.activeElement.selectionStart,document.activeElement.selectionEnd] : null;
      await refreshPage();
      if (editor && route().page === 'outreach') {
        const newEditor = document.getElementById('draft-body');
        newEditor?.focus({preventScroll:true});
        newEditor?.setSelectionRange(...editor);
      }
    }
  } catch(error) {
    notify(error.message,'error');
  } finally {
    polling = false;
  }
},900);

setRouteOptions();
void reload();
