import { alert, button, html, panel } from './ui.js';
import { currentWorkspace, scopedUrl } from './workspaces.js';

/** A contract's date as a calendar day. It has no time, so a reader's time zone must not move it. */
export function longDay(value) {
  return new Date(value.slice(0, 10) + 'T00:00:00Z').toLocaleDateString('en-US', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });
}

/** On the overview, for everyone in a company that is closing. */
export function closingNote(state) {
  const { company } = currentWorkspace(state);
  if (!company?.closes_at) return '';
  return alert(company.name + ' closes on ' + longDay(company.closes_at) + '. Everything in it is deleted then. An owner can download it, or keep the company, in Settings.', 'warning');
}

/** At the end of Settings, for the company's owners: what they bought, and how to leave. */
export function leavingPanels(state) {
  const details = state.registration;
  if (!details?.editable) return '';
  const { contract } = details;
  const download = '<a class="button secondary" download href="' + html(scopedUrl('/api/workspaces/' + encodeURIComponent(state.workspace) + '/company/download')) + '">Download everything</a>';
  const plan = contract && panel('Your plan', '<div class="panel-body stack"><dl class="facts-grid"><dt>Plan</dt><dd>' + html(contract.plan) + '</dd><dt>First day</dt><dd>' + longDay(contract.starts_on) + '</dd><dt>Last day</dt><dd>' + longDay(contract.ends_on) + '</dd>' +
    (contract.invoice_reference ? '<dt>Invoice reference</dt><dd>' + html(contract.invoice_reference) + '</dd>' : '') + '</dl><p class="muted fine">Nothing stops by itself on the last day. SignalOps contacts you about renewing.</p></div>');
  const leave = details.closes_at
    ? '<p><strong>' + html(details.company) + ' closes on ' + longDay(details.closes_at) + '.</strong> Everything in it is deleted then, and cannot be brought back.</p><div class="cluster">' + download +
      (details.closed_by_operator ? '' : button('Keep company', { action: 'keep-company', style: 'primary' })) + '</div>' +
      (details.closed_by_operator ? '<p class="muted fine">SignalOps scheduled this. Write to us if it is a mistake.</p>' : '')
    : '<p>Deletes every workspace of ' + html(details.company) + ' after seven days. Until then you can change your mind.</p><div class="cluster">' + download + button('Close company', { action: 'close-company', style: 'danger' }) + '</div>';
  return (plan || '') + panel('Close company', '<div class="panel-body stack" data-testid="close-company">' + leave + '</div>');
}

export function closeCompanyForm(state) {
  return '<p>After seven days this is deleted:</p><ul class="plain-list"><li>Every workspace, with its campaigns, accounts, drafts and settings</li><li>The accounts of people who are in no other workspace</li></ul>' +
    '<p>Download everything first if you may need it. Saved tokens are not in that file.</p>' +
    '<label class="field"><span>Type ' + html(state.registration.company) + ' to confirm</span><input name="company" required maxlength="80" autocomplete="off"></label>' +
    '<p class="form-error" id="close-company-error" role="alert"></p><div class="dialog-actions">' + button('Cancel', { action: 'close-dialog' }) + button('Close in seven days', { type: 'submit', style: 'danger' }) + '</div>';
}

// ---- For the operator ---------------------------------------------------------------------------

export function contractPanel(company) {
  const { contract } = company;
  const input = (title, name, more) => '<label class="field"><span>' + title + '</span><input name="' + name + '" value="' + html(contract?.[name] ?? '') + '" ' + more + '></label>';
  return panel('Contract', '<form id="contract-form" class="panel-body stack" data-company="' + html(company.id) + '">' + input('Plan', 'plan', 'required maxlength="60" autocomplete="off"') +
    input('First day', 'starts_on', 'type="date" required') + input('Last day', 'ends_on', 'type="date" required') + input('Invoice reference', 'invoice_reference', 'maxlength="80" autocomplete="off"') +
    '<p class="muted fine">Its owners see this. You get an email 60, 30 and 7 days before the last day, and on it. Nothing stops by itself.</p>' +
    '<p class="form-error" id="contract-error" role="alert"></p><div>' + button('Save contract', { type: 'submit' }) + '</div></form>');
}

export function closingPanel(company) {
  return panel('Close company', '<div class="panel-body stack" data-testid="operator-closing">' + (company.closes_at
    ? '<p><strong>Closes on ' + longDay(company.closes_at) + '.</strong> Everything in it is deleted then.</p><div>' + button('Keep company', { action: 'operator-keep', value: company.id }) + '</div>'
    : '<p>For a customer who asks to leave, or a contract that is over. Deletes everything after seven days.</p><div>' + button('Close company', { action: 'operator-close', value: company.id, style: 'danger' }) + '</div>') + '</div>');
}
