import { button, panel, shortDay } from './ui.js';

/** The weekly email, on Your account. Off until the person turns it on. */
export function digestPanel(state) {
  const { weekly = false, next_at: next = null } = state.digest ?? {};
  return panel('Weekly email', '<div class="panel-body stack"><p>' + (weekly ? '<strong>On.</strong> The next one is due ' + shortDay(next) + '.' : '<strong>Off.</strong>') + '</p>' +
    '<p class="muted fine">On Mondays: new signals and sources in your workspaces, drafts waiting and live runs used. Weeks without changes send nothing.</p><div>' +
    button(weekly ? 'Turn off weekly email' : 'Turn on weekly email', { action: 'set-digest', value: weekly ? 'off' : 'on', always: true }) + '</div></div>');
}
