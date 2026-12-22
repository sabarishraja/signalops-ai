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
