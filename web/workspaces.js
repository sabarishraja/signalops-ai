import { badge, button, html, icon, isReadOnly, panel } from './ui.js';

// Each tab sends its own workspace with every request (a header, or ?workspace= on download links). The cookie only
// remembers the last choice, so a new tab opens where you left off, and one tab switching never moves another.
const COOKIE = 'signalops_workspace';
// A link in an email names its workspace. Remember it, then leave the address as it always looks.
const linked = new URLSearchParams(location.search).get('workspace');
if (linked && location.pathname === '/app') {
  storeWorkspace(linked);
  history.replaceState(null, '', location.pathname + location.hash);
}
let active = storedWorkspace();

export function setActiveWorkspace(id) {
  active = id;
}

export function activeWorkspace() {
  return active;
}

export function scopedUrl(url) {
  return url + (url.includes('?') ? '&' : '?') + 'workspace=' + encodeURIComponent(active);
}

export function storedWorkspace() {
  const match = document.cookie.split('; ').find(item => item.startsWith(COOKIE + '='));
  return match ? decodeURIComponent(match.slice(COOKIE.length + 1)) : 'default';
}

export function storeWorkspace(id) {
  document.cookie = COOKIE + '=' + encodeURIComponent(id) + '; path=/; max-age=31536000; SameSite=Strict';
}

export function currentWorkspace(state) {
  return state.workspaces.find(item => item.id === state.workspace) ?? state.workspaces[0] ?? { id: 'default', name: 'My workspace' };
}

const count = value => value + ' campaign' + (value === 1 ? '' : 's');

export const initials = name => name.split(/\s+/).filter(Boolean).slice(0, 2).map(word => word[0]).join('').toUpperCase();

export function workspaceSwitch(state) {
  const workspace = currentWorkspace(state);
  const body = '<span class="initials" aria-hidden="true">' + html(initials(workspace.name)) + '</span><span class="client-name"><small>' + (workspace.company ? 'Workspace' : 'Client') + '</small><strong>' + html(workspace.name) + '</strong></span>';
  if (state.public?.enabled) return '<p class="client-switch static">' + body + '</p>';
  return '<button type="button" class="client-switch" data-action="workspaces" aria-haspopup="dialog" aria-label="Switch client. Current client: ' + html(workspace.name) + '">' + body + icon('updown', 18) + '</button>';
}

/** The round button that replaces the switcher in the phone header. */
export function workspaceRound(state) {
  const name = html(currentWorkspace(state).name);
  const mark = html(initials(currentWorkspace(state).name));
  if (state.public?.enabled) return '<span class="initials phone-only" aria-hidden="true">' + mark + '</span>';
  return '<button type="button" class="round phone-only" data-action="workspaces" aria-haspopup="dialog" aria-label="Switch client. Current client: ' + name + '"><span class="initials" aria-hidden="true">' + mark + '</span></button>';
}

export function workspacesDialog(state) {
  return '<ul class="workspace-list">' + state.workspaces.map(item => {
    const selected = item.id === state.workspace;
    return '<li><div><strong>' + html(item.name) + '</strong><small class="muted">' + count(item.campaigns) + (state.session?.user ? ' · ' + html(item.role) : '') + '</small></div>' +
      (selected ? badge('ready','Open')
        : button('Open', { action: 'switch-workspace', value: item.id, small: true })) + '</li>';
  }).join('') + '</ul>' +
    (state.session?.user && (currentWorkspace(state).company ? currentWorkspace(state).role !== 'owner' : state.session.signups !== 'open' && state.workspaces.every(item => item.role === 'viewer')) ? '' : '<form id="workspace-form" class="workspace-new"><label class="field full"><span>New workspace</span>' +
    '<input name="name" placeholder="Client name, for example Acme Corp" required maxlength="80" autocomplete="off"></label>' +
    '<p class="form-error" id="workspace-error" role="alert"></p><div class="dialog-actions">' +
    button('Close', { action: 'close-dialog' }) + button('Create workspace', { type: 'submit', style: 'primary', always: true }) +
    '</div></form>');
}

export function workspacePanel(state) {
  const workspace = currentWorkspace(state);
  if (state.public?.enabled) {
    return panel('Workspace', '<div class="panel-body"><p class="muted fine">Your campaigns are visible only to you, and the sample is shared. ' +
      'Self-host SignalOps to keep a workspace for each client.</p></div>');
  }
  if (workspace.role && workspace.role !== 'owner') {
    return panel('Workspace', '<div class="panel-body"><p class="muted fine">' + count(workspace.campaigns) + '. An owner can rename or delete this workspace and connect its tools.</p></div>');
  }
  return panel('Workspace', '<div class="panel-body stack"><form id="workspace-rename-form" class="inline-form">' +
    '<label class="field"><span>Name</span><input name="name" value="' + html(workspace.name) + '" required maxlength="80" autocomplete="off"></label>' +
    button('Rename', { type: 'submit' }) + '</form>' +
    '<p class="form-error" id="workspace-rename-error" role="alert"></p>' +
    '<p class="muted fine">' + count(workspace.campaigns) + '. Exports from here are named after this workspace.</p>' +
    '<div><a class="button secondary" href="' + html(scopedUrl('/api/workspaces/' + encodeURIComponent(workspace.id) + '/download')) + '">Download all data</a></div>' +
    (workspace.deletable
      ? '<div>' + button('Delete workspace', { action: 'delete-workspace', value: workspace.id, style: 'danger' }) + '</div>'
      : workspace.company ? '<p class="muted fine">This is your company’s main workspace. Its owners own every workspace of the company. To leave SignalOps, choose Close company below.</p>'
      : '<p class="muted fine">This is the default workspace. It can be renamed but not deleted.</p>') +
    '</div>');
}

/** What live research this workspace has used, and the most it may. */
export function budgetPanel(state) {
  const workspace = currentWorkspace(state);
  if (state.public?.enabled) return '';
  const { live_used: used = 0, live_limit: limit = null } = workspace;
  const left = limit === null ? 'No monthly limit is set.' : limit === 0 ? 'Live research is paused.' : Math.max(0, limit - used) + ' left this month.';
  const company = workspace.company;
  const facts = (company ? '<p>Your company has used <strong>' + company.runs_used + ' of ' + company.run_limit + ' live runs</strong> this month, in all its workspaces.' + (state.session?.support ? ' To add more, write to ' + html(state.session.support) + '.' : '') + '</p>' : '') + '<p>' + (company ? 'This workspace: ' : '') + '<strong>' + used + (used === 1 ? ' live run' : ' live runs') + '</strong> this month. ' + html(left) + '</p>' +
    '<p class="muted fine">A live run is one campaign run, retry, import or profile built from a website. Scheduled checks count too.' + (company ? '' : ' Sample data is free.') + '</p>';
  if (workspace.role && workspace.role !== 'owner') return panel('Live research', '<div class="panel-body stack">' + facts + '</div>');
  return panel('Live research', '<div class="panel-body stack">' + facts + '<form id="budget-form" class="inline-form"><label class="field"><span>Most live runs a month</span>' +
    '<input name="live_limit" type="number" min="0" max="10000" step="1" inputmode="numeric" placeholder="No limit" value="' + html(limit ?? '') + '"></label>' + button('Save limit', { type: 'submit' }) + '</form>' +
    '<p class="form-error" id="budget-error" role="alert"></p><p class="muted fine">Empty means no limit. 0 pauses live research.</p></div>');
}

const sourceText = { workspace: 'Saved for this workspace', environment: "From the server's environment" };

function integrationState(item, kind) {
  if (!item?.configured) return badge('pending', 'Not connected');
  const detail = kind === 'webhook'
    ? html(item.host ?? '') + (item.signed ? ' · signed' : '')
    : '';
  const last = item.last_status ? ' · last ' + (kind === 'webhook' ? 'delivery ' : 'sync ') + html(item.last_status) +
    (item.last_error ? ': ' + html(item.last_error) : '') : '';
  return badge('ready', 'Connected') + ' <span class="muted">' + [detail, html(sourceText[item.source] ?? '')].filter(Boolean).join(' · ') + last + '</span>';
}

export function integrationsPanel(state) {
  const settings = state.settings;
  const workspace = currentWorkspace(state);
  if (state.public?.enabled) {
    return panel('Integrations', '<div class="panel-body"><p class="muted fine">Webhooks and HubSpot are off in the public demo, ' +
      "so visitors can't post into anyone's Slack or CRM. Self-host SignalOps to connect them.</p></div>");
  }
  if (state.session?.hosted) {
    return panel('Integrations', '<div class="panel-body"><p class="muted fine">Integrations are off on this server. Self-host SignalOps to send approved drafts to Slack, n8n or HubSpot.</p></div>');
  }
  const hunter = settings.hunter?.allowed;  // Off where companies register, until the operator allows it.
  const facts = '<dl class="facts-grid"><dt>Webhook</dt><dd>' + integrationState(settings.webhook, 'webhook') +
    '</dd><dt>HubSpot</dt><dd>' + integrationState(settings.crm, 'hubspot') + '</dd>' + (hunter ? '<dt>Hunter</dt><dd>' + integrationState(settings.hunter, 'hunter') + '</dd>' : '') + '</dl>' +
    '<p class="muted fine">Approved drafts, with their sources and line coverage, go to the webhook: Slack, n8n, Zapier, Clay or any HTTPS endpoint. ' +
    'Approved drafts from live research become notes on the matching HubSpot company. Monitoring changes go to the webhook too.' + (hunter ? ' Hunter finds people for the roles research suggests, when someone asks, using your own Hunter account.' : '') + '</p>' +
    (settings.webhook?.configured ? '<div>' + button('Send test', { action: 'test-webhook' }) + '</div>' : '');
  const scopeNote = workspace.id === 'default'
    ? "This workspace uses the server's SIGNALOPS_WEBHOOK_URL, HUBSPOT_TOKEN and HUNTER_API_KEY unless you save its own below."
    : "Client workspaces never use the server's own webhook, HubSpot token or Hunter key, so one client's drafts can't reach another's tools.".replace(hunter ? '' : ', HubSpot token or Hunter key', hunter ? '' : ' or HubSpot token');
  if (isReadOnly() || (workspace.role && workspace.role !== 'owner')) return panel('Integrations', '<div class="panel-body">' + facts + '</div>');
  const form = settings.integrations_can_store
    ? '<form id="integrations-form" class="stack compact section-space"><p class="muted fine">' + html(scopeNote) + ' Saved tokens are encrypted and never shown again. Leave a field empty to keep it.</p>' +
      '<label class="field"><span>Webhook URL</span><input name="webhook_url" type="url" inputmode="url" autocomplete="off" placeholder="https://hooks.slack.com/services/…" maxlength="500"></label>' +
      '<label class="field"><span>Webhook signing secret</span><input name="webhook_secret" type="password" autocomplete="new-password" maxlength="200"></label>' +
      '<label class="field"><span>HubSpot private-app token</span><input name="hubspot_token" type="password" autocomplete="new-password" maxlength="200" placeholder="pat-…"></label>' +
      (hunter ? '<label class="field"><span>Hunter API key</span><input name="hunter_key" type="password" autocomplete="new-password" maxlength="200"></label>' : '') +
      '<p class="form-error" id="integrations-error" role="alert"></p><div class="cluster">' +
      button('Save integrations', { type: 'submit', style: 'primary' }) +
      (settings.webhook?.source === 'workspace' ? button('Remove webhook', { action: 'clear-integration', value: 'webhook' }) : '') +
      (settings.webhook?.source !== 'workspace' && settings.webhook?.secret_source === 'workspace' ? button('Remove signing secret', { action: 'clear-integration', value: 'secret' }) : '') +
      (settings.crm?.source === 'workspace' ? button('Remove HubSpot token', { action: 'clear-integration', value: 'hubspot' }) : '') +
      (settings.hunter?.source === 'workspace' ? button('Remove Hunter key', { action: 'clear-integration', value: 'hunter' }) : '') +
      '</div></form>'
    : '<p class="muted fine section-space">' + html(scopeNote) + ' To save a webhook or HubSpot token for each workspace, set SIGNALOPS_SECRET_KEY (a Fernet key) and restart.</p>';
  const reentry = settings.integrations_need_reentry
    ? '<p class="form-error" role="alert">Saved integrations for this workspace were encrypted with a different SIGNALOPS_SECRET_KEY, so they are off. Enter them again.</p>' : '';
  return panel('Integrations', '<div class="panel-body">' + reentry + facts + form + '</div>');
}
