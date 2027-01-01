import { button, count, html, options, panel, when } from './ui.js';
import { currentWorkspace } from './workspaces.js';

const choices = [['', 'Forever'], ['30', '30 days without activity'], ['90', '90 days without activity'], ['180', '180 days without activity'], ['365', '365 days without activity']];

/** How long this workspace keeps its campaigns. Only servers with accounts have this. */
export function retentionPanel(state) {
  if (!state.session?.user) return '';
  const { keep_days: days = null, role } = currentWorkspace(state);
  const now = days ? 'A campaign is deleted, with everything under it, after ' + days + ' days without activity.' : 'Campaigns are kept until someone deletes the workspace.';
  if (role !== 'owner') return panel('Keep campaigns', '<div class="panel-body"><p class="muted fine">' + now + ' An owner can change this.</p></div>');
  return panel('Keep campaigns', '<div class="panel-body stack"><p>' + now + '</p><form id="retention-form" class="inline-form"><label class="field"><span>Keep each campaign for</span>' +
    '<select id="retention-days" name="keep_days">' + options(choices, days ?? '') + '</select></label>' + button('Save', { type: 'submit' }) + '</form>' +
    '<p id="retention-preview" role="status"></p><p class="form-error" id="retention-error" role="alert"></p>' +
    '<p class="muted fine">Runs, edits, approvals, feedback and recorded results count as activity. Watched campaigns are never deleted. The audit log, seller profiles and monthly run counts are kept.</p></div>');
}

/** What saving would delete, in words. */
export function retentionPreview(found) {
  if (!found.campaigns) return 'Nothing would be deleted now.';
  const more = found.campaigns - found.names.length;
  return '<strong>' + count(found.campaigns, 'campaign') + ' would be deleted</strong> after ' + when(found.first_check) + ', with ' + count(found.accounts, 'account') + ' and ' + count(found.drafts, 'draft') + ': ' +
    html(found.names.join(', ')) + (more > 0 ? ' and ' + more + ' more' : '') + '.';
}

export function retentionDialog(found) {
  return '<div class="stack"><p>' + retentionPreview(found) + '</p><p>You can change this setting until then. Deleted campaigns cannot be brought back, so download your data first if you may need it.</p></div>' +
    '<div class="dialog-actions">' + button('Cancel', { action: 'close-dialog' }) + button('Save and delete', { action: 'confirm-retention', value: found.keep_days, style: 'danger' }) + '</div>';
}
