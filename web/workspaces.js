import { badge, button, html, icon, panel } from './ui.js';

// Each tab sends its own workspace with every request (a header, or ?workspace= on download links). The cookie only
// remembers the last choice, so a new tab opens where you left off, and one tab switching never moves another.
const COOKIE = 'signalops_workspace';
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

export function workspaceSwitch(state) {
  const workspace = currentWorkspace(state);
  if (state.public?.enabled) {
    return '<p class="workspace-switch static"><small>Workspace</small><strong>' + html(workspace.name) + '</strong></p>';
  }
  return '<button type="button" class="workspace-switch" data-action="workspaces" aria-haspopup="dialog" aria-label="Workspace: ' +
    html(workspace.name) + '. Switch workspace"><small>Workspace</small><strong>' + html(workspace.name) + '</strong>' +
    icon('expand', 14) + '</button>';
}

export function workspacesDialog(state) {
  return '<ul class="workspace-list">' + state.workspaces.map(item => {
    const selected = item.id === state.workspace;
    return '<li><div><strong>' + html(item.name) + '</strong><small class="muted">' + count(item.campaigns) + '</small></div>' +
      (selected ? badge('ready','Open')
        : button('Open', { action: 'switch-workspace', value: item.id, icon: 'arrow' })) + '</li>';
  }).join('') + '</ul>' +
    '<form id="workspace-form" class="workspace-new"><label class="field full"><span>New workspace</span>' +
    '<input name="name" placeholder="Client name, for example Acme Corp" required maxlength="80" autocomplete="off"></label>' +
    '<p class="fine muted">A workspace keeps its own campaigns, seller profiles, watches and approvals. Use one per client.</p>' +
    '<p class="form-error" id="workspace-error" role="alert"></p><div class="dialog-actions">' +
    button('Close', { action: 'close-dialog' }) + button('Create workspace', { type: 'submit', style: 'primary', icon: 'plus' }) +
    '</div></form>';
}

export function workspacePanel(state) {
  const workspace = currentWorkspace(state);
  if (state.public?.enabled) {
    return panel('Workspace', '<div class="panel-body"><p class="muted fine">Your campaigns are visible only to you, and the sample is shared. ' +
      'Self-host SignalOps to keep a workspace for each client.</p></div>', { glyph: 'layers' });
  }
  return panel('Workspace', '<div class="panel-body stack compact"><form id="workspace-rename-form" class="inline-form">' +
    '<label class="field"><span>Name</span><input name="name" value="' + html(workspace.name) + '" required maxlength="80" autocomplete="off"></label>' +
    button('Rename', { type: 'submit', icon: 'check' }) + '</form>' +
    '<p class="form-error" id="workspace-rename-error" role="alert"></p>' +
    '<p class="muted fine">' + count(workspace.campaigns) + '. Exports from here are named after this workspace.</p>' +
    (workspace.deletable
      ? '<div>' + button('Delete workspace', { action: 'delete-workspace', value: workspace.id, icon: 'close', style: 'danger' }) + '</div>'
      : '<p class="muted fine">This is the default workspace. It can be renamed but not deleted.</p>') +
    '</div>', { glyph: 'layers' });
}

const sourceText = { workspace: 'Saved for this workspace', environment: "From the server's environment" };

function integrationState(item, kind) {
  if (!item?.configured) return badge('pending', 'Not connected');
  const detail = kind === 'webhook'
    ? html(item.host ?? '') + (item.signed ? ' · signed' : '')
    : '';
  const last = item.last_status ? ' · last ' + (kind === 'webhook' ? 'delivery ' : 'sync ') + html(item.last_status) +
    (item.last_error ? ': ' + html(item.last_error) : '') : '';
  return badge('ready', 'Connected') + ' <span class="fine muted">' + [detail, html(sourceText[item.source] ?? '')].filter(Boolean).join(' · ') + last + '</span>';
}

export function integrationsPanel(state) {
  const settings = state.settings;
  const workspace = currentWorkspace(state);
  if (state.public?.enabled) {
    return panel('Integrations', '<div class="panel-body"><p class="muted fine">Webhooks and HubSpot are off in the public demo, ' +
      "so visitors can't post into anyone's Slack or CRM. Self-host SignalOps to connect them.</p></div>", { glyph: 'link' });
  }
  const facts = '<dl class="facts-grid"><dt>Webhook</dt><dd>' + integrationState(settings.webhook, 'webhook') +
    '</dd><dt>HubSpot</dt><dd>' + integrationState(settings.crm, 'hubspot') + '</dd></dl>' +
    '<p class="muted fine">Approved drafts, with their sources and line coverage, go to the webhook: Slack, n8n, Zapier, Clay or any HTTPS endpoint. ' +
    'Approved drafts from live research become notes on the matching HubSpot company. Monitoring changes go to the webhook too.</p>' +
    (settings.webhook?.configured ? '<div>' + button('Send test', { action: 'test-webhook', icon: 'refresh' }) + '</div>' : '');
  const scopeNote = workspace.id === 'default'
    ? "This workspace uses the server's SIGNALOPS_WEBHOOK_URL and HUBSPOT_TOKEN unless you save its own below."
    : "Client workspaces never use the server's own webhook or HubSpot token, so one client's drafts can't reach another's tools.";
  const form = settings.integrations_can_store
    ? '<form id="integrations-form" class="stack compact section-space"><p class="muted fine">' + html(scopeNote) + ' Saved tokens are encrypted and never shown again. Leave a field empty to keep it.</p>' +
      '<label class="field"><span>Webhook URL</span><input name="webhook_url" type="url" inputmode="url" autocomplete="off" placeholder="https://hooks.slack.com/services/…" maxlength="500"></label>' +
      '<label class="field"><span>Webhook signing secret</span><input name="webhook_secret" type="password" autocomplete="new-password" maxlength="200"></label>' +
      '<label class="field"><span>HubSpot private-app token</span><input name="hubspot_token" type="password" autocomplete="new-password" maxlength="200" placeholder="pat-…"></label>' +
      '<p class="form-error" id="integrations-error" role="alert"></p><div class="cluster">' +
      button('Save integrations', { type: 'submit', style: 'primary', icon: 'check' }) +
      (settings.webhook?.source === 'workspace' ? button('Remove webhook', { action: 'clear-integration', value: 'webhook', icon: 'close' }) : '') +
      (settings.webhook?.source !== 'workspace' && settings.webhook?.secret_source === 'workspace' ? button('Remove signing secret', { action: 'clear-integration', value: 'secret', icon: 'close' }) : '') +
      (settings.crm?.source === 'workspace' ? button('Remove HubSpot token', { action: 'clear-integration', value: 'hubspot', icon: 'close' }) : '') +
      '</div></form>'
    : '<p class="muted fine section-space">' + html(scopeNote) + ' To save a webhook or HubSpot token for each workspace, set SIGNALOPS_SECRET_KEY (a Fernet key) and restart.</p>';
  const reentry = settings.integrations_need_reentry
    ? '<p class="form-error" role="alert">Saved integrations for this workspace were encrypted with a different SIGNALOPS_SECRET_KEY, so they are off. Enter them again.</p>' : '';
  return panel('Integrations', '<div class="panel-body">' + reentry + facts + form + '</div>', { glyph: 'link' });
}
