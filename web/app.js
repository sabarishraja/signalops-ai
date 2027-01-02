import { button, empty, html, icon, label, options, setCustomer, setReadOnly } from './ui.js';
import { companiesPage, companyDetailPage } from './operator.js';
import { companyOf, readProduct, setupPage, setupStep } from './setup.js';
import { accountPage, canUndo, channels, citeDialog, evidenceRecord, studioActions, studioPage } from './account.js';
import { companyPage, profileEditForm, readProfileEdit, setSignalTypes } from './company.js';
import { monitoringPage, unreadCount } from './monitoring.js';
import { companiesFromCsv } from './csv.js';
import { bodyOf, chip, needsSource, partsOf, unsourced, withoutPart } from './lines.js';
import { currentReview, reviewPage } from './review.js';
import { activeWorkspace, currentWorkspace, setActiveWorkspace, storeWorkspace, storedWorkspace, workspaceRound, workspaceSwitch, workspacesDialog } from './workspaces.js';
import { agentPage, agentsPage, chooseAgentsForm, fillScout, limitAgents, markResult, readScout, scoutPage, scoutProblem, trialResult } from './agents.js';
import { keepsList } from './contacts.js';
import { readWritingRules, savedRules } from './writing.js';
import { retentionDialog, retentionPreview } from './retention.js';
import { resultsPage } from './results.js';
import { createTour, tourOffer } from './tour.js';
import { closeCompanyForm, closingNote, leavingPanels } from './closing.js';
import { accountSettingsPage, auditPage, companyDetailsPanel, deleteAccountForm, fillResponsible, isOwner, isViewer, newKeyDialog, noWorkspacePage, personLink, roleNames, teamPage, viewerNote } from './team.js';
import { accountResults, accountsPage, activeRun, activityPage, anchor, campaignsPage, channelLabel, menuFor, newCampaignPage, overview, pages, path, productOptions, sectionOf, settingsPage, signalResults, signalsPage } from './workspace.js';

const main = document.querySelector('#main');
const sidebar = document.querySelector('#sidebar');
const header = document.querySelector('#header');
// The links to a section's pages. Before the main area, so "Skip to content" skips them and a redrawn page keeps them.
const sectionLinks = document.createElement('div');
sectionLinks.id = 'section-links';
main.before(sectionLinks);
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
  session: null, members: [], invitations: [], keys: [], sessions: [], feedback: [], feedbackText: {}, audit: { area: '', events: [], more: false },
  review: [], reviewId: '', reviewIndex: 0, campaignMetrics: {},
  filters: defaultFilters(), signalFilters: { account: '', kind: '', sort: 'newest' }, studioTab: 'email',
  edits: new Map(),  // Unsaved drafts by id, as the parts from lines.js.
  companies: [], companyDetail: null, service: null,  // The operator's console.
  sso: null,  // The company's single sign-on, for an owner.
  registration: null,  // What the company said about itself, and who is responsible.
  outcomes: [], results: null, resultsCampaign: '',  // What happened to the messages of the account on screen, and the counts.
  agents: [], agent: null, sources: [], templates: [], verdicts: [], contacts: null, doNotContact: null, writingRules: null,
  busy: false
};

const tour = createTour({ state, main, arrive });

function route() {
  const value = (location.hash.slice(1) || (state.session?.operator ? 'companies' : 'overview')).split('?');
  const [page, id] = value[0].split('/');
  return {
    page: page === 'account' || pages.some(([key]) => key === page) && !(['me','team'].includes(page) && !state.session?.user) && !(page === 'companies' && !state.session?.operator) ? page : 'overview',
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
  if (response.status === 401) {  // Signed out here or elsewhere. Never resolves: the page is leaving.
    location.replace('/signin');
    return new Promise(() => {});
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
    else if (Array.isArray(detail)) message = [...new Set(detail.map(problem))].join('. ') + '.';
    else if (detail?.message) message = detail.message;
    throw new Error(message);
  }
  return data;
}

/** A refused value in words. In a list, the last part of `loc` is a position, so the list's name goes first. */
function problem({ loc = [], msg }) {
  const at = loc.at(-1);
  const name = typeof at === 'number' && loc.length > 1 ? label(loc.at(-2)) + ' ' + (at + 1) : label(at ?? 'input');
  return name + ' ' + msg.replace(/^(String|List|Input) should/,'should').replace(/^Value error, /,'').replace(/ after validation, not \d+$/,'').replace(/\.$/,'');
}

function navCount(page) {
  const [total, meaning] = page === 'monitoring' ? [unreadCount(state),'unread changes'] : page === 'review' ? [state.review.reduce((sum, account) => sum + account.drafts.length,0),'drafts waiting'] : [0];
  return total ? '<span class="nav-count" aria-label="' + total + ' ' + meaning + '">' + total + '</span>' : '';
}

/** `current` is "page" when the link's own page is open, "true" when another page of its section is, or empty. */
function navLink([section, [page, , glyph]], current) {
  return '<a class="nav-link" href="' + path(page) + '"' + (current ? ' aria-current="' + current + '"' : '') + '>' + icon(glyph) + html(section) +
    navCount(page === 'accounts' ? 'monitoring' : page) + '</a>';
}

/** The pages of a section, as plain links: each has its own address. One page needs no links. */
function pageLinks([section, ...items], current) {
  if (items.length < 2) return '';
  return '<nav class="section-nav" aria-label="' + html(section) + ' pages">' + items.map(([page, title]) =>
    '<a href="' + path(page) + '"' + (page === current ? ' aria-current="page"' : '') + '>' + html(title) + (page === 'monitoring' ? navCount(page) : '') + '</a>').join('') + '</nav>';
}

function dataNote(current, account) {
  if (state.public?.enabled) return '<p class="data-note public" role="status">Public demo · resets daily · live runs left today: ' + html(state.public.live_runs_left ?? 0) + '</p>';
  const scoped = (current === 'account' || current === 'outreach') && account;
  const modes = new Set(scoped ? [account.mode] : state.campaigns.map(campaign => campaign.mode));
  if (!modes.has('demo')) return '';
  return '<p class="data-note">' + (modes.size > 1 ? 'Includes simulated data' : 'Simulated data: fictional companies') + '</p>';
}

function renderShell(current, account) {
  const { id } = route();
  const menu = menuFor(state);
  const home = sectionOf(current);
  const [section, [first] = []] = home ?? [];
  const name = pages.find(([page]) => page === (current === 'account' ? 'accounts' : current))?.[1] || 'Overview';
  // One record, or the form for a new one. The breadcrumb leads back from it, so it shows no links.
  const record = current === 'account' || ['agents','companies'].includes(current) && Boolean(id) || current === 'campaigns' && id === 'new';
  const within = current === 'account' ? account?.name ?? '' : record && id === 'new' ? 'New' : current === 'agents' && id ? state.agent?.name ?? '' : '';
  const own = current === first && !record;
  sidebar.innerHTML = '<a class="brand" href="#overview"><span class="brand-mark">' + icon('logo',20) + '</span>SignalOps</a>' +
    workspaceSwitch(state) + '<nav aria-label="Main navigation">' + menu.map(item => navLink(item,item[0] !== section ? '' : own ? 'page' : 'true')).join('') + '</nav>' +
    '<button type="button" class="nav-link phone-only" data-action="export">' + icon('download') + 'Export</button><div class="sidebar-foot">' + personLink(state,current) + (state.session?.signups === 'company' ? '' : '<p>Independent portfolio project</p>') + '</div>';
  document.title = (within || name) + ' · SignalOps';
  document.body.dataset.page = current;
  const last = within || (name === section ? '' : name);
  const lead = !home || !last && own ? '' : own ? '<span>' + html(section) + '</span>' : '<a href="' + path(first) + '">' + html(section) + '</a>';
  header.innerHTML = '<div class="breadcrumb"><button type="button" class="round menu-button phone-only" data-action="toggle-menu" aria-expanded="' + sidebar.classList.contains('open') +
    '" aria-controls="sidebar" aria-label="Toggle navigation">' + icon('menu',20) + '</button><span class="crumb-workspace">' + html(currentWorkspace(state).name) + '<span aria-hidden="true"> / </span></span>' +
    (lead && '<span class="crumb-section">' + lead + (last ? '<span aria-hidden="true"> / </span>' : '') + '</span>') + (last || !lead ? '<strong>' + html(last || name) + '</strong>' : '') + '</div><div class="topbar-actions">' + dataNote(current,account) +
    '<span class="desk-only">' + button('Export',{action:'export',icon:'download',small:true}) + '</span>' + workspaceRound(state) + '</div>';
  const shown = menu.find(item => item[0] === section);
  sectionLinks.innerHTML = shown && !record ? pageLinks(shown,current) : '';
  const open = sectionLinks.querySelector('[aria-current]');  // On a narrow screen the row scrolls: start at the open page.
  if (open) open.parentElement.scrollLeft = open.offsetLeft - (open.parentElement.clientWidth - open.offsetWidth) / 2;
}

let undo = null;

/** A message at the foot of the page. `back` adds an Undo button that runs it. */
function notify(message, type = 'success', back = null) {
  const item = document.createElement('div');
  item.className = 'toast ' + (type === 'error' ? 'error' : '');
  item.innerHTML = icon(type === 'error' ? 'alert' : 'check',18) + '<span>' + html(message) + '</span>' + (back ? button('Undo',{action:'undo',style:'text'}) : '');
  notifyRegion.querySelectorAll('[data-action="undo"]').forEach(old => old.remove());  // Only the latest action can be undone.
  undo = back;
  notifyRegion.append(item);
  setTimeout(() => item.remove(),back ? 9000 : 5600);
}

// Where the person was, so the keyboard keeps its place when a control is redrawn, disabled or gone.
let acting = null;  // Of the action under way.
let opener = null;  // Of the dialog on screen.

function placeOf(element) {
  if (!element || !main.contains(element)) return null;
  return { hash:location.hash, id:element.id, form:element.form?.id, action:element.dataset.action, value:element.dataset.value,
    panel:element.closest('.panel')?.querySelector('h2')?.textContent };
}

/** Focus what took the place of the control, or the heading over it. Leaves a focus that is already somewhere alone. */
function keepPlace(place) {
  if (!place || dialog.open || location.hash !== place.hash) return;
  if (document.activeElement && document.activeElement !== document.body && !document.activeElement.disabled) return;
  const panel = place.panel && [...main.querySelectorAll('.panel')].find(item => item.querySelector('h2')?.textContent === place.panel);
  const controls = [...(panel || main).querySelectorAll('button[data-action]:not(:disabled)')];
  const signal = place.action === 'judge-signal' ? place.value.split('~').slice(0,2).join('~') + '~' : '';
  const found = (place.id && document.getElementById(place.id))
    || (place.action && (controls.find(item => item.dataset.action === place.action && item.dataset.value === place.value)
      || (place.value !== undefined && controls.find(item => item.dataset.value === place.value))
      || (signal && controls.find(item => item.dataset.value?.startsWith(signal)))))
    || (place.form && document.getElementById(place.form)?.querySelector('[type="submit"]:not(:disabled)'));
  const target = found || panel?.querySelector('h2') || main.querySelector('h1') || main;
  if (!found && target !== main) target.tabIndex = -1;
  target.focus({preventScroll:true});
}

function showDialog(title, text, body, formId = '', wide = false) {
  opener = placeOf(document.activeElement) ?? acting ?? opener;
  if (dialog.open) dialog.close();
  dialog.classList.toggle('wide',wide);
  dialog.innerHTML = '<header class="dialog-head"><div><h2 id="dialog-title">' + html(title) + '</h2>' +
    (text ? '<p>' + html(text) + '</p>' : '') + '</div><button type="button" class="round" data-action="close-dialog" aria-label="Close dialog">' +
    icon('close',17) + '</button></header><div class="dialog-body">' + (formId ? '<form id="' + formId + '">' + body + '</form>' : body) + '</div>';
  dialog.showModal();
}

// Leave nothing behind, such as a new API key. A dialog replaced by another is already open again by now.
dialog.addEventListener('close',() => {
  if (dialog.open) return;
  dialog.replaceChildren();
  keepPlace(opener);
});

function field(title, input, { full = false, hint = '' } = {}) {
  return '<label class="field' + (full ? ' full' : '') + '"><span>' + html(title) + '</span>' + input +
    (hint ? '<small>' + html(hint) + '</small>' : '') + '</label>';
}

function publicSourceFields() {
  return field('Public research URLs','<textarea name="urls" rows="3" maxlength="4000" placeholder="https://example.com/engineering"></textarea>',
    {full:true,hint:'Enter one public URL per line. Use pages you are authorized to access.'}) +
    button('Use suggested public URLs',{action:'suggest-public-urls',small:true});
}

function addResearchSourcesForm(campaignId, runId) {
  const campaign = state.campaigns.find(item => item.id === campaignId);
  if (!campaign) return;
  showDialog('Add research sources',campaign.name,
    field('Company domains','<textarea name="companies" rows="2" maxlength="4000" placeholder="company.com"></textarea>',
      {full:true,hint:'Enter a domain or paste an official company page below.'}) +
    publicSourceFields() +
    '<p class="form-error" id="source-error" role="alert"></p><div class="dialog-actions">' +
    button('Cancel',{action:'close-dialog'}) + (runId ? '' : button('Save sources',{type:'submit'})) +
    button(runId ? 'Save sources and retry' : 'Save and run again',{type:'submit',name:'then',value:runId ? 'retry' : 'run',style:'primary'}) + '</div>','research-sources-form');
  dialog.querySelector('form').dataset.campaignId = campaignId;
  if (runId) dialog.querySelector('form').dataset.runId = runId;
}

/** From one account: its campaign takes the new page, then runs again. */
function addSource(accountId) {
  const account = findAccount(accountId) ?? state.accounts.find(item => item.id === accountId);
  if (!account) return;
  if (account.mode === 'demo') {
    showDialog('Sample companies have fixed pages',account.name,'<p>This company is fictional, so there are no real pages to add. In a live campaign, Add a source takes a link to a launch, a job post or an engineering note, and the research runs again with it.</p><div class="dialog-actions">' +
      button('Close',{action:'close-dialog'}) + anchor('New campaign',path('campaigns','new'),'plus','primary') + '</div>');
    return;
  }
  const latest = state.runs.find(run => run.campaign_id === account.campaign_id);
  addResearchSourcesForm(account.campaign_id,['failed','partial','cancelled'].includes(latest?.status) ? latest.id : '');
}

const findAccount = id => [state.account,...state.details,...state.review].find(item => item?.id === id);

function exportDialog() {
  const file = (...link) => anchor(...link).replace('<a ','<a download ');  // Safari's engine may ignore a plain link to a file.
  showDialog('Export ' + currentWorkspace(state).name,'Nothing is sent. These files download to your computer.','<div class="export-list">' +
    file('Export approved CSV','/api/export?approved_only=true&format=csv','download','primary') +
    file('Export for a sequencer','/api/export?format=sequencer','download') +
    file('Export approved JSON','/api/export?approved_only=true&format=json','download') +
    file('Export all JSON','/api/export?approved_only=false&format=json','download') +
    '</div><p class="fine muted">The sequencer file has one row per account with its approved email, follow-up and LinkedIn text. It is addressed to the person you chose on each account, and “Hi team” becomes their first name. Where you chose nobody, the name and email are empty: SignalOps never guesses them.</p>');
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

/** Who is signed in, and what they may do. False when there is no workspace to show. */
async function fetchSession() {
  state.session = await api('/api/session');
  if (state.session.accounts && !state.session.user && !state.session.hosted) return api('/api/workspaces');  // Leaves for the sign-in page.
  await fetchWorkspaces();
  return state.workspaces.length > 0;
}

async function fetchBase() {
  if (!await fetchSession()) return;
  setReadOnly(isViewer(state));
  setCustomer(Boolean(companyOf(state)));
  if (state.session.user) [state.members,state.feedback] = await Promise.all([api(workspaceUrl('/members')),api('/api/feedback')]);
  const [accounts,campaigns,runs,settings,metrics,publicMode,watches,alerts,review] = await Promise.all([
    api('/api/accounts'), api('/api/campaigns'), api('/api/runs'), api('/api/settings'), api('/api/metrics').catch(() => null),
    api('/api/public').catch(() => ({ enabled: false })), api('/api/watches').catch(() => []), api('/api/alerts').catch(() => []), api('/api/review').catch(() => [])
  ]);
  state.watches = watches;
  state.review = review;
  state.alerts = alerts;
  state.public = publicMode;
  state.accounts = accounts;
  state.campaigns = campaigns;
  state.runs = runs;
  state.settings = settings;
  setSignalTypes(settings.signal_types);
  state.metrics = metrics;
}

const workspaceUrl = part => '/api/workspaces/' + encodeURIComponent(state.workspace) + part;

const retentionFor = days => api(workspaceUrl('/retention?days=' + encodeURIComponent(days)));

async function saveRetention(days) {
  await api(workspaceUrl('/retention'),{method:'PUT',body:{keep_days:days}});
  await fetchBase();
  render();
  notify(days ? 'Saved. Unused campaigns are deleted after ' + days + ' days.' : 'Saved. Campaigns are kept.');
}

/** Say what a choice would delete, before it is saved. */
async function showRetention(select) {
  const target = document.getElementById('retention-preview');
  const days = select.value;
  target.textContent = '';
  if (!days) return;
  try {
    const found = await retentionFor(days);
    if (target.isConnected && select.value === days) target.innerHTML = retentionPreview(found);
  } catch(error) {
    if (target.isConnected) target.textContent = error.message;
  }
}

const AUDIT_PAGE = 50;
async function auditEvents(before = '') {
  const found = await api('/api/audit?limit=' + AUDIT_PAGE + (state.audit.area ? '&area=' + state.audit.area : '') + (before ? '&before=' + before : ''));
  return { events: found, more: found.length === AUDIT_PAGE };
}

async function refreshPage() {
  const token = ++navigationVersion;
  if (state.session?.user && !state.workspaces.length) { showNoWorkspace(); return; }
  try {
    const current = route();
    if (state.session?.user && ['account','outreach','review','overview'].includes(current.page)) state.feedback = await api('/api/feedback');
    if (token !== navigationVersion) return;
    if (current.page === 'account' || current.page === 'outreach') {
      const id = current.id || [...state.accounts].sort((a,b) => (b.score ?? -1) - (a.score ?? -1)).find(account => account.outreach_status && account.outreach_status !== 'pending')?.id || state.accounts[0]?.id;
      const detail = id ? await api('/api/accounts/' + encodeURIComponent(id)) : null;
      const syncs = detail && state.settings.crm?.configured
        ? await api('/api/crm/syncs?account_id=' + encodeURIComponent(detail.id)).catch(() => []) : [];
      const [verdicts,contacts] = detail && current.page === 'account' ? await Promise.all([api(accountUrl(detail.id) + '/verdicts'),api(accountUrl(detail.id) + '/contacts').catch(() => null)]) : [[],null];
      const outcomes = detail ? await api(accountUrl(detail.id) + '/outcomes') : [];
      if (token !== navigationVersion) return;
      Object.assign(state,{ verdicts, contacts, outcomes });
      state.account = detail;
      state.crmSyncs = syncs;
    } else if (current.page === 'review') {
      const queue = await api('/api/review');
      if (token !== navigationVersion) return;
      state.review = queue;
    } else if (current.page === 'results') {
      if (!state.campaigns.some(item => item.id === state.resultsCampaign)) state.resultsCampaign = '';  // Deleted, or of another workspace.
      const found = await api('/api/results' + (state.resultsCampaign ? '?campaign_id=' + encodeURIComponent(state.resultsCampaign) : ''));
      // With nothing recorded, the page links to an account that has a message to record.
      const approved = found.approved && !found.sent ? state.accounts.filter(item => item.outreach_status === 'approved').slice(0,20) : [];
      const details = await Promise.all(approved.map(item => api(accountUrl(item.id)).catch(() => null)));
      if (token !== navigationVersion) return;
      Object.assign(state,{ results:found, details:details.filter(Boolean) });
    } else if (current.page === 'team' && isOwner(state) && state.session.user) {
      const [members,invitations,keys] = await Promise.all(['/members','/invitations','/keys'].map(part => api(workspaceUrl(part))));
      if (token !== navigationVersion) return;
      Object.assign(state,{ members, invitations, keys });
    } else if (current.page === 'audit') {
      const found = await auditEvents();
      if (token !== navigationVersion) return;
      Object.assign(state.audit,found);
    } else if (current.page === 'me') {
      const [sessions,digest] = await Promise.all([api('/api/me/sessions'),api('/api/me/digest')]);
      if (token !== navigationVersion) return;
      Object.assign(state,{ sessions, digest });
    } else if (current.page === 'companies') {
      const found = await api('/api/operator/companies' + (current.id ? '/' + encodeURIComponent(current.id) : '')).catch(error => { if (current.id) return null; throw error; });
      const [service,health] = current.id ? [state.service,state.health] : await Promise.all([api('/api/operator/service'),api('/api/operator/health')]);
      if (token !== navigationVersion) return;
      Object.assign(state,{ service, health });
      if (current.id) state.companyDetail = found; else state.companies = found;
    } else if (current.page === 'agents') {
      const known = current.id && current.id !== 'new';
      const [first,second] = await Promise.all(current.id === 'new' ? [api('/api/scouts/templates')]
        : known ? [api('/api/agents/' + encodeURIComponent(current.id)).catch(() => null)] : [api('/api/agents'),api('/api/sources')]);
      if (token !== navigationVersion) return;
      if (known) state.agent = first;
      else if (current.id) state.templates = first;
      else [state.agents,state.sources] = [first,second];
    } else if (current.page === 'settings') {
      const [sso,doNotContact,writingRules,registration] = await Promise.all([companyOf(state) && isOwner(state) ? api(workspaceUrl('/sso')) : state.sso,keepsList(state) ? api('/api/do-not-contact') : null,api('/api/writing-rules'),companyOf(state) ? api(workspaceUrl('/company')).catch(() => null) : null]);
      if (token !== navigationVersion) return;
      Object.assign(state,{ sso, doNotContact, writingRules, registration });
    } else if (current.page === 'campaigns') {
      const [metrics,agents] = await Promise.all([campaignMetrics(),api('/api/agents')]);
      if (token !== navigationVersion) return;
      Object.assign(state,{ campaignMetrics:metrics, agents });
    } else if (current.page === 'monitoring' || current.page === 'overview') {
      const changes = current.page === 'overview' ? state.alerts.filter(item => !item.read).slice(0,3) : state.alerts;
      const ids = [...new Set(changes.map(item => item.account_id))].slice(0,20);
      const details = await Promise.all(ids.map(id => api('/api/accounts/' + encodeURIComponent(id)).catch(() => null)));
      if (token !== navigationVersion) return;
      state.details = details.filter(Boolean);
    } else if (current.page === 'signals') {
      const details = await Promise.all(state.accounts.map(account => api('/api/accounts/' + encodeURIComponent(account.id))));
      if (token !== navigationVersion) return;
      state.details = details;
    }
    if (token === navigationVersion) render(current);
  } catch (error) {
    if (token === navigationVersion) showFailure(error);
  }
}

/** Results for each campaign, as the server counts them. */
async function campaignMetrics() {
  const entries = await Promise.all(state.campaigns.map(async campaign =>
    [campaign.id,await api('/api/metrics?campaign_id=' + encodeURIComponent(campaign.id)).catch(() => null)]));
  return Object.fromEntries(entries);
}

let navigationVersion = 0;
function render(current = route(), { preserve = false } = {}) {
  if (!preserve) renderShell(current.page,state.account);
  const openSteps = preserve ? [...main.querySelectorAll('[data-run-step][open]')].map(item => item.dataset.runStep) : [];
  const focused = preserve ? document.activeElement?.closest('[data-run-step]')?.dataset.runStep : '';
  const view = () => {
    switch (current.page) {
      case 'account': return state.account ? accountPage(state,state.account) : empty('Account not found','Choose one from the account list.',anchor('All accounts',path('accounts')));
      case 'agents': return current.id === 'new' ? scoutPage(state) : current.id ? agentPage(state,current.query) : agentsPage(state);
      case 'company': return companyPage(state);
      case 'campaigns': return current.id === 'new' && setupStep(state) ? setupPage(state) : current.id === 'new' ? newCampaignPage(state,current.query) : campaignsPage(state);
      case 'accounts': return accountsPage(state);
      case 'signals': return signalsPage(state);
      case 'monitoring': return monitoringPage(state);
      case 'review': return reviewPage(state);
      case 'results': return resultsPage(state);
      case 'outreach': return studioPage(state,state.account);
      case 'activity': return activityPage(state);
      case 'settings': return settingsPage(state) + companyDetailsPanel(state) + leavingPanels(state);
      case 'team': return teamPage(state);
      case 'audit': return auditPage(state);
      case 'me': return accountSettingsPage(state);
      case 'companies': return current.id ? companyDetailPage(state) : companiesPage(state);
      default: return setupStep(state) ? setupPage(state) : overview(state);
    }
  };
  main.innerHTML = (current.page === 'overview' ? closingNote(state) + viewerNote(state) + tourOffer(state) : '') + view();
  main.setAttribute('aria-busy','false');
  tour.draw();
  for (const details of main.querySelectorAll('[data-run-step]')) {
    if (openSteps.includes(details.dataset.runStep)) details.open = true;
    if (details.dataset.runStep === focused) details.querySelector('summary')?.focus();
  }
}

function showNoWorkspace() {
  setReadOnly(false);
  sidebar.innerHTML = header.innerHTML = sectionLinks.innerHTML = '';
  main.innerHTML = noWorkspacePage(state);
  main.setAttribute('aria-busy','false');
}

function showFailure(error) {
  main.innerHTML = '<section class="first-run"><h1>SignalOps is unavailable</h1><p role="alert">' + html(error.message) + '</p><div>' + button('Try again',{action:'refresh',style:'primary'}) + '</div></section>';
  main.setAttribute('aria-busy','false');
  tour.draw();
}

async function reload() {
  try {
    await fetchBase();
    if (tour.start()) setRouteOptions();
    await refreshPage();
    tour.show();
  } catch(error) {
    showFailure(error);
  }
}

async function mutation(callback, trigger, errorTarget) {
  if (state.busy) return;
  state.busy = true;
  const place = trigger && dialog.contains(trigger) ? opener : placeOf(trigger);
  acting = place;
  if (trigger) trigger.disabled = true;
  if (errorTarget) errorTarget.textContent = '';
  try {
    await callback();
  } catch(error) {
    if (errorTarget?.isConnected) errorTarget.textContent = error.message;
    else notify(error.message,'error');
  } finally {
    state.busy = false;
    acting = null;
    if (trigger?.isConnected) {
      trigger.disabled = false;
      if (document.activeElement === document.body && (!dialog.open || dialog.contains(trigger))) trigger.focus({preventScroll:true});
    }
    keepPlace(place);
  }
}

function studioTab(value, focus = true) {
  state.studioTab = value;
  render(route(),{preserve:true});
  if (focus) document.getElementById('studio-tab-' + value)?.focus();
}

const studioDraft = () => state.account?.drafts.find(draft => draft.channel === state.studioTab);
const savedParts = draft => partsOf(draft.body,draft.review?.lines);

/** Change the unsaved copy of the draft on screen. A copy that matches the saved text is dropped. */
function editDraft(change) {
  const draft = studioDraft();
  if (!draft) return;
  const next = change(state.edits.get(draft.id) ?? savedParts(draft));
  if (bodyOf(next) === draft.body && next.parts.every(part => part.text)) state.edits.delete(draft.id);
  else state.edits.set(draft.id,next);
}

function focusLine(index, at = null) {
  const line = main.querySelector('[data-line="' + index + '"]');
  if (!line) return;
  line.focus();
  const text = line.querySelector('mark')?.firstChild ?? line;
  const range = document.createRange();
  range.setStart(text,Math.min(at ?? Infinity,text.nodeType === Node.TEXT_NODE ? text.length : text.childNodes.length));
  getSelection().removeAllRanges();
  getSelection().addRange(range);
}

function changeLines(change, focus = null) {
  editDraft(change);
  render(route(),{preserve:true});
  if (focus !== null) focusLine(focus);
}

function addLine(index) {
  changeLines(edit => ({ ...edit, parts:edit.parts.toSpliced(index,0,{ before:index ? '\n\n' : '', text:'', line:null }) }),index);
}

/** Save a draft's text. The server checks every line again. */
async function saveBody(id, body) {
  await api(draftUrl(id),{method:'PATCH',body:{body}});
  state.edits.delete(id);
  await fetchBase();
  await refreshPage();
}

function reviewDraft(id) {
  return state.review.flatMap(account => account.drafts.map(draft => ({ account, draft }))).find(item => item.draft.id === id);
}

function openReview(id) {
  state.reviewId = id;
  if (route().page === 'review') { render(route(),{preserve:true}); focusReview(); }
  else navigate('review');
}

const firstStop = account => needsSource(account) ? account.id : account.drafts[0].id;

async function startRun(campaignId) {
  const from = location.hash;
  await post('/api/campaigns/' + encodeURIComponent(campaignId) + '/run');
  await fetchBase();
  if (location.hash === from) navigate('campaigns');
  else await refreshPage();  // They have moved on, so leave them where they are.
  notify('Campaign run started.');
}

const splitList = raw => String(raw ?? '').split(/[\n,]/).map(item => item.trim()).filter(Boolean);
/** A pasted page link is a page to read. Anything else names a company. */
function splitTargets(raw) {
  const entries = splitList(raw);
  const urls = entries.filter(item => /^https?:\/\/[^/]+\/./i.test(item));
  return { urls, companies:entries.filter(item => !urls.includes(item)) };
}
const splitUrls = raw => String(raw ?? '').split(/\r?\n/).map(url => url.trim()).filter(Boolean);
const post = (url,body) => api(url,{method:'POST',body});
const accountUrl = id => '/api/accounts/' + encodeURIComponent(id);
const scoutUrl = id => '/api/scouts/' + encodeURIComponent(id);
const draftUrl = id => '/api/drafts/' + encodeURIComponent(id);

async function runAction(action, value, trigger) {
  switch (action) {
    case 'tour-next': case 'tour-back': case 'tour-return': case 'tour-end': tour.act(action); return;
    case 'toggle-menu': trigger.setAttribute('aria-expanded',sidebar.classList.toggle('open')); return;
    case 'refresh': await reload(); return;
    case 'campaign-for': location.hash = '#campaigns/new?seller=' + encodeURIComponent(value); return;
    case 'own-sample':
      if (state.campaigns.some(item => item.mode === 'demo' && !item.is_sample)) { navigate('review'); return; }
      await startRun((await post('/api/campaigns',{ name:'My sample companies', mode:'demo', account_limit:6 })).id);
      return;
    case 'try-sample': {
      const sample = state.campaigns.find(item => item.is_sample && !state.public?.enabled) ?? state.campaigns.find(item => item.mode === 'demo' && !item.is_sample)
        ?? await post('/api/campaigns',{ name:'Sample companies', mode:'demo', account_limit:6 });
      await startRun(sample.id);
      return;
    }
    case 'agent-template': fillScout(document.getElementById('scout-form'),state.templates[value]); document.getElementById('scout-trial').replaceChildren(); document.getElementById('scout-name').focus(); return;
    case 'pause-agent': {
      const paused = !state.agent.scout.enabled;
      await api(scoutUrl(value),{method:'PATCH',body:{enabled:paused}});
      await refreshPage();
      notify(paused ? 'Agent resumed. It works from the next run.' : 'Agent paused. It is left out from the next run.');
      return;
    }
    case 'delete-agent':
      actionDialog('Delete ' + state.agent.name + '?','It leaves every campaign. Signals it already found stay until those campaigns run again.','Delete agent','confirm-delete-agent',value);
      return;
    case 'confirm-delete-agent':
      dialog.close();
      await api(scoutUrl(value),{method:'DELETE'});
      await fetchBase();
      navigate('agents');
      notify('Agent deleted.');
      return;
    case 'choose-agents': {
      const campaign = state.campaigns.find(item => item.id === value);
      if (!campaign) return;
      showDialog('Agents for ' + campaign.name,'Choose up to 5. The change applies from the next run.',chooseAgentsForm(state,campaign),'campaign-agents-form');
      dialog.querySelector('form').dataset.campaignId = value;
      return;
    }
    case 'judge-signal': {
      const [accountId,signalId,verdict] = value.split('~');
      const verdicts = await api(accountUrl(accountId) + '/signals/' + encodeURIComponent(signalId) + '/verdict',{method:'PUT',body:{verdict:verdict || null}});
      if (state.account?.id !== accountId) return;
      state.verdicts = verdicts;
      render(route(),{preserve:true});
      notify(verdict ? 'Marked ' + verdict + '.' : 'Mark taken back. It applies from the next run.');
      return;
    }
    case 'record-outcome': {
      const [draftId,kind,version] = value.split('~');
      const saved = await api(draftUrl(draftId) + '/outcome',{method:'PUT',body:{kind,version:Number(version)}});
      if (state.account?.id !== saved.account_id) return;
      state.outcomes = [...state.outcomes.filter(item => item.draft_id !== draftId),saved];
      if (['account','outreach'].includes(route().page)) render(route(),{preserve:true});  // They may have moved on.
      notify('Recorded: ' + trigger.textContent + '.');
      return;
    }
    case 'clear-outcome':
      await api(draftUrl(value) + '/outcome',{method:'DELETE'});
      state.outcomes = state.outcomes.filter(item => item.draft_id !== value);
      if (['account','outreach'].includes(route().page)) render(route(),{preserve:true});
      notify('Cleared. It no longer counts in Results.');
      return;
    case 'find-again':
      actionDialog('Search Hunter again?','This account was already searched. Another search can use up to 5 of your Hunter credits.','Search again','confirm-find-again',value);
      return;
    case 'find-contacts':
    case 'confirm-find-again': {
      if (dialog.open) dialog.close();
      let found;
      try {
        found = await post(accountUrl(value) + '/contacts/find',{again:action === 'confirm-find-again'});
      } catch(error) {  // Someone else may have searched since this page loaded, so show what they found and offer to search again.
        const latest = await api(accountUrl(value) + '/contacts').catch(() => null);
        if (latest) showContacts(value,latest);
        throw error;
      }
      showContacts(value,found);
      notify(found.contacts.length ? 'Found ' + found.contacts.length + (found.contacts.length === 1 ? ' person.' : ' people.') : found.reason || 'Nobody was found for these roles.');
      return;
    }
    case 'choose-contact':
    case 'unchoose-contact': {
      await post('/api/contacts/' + encodeURIComponent(value) + '/choose',{chosen:action === 'choose-contact'});
      await refreshPage();
      notify(action === 'choose-contact' ? 'Chosen. The sequencer export will be addressed to them.' : 'Choice undone.');
      return;
    }
    case 'remove-contact':
      await removeContact(...value.split('~'),false);
      return;
    case 'never-contact':
      actionDialog('Never contact this person?','They are removed, and their address goes on this workspace’s do-not-contact list. An owner or member can take it off in Settings.','Do not contact','confirm-never-contact',value);
      return;
    case 'confirm-never-contact':
      dialog.close();
      await removeContact(...value.split('~'),true);
      return;
    case 'allow-contact':
      await api('/api/do-not-contact',{method:'DELETE',body:{value}});
      await refreshPage();
      notify('Taken off the list.');
      return;
    case 'add-source': addSource(value); return;
    case 'edit-profile': {
      const profile = (state.settings.sellers ?? []).find(item => item.id === value);
      if (!profile) return;
      showDialog('Edit profile','Correct what the website draft got wrong. Searches are rebuilt from the signals you choose.',
        profileEditForm(profile) + '<div class="dialog-actions">' + button('Cancel',{action:'close-dialog'}) +
        button('Save profile',{type:'submit',style:'primary'}) + '</div>','profile-edit-form',true);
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
    case 'add-research-sources': addResearchSourcesForm(...value.split('~')); return;
    case 'suggest-public-urls': {
      const fields = trigger.closest('form').elements;
      const urls = fields.urls ?? fields.companies;
      urls.value = [...new Set([...splitUrls(urls.value), ...liveStarterUrls])].join('\n');
      urls.focus();
      return;
    }
    case 'close-dialog': dialog.close(); return;
    case 'export': exportDialog(); return;
    case 'workspaces':
      await fetchWorkspaces();
      showDialog('Clients','Each client has its own workspace, with its own campaigns, profiles, watches and approvals.',workspacesDialog(state));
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
    case 'withdraw-invitation':
      await api(workspaceUrl('/invitations/' + encodeURIComponent(value)),{method:'DELETE'});
      await refreshPage();
      notify('Invitation withdrawn.');
      return;
    case 'remove-member': {
      const found = state.members.find(item => item.user_id === value);
      if (!found) return;
      const me = value === state.session.user.id;
      actionDialog(me ? 'Leave ' + currentWorkspace(state).name + '?' : 'Remove ' + (found.name || found.email) + '?',
        me ? 'You lose access at once. An owner can invite you again.' : 'They lose access to ' + currentWorkspace(state).name + ' at once. Their work stays.',me ? 'Leave workspace' : 'Remove person','confirm-remove-member',value);
      return;
    }
    case 'confirm-remove-member':
      dialog.close();
      await api(workspaceUrl('/members/' + encodeURIComponent(value)),{method:'DELETE'});
      await fetchBase();
      await refreshPage();
      if (value !== state.session.user.id) notify('Removed from the workspace.');
      return;
    case 'revoke-key': {
      const found = state.keys.find(item => item.id === value);
      if (found) actionDialog('Revoke ' + found.name + '?','Anything that uses this key stops working at once.','Revoke key','confirm-revoke-key',value);
      return;
    }
    case 'confirm-revoke-key':
      dialog.close();
      await api(workspaceUrl('/keys/' + encodeURIComponent(value)),{method:'DELETE'});
      await refreshPage();
      notify('Key revoked.');
      return;
    case 'copy-key':
      try {
        await navigator.clipboard.writeText(document.getElementById('new-key').value);
        notify('Key copied.');
      } catch {
        document.getElementById('new-key').select();
      }
      return;
    case 'more-audit': {
      const found = await auditEvents(state.audit.events.at(-1).id);
      state.audit = { ...state.audit, events: [...state.audit.events,...found.events], more: found.more };
      render(route(),{preserve:true});
      return;
    }
    case 'accept-invitation': {
      const joined = await post('/api/invitations/' + encodeURIComponent(value) + '/accept');
      await switchWorkspace(joined.id);
      return;
    }
    case 'copy-redirect':
      await navigator.clipboard.writeText(value);
      notify('Redirect address copied.');
      break;
    case 'copy-record':
      await navigator.clipboard.writeText(value);
      notify('Copied.');
      break;
    case 'check-domain':
      try {
        await saveDomain('POST','/' + encodeURIComponent(value) + '/check',undefined,value + ' is approved for single sign-on.');
      } catch(error) {
        const place = [...document.querySelectorAll('[data-domain]')].find(item => item.dataset.domain === value);
        if (!place) throw error;
        place.querySelector('.form-error').textContent = error.message;
      }
      break;
    case 'cancel-domain':
      await saveDomain('DELETE','/' + encodeURIComponent(value),undefined,'Cancelled. You can delete the DNS record.');
      break;
    case 'require-sso':
      await changeSso({required:value === 'yes'},value === 'yes' ? 'Single sign-on is now required.' : 'Emailed links work again.');
      break;
    case 'remove-sso':
      await saveSso('DELETE',undefined,'Single sign-on is off.');
      break;
    case 'remove-domain':
      state.companyDetail = await api('/api/operator/companies/' + encodeURIComponent(state.companyDetail.id) + '/domains/' + encodeURIComponent(value),{method:'DELETE'});
      render(route(),{preserve:true});
      notify('Removed ' + value + '. Everyone signed in there is signed out.');
      break;
    case 'allow-links':
      state.companyDetail = await post('/api/operator/companies/' + encodeURIComponent(value) + '/allow-links');
      render(route(),{preserve:true});
      notify('Emailed links work again.');
      break;
    case 'suspend-company':
      showDialog('Suspend ' + (state.companyDetail?.name ?? 'this company') + '?','Its people, API keys and scheduled checks stop at once, and research that is waiting is cancelled. Nothing is deleted, and you can undo this.',
        '<div class="dialog-actions">' + button('Cancel',{action:'close-dialog'}) + button('Suspend',{action:'confirm-suspend-company',value,style:'danger'}) + '</div>');
      return;
    case 'confirm-suspend-company':
    case 'reactivate-company':
      if (dialog.open) dialog.close();
      await changeCompany(value,{status:action === 'reactivate-company' ? 'active' : 'suspended'},action === 'reactivate-company' ? 'Company reactivated.' : 'Company suspended.');
      return;
    case 'close-company':
      showDialog('Close ' + state.registration.company + '?','You have seven days to change your mind.',closeCompanyForm(state),'close-company-form');
      return;
    case 'keep-company':
      await api(workspaceUrl('/company/close'),{method:'DELETE'});
      await fetchBase();
      await refreshPage();
      notify('Your company stays.');
      return;
    case 'operator-close':
      showDialog('Close ' + (state.companyDetail?.name ?? 'this company') + '?','In seven days everything in it is deleted, with the accounts of people who are in no other workspace. Its owners get an email now.',
        '<div class="dialog-actions">' + button('Cancel',{action:'close-dialog'}) + button('Close in seven days',{action:'confirm-operator-close',value,style:'danger'}) + '</div>');
      return;
    case 'confirm-operator-close':
    case 'operator-keep':
      if (dialog.open) dialog.close();
      state.companyDetail = await api('/api/operator/companies/' + encodeURIComponent(value) + '/close',{method:action === 'operator-keep' ? 'DELETE' : 'POST'});
      render(route(),{preserve:true});
      notify(action === 'operator-keep' ? 'The company stays.' : 'Closing scheduled. Its owners get an email.');
      return;
    case 'resolve-feedback':
      await post('/api/feedback/' + encodeURIComponent(value) + '/resolve');
      state.feedback = await api('/api/feedback');
      render(route(),{preserve:true});
      notify('Request resolved.');
      return;
    case 'end-sessions':
      await post('/api/me/sessions/end-others');
      await refreshPage();
      notify('Signed out everywhere else.');
      return;
    case 'set-digest':
      state.digest = await api('/api/me/digest',{method:'PUT',body:{weekly:value === 'on'}});
      render(route(),{preserve:true});
      notify(value === 'on' ? 'Weekly email turned on.' : 'Weekly email turned off.');
      return;
    case 'confirm-retention':
      dialog.close();
      await saveRetention(Number(value));
      return;
    case 'sign-out':
      await post('/api/auth/signout');
      location.replace('/signin');
      return;
    case 'delete-account':
      showDialog('Delete your account?','This cannot be undone.',deleteAccountForm(),'delete-account-form');
      return;
    case 'studio-tab': studioTab(value); return;
    case 'show-evidence': {
      const [accountId,evidenceId] = value.split('~');
      const account = findAccount(accountId);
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
        button('Start watching',{type:'submit',style:'primary'}) + '</div>','watch-form');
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
      await startRun(value);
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
      const body = { webhook: { webhook_url: '', webhook_secret: '' }, secret: { webhook_secret: '' }, hubspot: { hubspot_token: '' }, hunter: { hunter_key: '' } }[value];
      if (!body) return;
      await api('/api/workspaces/' + encodeURIComponent(state.workspace) + '/integrations',{method:'PUT',body});
      await fetchBase();
      render();
      notify({ webhook: 'Webhook removed.', secret: 'Signing secret removed.', hubspot: 'HubSpot token removed.', hunter: 'Hunter key removed.' }[value]);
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
    case 'copy-draft': {
      const draft = studioDraft();
      if (!draft) return;
      try {
        await navigator.clipboard.writeText(state.edits.has(draft.id) ? bodyOf(state.edits.get(draft.id)) : draft.body);
        notify('Draft copied.');
      } catch {
        notify('The browser blocked copying. Select the text and copy it with your keyboard.','error');
      }
      return;
    }
    case 'add-line': addLine((state.edits.get(studioDraft().id) ?? savedParts(studioDraft())).parts.length); return;
    case 'remove-line': changeLines(edit => withoutPart(edit,Number(value))); return;
    case 'cite-source': showDialog('Cite a source','The stored words replace the line. Reword them to fit, then save: the checker looks for the match.',citeDialog(state.account,value),'',true); return;
    case 'use-quote': {
      const [index,id] = value.split('~');
      const record = state.account.evidence.find(item => String(item.id) === id);
      if (!record) return;
      dialog.close();
      changeLines(edit => ({ ...edit, parts:edit.parts.with(Number(index),{ ...edit.parts[index], text:record.excerpt.replace(/\s+/g,' ').trim() }) }),Number(index));
      return;
    }
    case 'discard-edits':
      state.edits.delete(value);
      render(route(),{preserve:true});
      return;
    case 'save-draft': {
      const error = document.getElementById('draft-error');
      try {
        await saveBody(value,bodyOf(state.edits.get(value)));
        notify('Draft saved and checked.');
      } catch(problem) {
        error.textContent = problem.message;
      }
      return;
    }
    case 'regenerate-draft':
      actionDialog('Write this draft again?','The new draft replaces the current text and needs a new review.','Write it again','confirm-regenerate',value);
      return;
    case 'confirm-regenerate':
      await post(draftUrl(value) + '/regenerate');
      state.edits.delete(value);
      dialog.close();
      await refreshPage();
      notify('Draft written again.');
      return;
    case 'sync-crm':
      await post(draftUrl(value) + '/crm');
      await refreshPage();
      notify('Added to HubSpot.');
      return;
    case 'review-back': moveReview(-1); return;
    case 'review-skip': moveReview(1); return;
    case 'review-open': openReview(value); return;
    case 'review-account': {
      const found = state.review.find(account => account.id === value);
      if (found) openReview(firstStop(found));
      return;
    }
    case 'review-campaign': {
      const first = state.review.find(account => account.campaign_id === value && !needsSource(account)) ?? state.review.find(account => account.campaign_id === value);
      openReview(first ? firstStop(first) : '');
      return;
    }
    case 'review-remove-line': {
      const [id,index] = value.split('~');
      const found = reviewDraft(id);
      if (!found) return;
      const before = found.draft.body;
      state.reviewId = id;
      await saveBody(id,bodyOf(withoutPart(savedParts(found.draft),Number(index))));
      focusReview();
      notify('Line removed.','success',async () => { state.reviewId = id; await saveBody(id,before); });
      return;
    }
    case 'undo': {
      const back = undo;
      undo = null;
      trigger.closest('.toast')?.remove();
      await back?.();
      return;
    }
    case 'undo-approval': await undoApproval(value); return;
    case 'review-approve':
    case 'approve-draft': {
      if (state.edits.has(value)) throw new Error('Save your edits before approving.');
      const draft = route().page === 'review' ? reviewDraft(value)?.draft : studioDraft();
      const missing = unsourced(draft?.review);
      if (!missing.length) { await approveDraft(value); return; }
      const one = missing.length === 1;
      showDialog(one ? 'Approve a line with no source?' : 'Approve ' + missing.length + ' lines with no source?','',
        '<ul class="unsourced-lines">' + missing.map(line => '<li>' + chip('unsupported') + '<p class="line-text"><mark class="mark-no">' + html(line.text) + '</mark></p></li>').join('') + '</ul>' +
        '<p>SignalOps found nothing that backs ' + (one ? 'this line. Keep it only if you know it is true.' : 'these lines. Keep them only if you know they are true.') + ' The approval will record that you confirmed ' + (one ? 'it' : 'them') + '.</p>' +
        '<label class="confirm"><input type="checkbox" id="confirm-unsourced"> ' + (one ? 'I checked this line and it is true' : 'I checked these lines and they are true') + '</label><div class="dialog-actions">' +
        button('Go back',{action:'close-dialog'}) + button('Approve draft',{action:'approve-unsourced',value,style:'primary',disabled:true}) + '</div>');
      return;
    }
    case 'approve-unsourced':
      dialog.close();
      await approveDraft(value,true);
      return;
  }
}

function showContacts(accountId, contacts) {
  if (state.account?.id !== accountId || route().page !== 'account') return;  // They moved on while Hunter was answering.
  state.contacts = contacts;
  render(route(),{preserve:true});
}

async function removeContact(id, accountId, never) {
  await api('/api/contacts/' + encodeURIComponent(id) + (never ? '?never=true' : ''),{method:'DELETE'});
  showContacts(accountId,await api(accountUrl(accountId) + '/contacts'));
  notify(never ? 'Removed, and added to do not contact.' : 'Contact removed.');
}

async function approveDraft(id, acceptUnsourced = false) {
  const queued = route().page === 'review';
  if (queued) state.reviewIndex = currentReview(state).index;  // The next draft moves into this place.
  const draft = await post(draftUrl(id) + '/approve' + (acceptUnsourced ? '?accept_unsourced=true' : ''));
  const name = findAccount(draft.account_id)?.name ?? 'account';
  if (queued) state.reviewId = '';
  await fetchBase();
  await refreshPage();
  if (queued) focusReview();
  notify('Approved: ' + channelLabel(draft.channel) + ' to ' + name,'success',canUndo(state) ? () => undoApproval(id) : null);
}

async function saveSso(method, body, message) {
  state.sso = await api(workspaceUrl('/sso'),{method,body});
  render(route(),{preserve:true});
  notify(message);
}

async function saveDomain(method, path, body, message) {
  state.sso = await api(workspaceUrl('/domains' + path),{method,body});
  // The provider's form is beside it. A provider may show its secret only once, so what was typed there must stay.
  const typed = new FormData(document.getElementById('sso-form') ?? undefined);
  render(route(),{preserve:true});
  const form = document.getElementById('sso-form');
  if (form) for (const [name,value] of typed) form.elements[name].value = value;
  notify(message);
}

const changeSso = (body, message) => saveSso('PATCH',body,message);

async function changeCompany(id, change, message) {
  state.companyDetail = await api('/api/operator/companies/' + encodeURIComponent(id),{method:'PATCH',body:change});
  render(route(),{preserve:true});
  notify(message);
}

async function undoApproval(id) {
  await post(draftUrl(id) + '/unapprove');
  state.reviewId = id;
  await fetchBase();
  await refreshPage();
  if (route().page === 'review') focusReview();
  notify('Back in the review queue.');
}

function focusReview() {
  (document.getElementById('review-title') ?? main).focus();
}

function moveReview(step) {
  const { items, index } = currentReview(state);
  state.reviewIndex = Math.max(0,Math.min(items.length - 1,index + step));
  state.reviewId = items[state.reviewIndex]?.id ?? '';
  render(route(),{preserve:true});
  focusReview();
}

async function switchWorkspace(id, message = '') {
  selectWorkspace(id);
  state.edits.clear();
  state.filters = defaultFilters();
  state.signalFilters = { account: '', kind: '', sort: 'newest' };
  state.account = null;
  state.sso = null;
  state.details = [];
  state.review = [];
  state.reviewId = '';
  state.reviewIndex = 0;
  if (dialog.open) dialog.close();
  await fetchBase();
  navigate('overview');
  if (state.workspaces.length) notify(message || 'Opened ' + currentWorkspace(state).name + '.');
}

const readonlyActions = new Set(['tour-next','tour-back','tour-return','tour-end','agent-template','delete-agent','choose-agents','find-again','never-contact','suspend-company','close-company','operator-close','remove-member','revoke-key','copy-key','copy-redirect','delete-account','review-back','review-skip','review-open','review-account','review-campaign','workspaces','delete-workspace','campaign-for','edit-profile','delete-profile','add-source','add-research-sources',
  'suggest-public-urls','close-dialog','studio-tab','show-evidence','copy-draft','add-line','remove-line','cite-source','use-quote','discard-edits','toggle-menu','export','reset-demo','regenerate-draft']);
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
    header.querySelector('.menu-button')?.setAttribute('aria-expanded','false');
  }
});

document.addEventListener('keydown',event => {
  const line = event.target.closest?.('[data-line]');
  if (line && event.key === 'Enter' && !event.isComposing) {  // A line is one row, so Enter starts the next one.
    event.preventDefault();
    addLine(Number(line.dataset.line) + 1);
    return;
  }
  const current = event.target.closest?.('[role="tab"]');
  if (!current || !['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
  const candidates = [...current.closest('[role="tablist"]').querySelectorAll('[role="tab"]')];
  const index = candidates.indexOf(current);
  const selected = event.key === 'Home' ? 0 : event.key === 'End' ? candidates.length - 1 :
    (index + (event.key === 'ArrowRight' ? 1 : -1) + candidates.length) % candidates.length;
  event.preventDefault();
  studioTab(candidates[selected].dataset.value);
});

function updateAccountResults() {
  const target = document.getElementById('account-results');
  if (target) target.innerHTML = accountResults(state);
}

document.addEventListener('input',event => {
  const target = event.target;
  if (target.form?.id === 'feedback-form') state.feedbackText[target.form.dataset.draftId] = target.value;  // Kept if the page redraws.
  if (target.form?.id === 'scout-form') document.getElementById('scout-trial')?.replaceChildren();  // It was about the old words.
  if (target.id === 'account-search') {
    state.filters.search = target.value;
    updateAccountResults();
  }
  if (target.dataset?.line !== undefined) {
    const index = Number(target.dataset.line);
    const text = target.textContent.replace(/\s+/g,' ');
    const draft = studioDraft();
    const wasDirty = state.edits.has(draft.id);
    editDraft(edit => ({ ...edit, parts:edit.parts.with(index,{ ...edit.parts[index], text }) }));
    const dirty = state.edits.has(draft.id);
    if (wasDirty && !dirty) {  // Typed back to the saved words, so every label holds again.
      const at = getSelection().focusOffset;
      render(route(),{preserve:true});
      focusLine(index,at);
      return;
    }
    // Its label described the old words, so it goes until the line is checked again.
    target.querySelectorAll('mark').forEach(mark => mark.removeAttribute('class'));
    const row = target.closest('.line');
    if (!row.classList.contains('line-edited')) {
      row.className = 'line line-edited';
      row.querySelector('.line-label').innerHTML = chip('edited');
      row.querySelector('.line-backing').innerHTML = '<strong>Changed since the last check</strong><span>Save to label it again.</span>';
      target.setAttribute('aria-label','Line ' + (index + 1) + ', not checked');
    }
    const actions = document.getElementById('studio-actions');
    if (Boolean(actions.querySelector('[data-action="save-draft"]')) !== dirty) actions.innerHTML = studioActions(state,state.account,draft);
  }
});

document.addEventListener('change',event => {
  const target = event.target;
  switch (target.id) {
    case 'confirm-unsourced': dialog.querySelector('[data-action="approve-unsourced"]').disabled = !target.checked; break;
    case 'campaign-seller': document.getElementById('campaign-focus').innerHTML = productOptions(state,target.value); break;
    case 'campaign-csv': void importCompanies(target); break;
    case 'retention-days': void showRetention(target); break;
    case 'priority-filter': state.filters.priority = target.value; updateAccountResults(); break;
    case 'campaign-filter': state.filters.campaign = target.value; updateAccountResults(); break;
    case 'sort-filter': state.filters.sort = target.value; updateAccountResults(); break;
    case 'signal-account': case 'signal-kind': case 'signal-sort':
      state.signalFilters[target.id.slice(7)] = target.value;
      document.getElementById('signal-results').innerHTML = signalResults(state);
      break;
    case 'sso-role': void mutation(() => changeSso({role:target.value},'New people will join as ' + target.value + 's.')); break;
    case 'responsible-person': fillResponsible(target,state); break;
    case 'studio-account': navigate('outreach',target.value); break;
    case 'results-campaign': state.resultsCampaign = target.value; void refreshPage().then(() => document.getElementById('results-campaign')?.focus()); break;
    case 'audit-area': state.audit.area = target.value; void refreshPage().then(() => document.getElementById('audit-area')?.focus()); break;
  }
  if (target.name === 'agents') limitAgents(target.closest('.agent-checks'));
  if (target.dataset?.memberRole) void changeRole(target);
});

async function changeRole(select) {
  await mutation(async () => {
    try {
      await api(workspaceUrl('/members/' + encodeURIComponent(select.dataset.memberRole)),{method:'PATCH',body:{role:select.value}});
      notify('Role changed to ' + roleNames[select.value].toLowerCase() + '.');
    } finally {  // Show the saved role again if it was refused.
      await fetchBase();
      await refreshPage();
    }
  });
}

document.addEventListener('submit',event => {
  const form = event.target;
  if (form.id === 'invite-form') {
    event.preventDefault();
    void mutation(async () => {
      const invitation = await post(workspaceUrl('/invitations'),Object.fromEntries(new FormData(form)));
      await refreshPage();
      notify('Invitation sent to ' + invitation.email + '.');
    },event.submitter,document.getElementById('invite-error'));
  } else if (form.id === 'scout-form') {
    event.preventDefault();
    const scout = readScout(form);
    const { id } = form.dataset;
    const error = document.getElementById('scout-error');
    error.textContent = scoutProblem(scout);
    if (error.textContent) return;
    void mutation(async () => {
      if (event.submitter?.value === 'try') {
        const [trial,check] = await Promise.all([post('/api/scouts/try',scout),id ? post(scoutUrl(id) + '/check',scout) : null]);
        const target = document.getElementById('scout-trial');
        if (target) { target.innerHTML = (check ? markResult(check) : '') + trialResult(trial); target.scrollIntoView({block:'nearest'}); }
        return;
      }
      const saved = await api(id ? scoutUrl(id) : '/api/scouts',{method:id ? 'PUT' : 'POST',body:scout});
      navigate('agents',saved.id);
      notify(id ? 'Agent saved.' : 'Agent saved. Choose it on a campaign to put it to work.');
    },event.submitter,error);
  } else if (form.id === 'campaign-agents-form') {
    event.preventDefault();
    const { campaignId } = form.dataset;
    void mutation(async () => {
      await api('/api/campaigns/' + encodeURIComponent(campaignId) + '/agents',{method:'PUT',body:{agents:new FormData(form).getAll('agents')}});
      dialog.close();
      await fetchBase();
      await refreshPage();
      notify('Agents saved. They work from the next run.');
    },event.submitter,document.getElementById('campaign-agents-error'));
  } else if (form.id === 'suppress-form') {
    event.preventDefault();
    void mutation(async () => {
      const added = await post('/api/do-not-contact',{value:new FormData(form).get('value')});
      const known = state.doNotContact?.some(item => item.value === added.value);
      await refreshPage();
      notify(known ? added.value + ' was already on the list.' : 'Added to do not contact.');
    },event.submitter,document.getElementById('suppress-error'));
  } else if (form.id === 'writing-rules-form') {
    event.preventDefault();
    void mutation(async () => {
      const { held } = await api('/api/writing-rules',{method:'PUT',body:readWritingRules(form)});
      await fetchBase();
      await refreshPage();
      notify(savedRules(held));
    },event.submitter,document.getElementById('writing-rules-error'));
  } else if (form.id === 'company-details-form') {
    event.preventDefault();
    void mutation(async () => {
      await api(workspaceUrl('/company'),{method:'PUT',body:Object.fromEntries(new FormData(form))});
      await refreshPage();
      notify('Company details saved.');
    },event.submitter,document.getElementById('company-details-error'));
  } else if (form.id === 'feedback-form') {
    event.preventDefault();
    const id = form.dataset.draftId;
    const change = event.submitter?.value !== 'comment';
    void mutation(async () => {
      await post(draftUrl(id) + '/feedback',{body:new FormData(form).get('body'),change});
      delete state.feedbackText[id];
      await fetchBase();
      await refreshPage();
      notify(change ? 'Your team will see your request.' : 'Comment added.');
    },event.submitter,document.getElementById('feedback-error'));
  } else if (form.id === 'sso-form') {
    event.preventDefault();
    void mutation(() => saveSso('PUT',Object.fromEntries(new FormData(form)),'Single sign-on saved.'),event.submitter,document.getElementById('sso-error'));
  } else if (form.id === 'ask-domain-form') {
    event.preventDefault();
    void mutation(() => saveDomain('POST','',{domain:new FormData(form).get('domain')},'Now add the record to your DNS.'),event.submitter,document.getElementById('ask-domain-error'));
  } else if (form.id === 'domain-form') {
    event.preventDefault();
    void mutation(async () => {
      state.companyDetail = await post('/api/operator/companies/' + encodeURIComponent(form.dataset.company) + '/domains',{domain:new FormData(form).get('domain')});
      render(route(),{preserve:true});
      notify('Domain approved.');
    },event.submitter,document.getElementById('domain-error'));
  } else if (form.id === 'close-company-form') {
    event.preventDefault();
    void mutation(async () => {
      await post(workspaceUrl('/company/close'),Object.fromEntries(new FormData(form)));
      dialog.close();
      await fetchBase();
      await refreshPage();
      notify('Closing scheduled. Every owner gets an email.');
    },event.submitter,document.getElementById('close-company-error'));
  } else if (form.id === 'contract-form') {
    event.preventDefault();
    void mutation(async () => {
      state.companyDetail = await api('/api/operator/companies/' + encodeURIComponent(form.dataset.company) + '/contract',{method:'PUT',body:Object.fromEntries(new FormData(form))});
      render(route(),{preserve:true});
      notify('Contract saved.');
    },event.submitter,document.getElementById('contract-error'));
  } else if (form.id === 'company-limit-form') {
    event.preventDefault();
    void mutation(() => changeCompany(form.dataset.company,{run_limit:Number(new FormData(form).get('run_limit'))},'Limit saved.'),
      event.submitter,document.getElementById('company-limit-error'));
  } else if (form.id === 'product-form') {
    event.preventDefault();
    const product = readProduct(form);
    const error = document.getElementById('product-error');
    if (!product.categories.length) { error.textContent = 'Choose at least one signal for the agents to look for.'; return; }
    void mutation(async () => {
      const saved = await post('/api/sellers',product);
      await fetchBase();
      render();
      window.scrollTo(0,0);
      main.focus({preventScroll:true});
      notify('Saved ' + saved.products[0].name + '.');
    },event.submitter,error);
  } else if (form.id === 'targets-form') {
    event.preventDefault();
    const fields = new FormData(form);
    const { companies, urls } = splitTargets(fields.get('companies'));
    void mutation(async () => {
      const total = companies.length + urls.length;
      if (total > 12) throw new Error('Start with up to 12 companies. Remove ' + (total - 12) + '.');
      const campaign = await post('/api/campaigns',{ name:'First research for ' + form.dataset.name.slice(0,70), mode:'live', companies, urls, seller_profile:form.dataset.profile,
        account_limit:Math.max(1,Math.min(12,total || 6)), industry:String(fields.get('industry') || 'Any industry'), geography:String(fields.get('geography') || 'Any geography') });
      if (fields.get('weekly')) await api('/api/campaigns/' + encodeURIComponent(campaign.id) + '/watch',{method:'PUT',body:{interval_hours:168}});
      try { await startRun(campaign.id); } catch(error) {
        await fetchBase();
        navigate('campaigns');
        notify('Saved, but not started. ' + error.message,'error');
      }
    },event.submitter,document.getElementById('targets-error'));
  } else if (form.id === 'budget-form') {
    event.preventDefault();
    const value = new FormData(form).get('live_limit');
    void mutation(async () => {
      await api(workspaceUrl('/budget'),{method:'PUT',body:{live_limit:value === '' ? null : Number(value)}});
      await fetchBase();
      render();
      notify('Live run limit saved.');
    },event.submitter,document.getElementById('budget-error'));
  } else if (form.id === 'retention-form') {
    event.preventDefault();
    const days = Number(new FormData(form).get('keep_days')) || null;
    void mutation(async () => {
      const found = days && days !== currentWorkspace(state).keep_days ? await retentionFor(days) : null;
      if (found?.campaigns) showDialog('Delete unused campaigns?','',retentionDialog(found));
      else await saveRetention(days);
    },event.submitter,document.getElementById('retention-error'));
  } else if (form.id === 'key-form') {
    event.preventDefault();
    void mutation(async () => {
      const key = await post(workspaceUrl('/keys'),Object.fromEntries(new FormData(form)));
      await refreshPage();
      showDialog('Copy your key now','It is shown only this once.',newKeyDialog(key));
    },event.submitter,document.getElementById('key-error'));
  } else if (form.id === 'name-form') {
    event.preventDefault();
    void mutation(async () => {
      await api('/api/me',{method:'PATCH',body:{name:new FormData(form).get('name')}});
      await fetchBase();
      await refreshPage();
      notify('Name saved.');
    },event.submitter,document.getElementById('name-error'));
  } else if (form.id === 'delete-account-form') {
    event.preventDefault();
    void mutation(async () => {
      await api('/api/me',{method:'DELETE',body:{email:new FormData(form).get('email')}});
      location.replace('/signin');
    },event.submitter,document.getElementById('delete-account-error'));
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
    for (const key of ['webhook_url','webhook_secret','hubspot_token','hunter_key']) {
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
    const run = event.submitter?.value === 'run';
    void mutation(async () => {
      await post('/api/campaigns/' + encodeURIComponent(campaignId) + '/import',{
        companies:splitList(fields.get('companies')), urls:splitUrls(fields.get('urls'))
      });
      if (runId) await post('/api/runs/' + encodeURIComponent(runId) + '/retry');
      dialog.close();
      if (run) { await startRun(campaignId); return; }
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
    const live = fields.mode === 'live';
    const entries = splitList(fields.companies);
    const { companies, urls } = live ? splitTargets(fields.companies) : { companies:entries, urls:[] };
    const limit = Number(form.elements.account_limit.max);
    const values = { ...fields, agents:new FormData(form).getAll('agents'), companies, urls, account_limit:Math.min(limit,Math.max(Number(fields.account_limit),entries.length)) };
    const run = event.submitter?.value !== 'save';
    void mutation(async () => {
      if (entries.length > limit) throw new Error('A campaign takes up to ' + limit + ' companies. Remove ' + (entries.length - limit) + '.');
      const campaign = await post('/api/campaigns',values);
      if (run) {
        try { await startRun(campaign.id); return; } catch(error) { notify('Saved, but not started. ' + error.message,'error'); }
      }
      await fetchBase();
      navigate('campaigns');
      if (!run) notify('Campaign saved.');
    },event.submitter,document.getElementById('campaign-error'));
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
  if (current.page === 'accounts') state.filters.campaign = current.query.get('campaign') ?? '';
  if (current.page === 'outreach') {
    const channel = current.query.get('channel');
    if (channels.includes(channel)) state.studioTab = channel;
  }
}

window.addEventListener('hashchange', () => {
  if (location.hash === '#main') {
    main.focus({preventScroll:true});
    return;
  }
  arrive();
});

/** Draw the page that the address now names, and move the focus there. */
function arrive() {
  sidebar.classList.remove('open');
  tour.prepare();
  setRouteOptions();
  window.scrollTo(0,0);
  void refreshPage().then(() => {
    const line = route().page === 'outreach' ? route().query.get('line') : null;
    if (tour.show()) return;
    if (line) focusLine(Number(line));
    else main.focus({preventScroll:true});
  });
}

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
    if (completed && current.page === 'campaigns' && current.id !== 'new') state.campaignMetrics = await campaignMetrics();
    if (['overview','activity','campaigns'].includes(current.page) && current.id !== 'new') render(current,{preserve:true});
    if (current.page === 'accounts') updateAccountResults();
    const writing = document.getElementById('scout-form');  // Leave a half-written agent alone.
    if (completed && !writing && ['overview','signals','account','outreach','review','agents'].includes(current.page)) {
      const line = document.activeElement?.dataset?.line;
      const at = line === undefined ? null : getSelection().focusOffset;
      const place = placeOf(document.activeElement);
      await refreshPage();
      keepPlace(place);
      if (line !== undefined && route().page === 'outreach') focusLine(Number(line),at);
    }
  } catch(error) {
    notify(error.message,'error');
  } finally {
    polling = false;
  }
},900);

setRouteOptions();
void reload();
