import { alert, badge, button, empty, html, options, pageHead, panel, shortDay, when } from './ui.js';
import { digestPanel } from './updates.js';
import { currentWorkspace, scopedUrl } from './workspaces.js';

export const roleNames = { owner: 'Owner', member: 'Member', viewer: 'Viewer' };
const roleOptions = [['member', 'Member: can research, edit and approve'], ['viewer', 'Viewer: can read, export and give feedback, for a client'], ['owner', 'Owner: can also manage the team']];
const ownRole = state => currentWorkspace(state).role ?? 'owner';
export const isOwner = state => ownRole(state) === 'owner';
export const isViewer = state => ownRole(state) === 'viewer';

const person = item => item.name || item.email;

/** Who approved a draft, in words. '' on a local install, which has no users. */
export function approver(state, id) {
  if (!id) return '';
  if (id.startsWith('key:')) return 'an API key';
  const found = (state.members ?? []).find(item => item.user_id === id);
  return found ? person(found) : 'a former member';
}

const row = (title, detail, side) => '<li><div><strong>' + html(title) + '</strong><small class="muted">' + detail + '</small></div><div class="cluster">' + side + '</div></li>';

function memberRow(state, item) {
  const me = item.user_id === state.session.user.id;
  const detail = (item.name ? html(item.email) + ' · ' : '') + 'Joined ' + shortDay(item.joined_at);
  if (!isOwner(state)) return row(person(item) + (me ? ' (you)' : ''), detail, badge('plain', roleNames[item.role]) + (me ? leave(state) : ''));
  return row(person(item) + (me ? ' (you)' : ''), detail,
    '<label class="role-picker"><span class="sr-only">Role of ' + html(item.email) + '</span><select data-member-role="' + html(item.user_id) + '">' +
      options(Object.entries(roleNames), item.role) + '</select></label>' +
    (me ? leave(state) : button('Remove', { action: 'remove-member', value: item.user_id, small: true })));
}

const leave = state => button('Leave', { action: 'remove-member', value: state.session.user.id, small: true });

export function teamPage(state) {
  const name = currentWorkspace(state).name;
  const members = state.members ?? [];
  const head = pageHead('Team', 'Who can open ' + name + ', and what they can do in it.');
  const list = panel('People', '<ul class="people">' + members.map(item => memberRow(state, item)).join('') + '</ul>');
  if (!isOwner(state)) return head + '<div class="narrow">' + list + '<p class="fine muted">An owner can invite people and change roles.</p></div>';
  const waiting = state.invitations ?? [];
  const keys = state.keys ?? [];
  return head + '<div class="split even"><div>' + list +
    (waiting.length ? panel('Waiting to join', '<ul class="people">' + waiting.map(item =>
      row(item.email, roleNames[item.role] + ' · link works until ' + shortDay(item.expires_at), button('Withdraw', { action: 'withdraw-invitation', value: item.id, small: true }))).join('') + '</ul>') : '') +
    '</div><div>' +
    panel('Invite someone', '<form id="invite-form" class="panel-body stack">' +
      '<label class="field"><span>Email</span><input name="email" type="email" required maxlength="254" autocomplete="off"></label>' +
      '<label class="field"><span>Role</span><select name="role">' + options(roleOptions, 'member') + '</select></label>' +
      '<p class="form-error" id="invite-error" role="alert"></p><div>' + button('Send invitation', { type: 'submit', style: 'primary' }) + '</div></form>') +
    panel('API keys', (keys.length ? '<ul class="people">' + keys.map(item =>
      row(item.name, roleNames[item.role] + ' · ' + (item.used_at ? 'last used ' + shortDay(item.used_at) : 'never used'),
        '<button type="button" class="button secondary small" data-action="revoke-key" data-value="' + html(item.id) + '">Revoke<span class="sr-only"> ' + html(item.name) + '</span></button>')).join('') + '</ul>'
      : '<p class="panel-body muted fine">No API keys. A key lets n8n, a script or an assistant read this workspace, or work in it.</p>') +
      '<form id="key-form" class="panel-body stack"><div class="form-grid"><label class="field"><span>Name</span><input name="name" required maxlength="60" autocomplete="off" placeholder="n8n"></label>' +
      '<label class="field"><span>Can</span><select name="role">' + options([['viewer', 'Read'], ['member', 'Read and change']], 'viewer') + '</select></label></div>' +
      '<p class="form-error" id="key-error" role="alert"></p><div>' + button('Make key', { type: 'submit' }) + '</div></form>') +
    '</div></div>';
}

export function newKeyDialog(key) {
  return '<label class="field"><span>Key</span><input id="new-key" readonly value="' + html(key.key) + '"></label>' +
    '<p class="fine muted">Send it as a header: Authorization: Bearer, then the key. Anyone who has it can open this workspace, so keep it like a password.</p>' +
    '<div class="dialog-actions">' + button('Copy key', { action: 'copy-key' }) + button('Done', { action: 'close-dialog', style: 'primary' }) + '</div>';
}

// ---- The company's details ----------------------------------------------------------------------

export const companySizes = ['1-10', '11-50', '51-200', '201-1000', '1001+'].map(size => [size, size + ' people']);

/** What a company said about itself, for the people who can only read it and for the operator. */
export function companyFacts(details) {
  const rows = [['Industry', details.industry], ['Size', details.size && details.size + ' people'], ['Country', details.country],
    ['Responsible person', details.name || 'Nobody named'], ['Job title', details.job_title],
    ['Registration confirmed', details.confirmed_at ? when(details.confirmed_at) : 'Not asked at the time'],
    ['Terms accepted', details.terms_version && 'Version ' + details.terms_version + ', ' + when(details.terms_accepted_at)]];
  return '<dl class="facts-grid">' + rows.filter(([, value]) => value).map(([name, value]) => '<dt>' + name + '</dt><dd>' + html(value) + '</dd>').join('') + '</dl>';
}

/** In Settings. Owners of the company's first workspace edit it, and everyone else in the company reads it. */
export function companyDetailsPanel(state) {
  const { registration: details } = state;
  if (!details) return '';
  if (!details.editable) return panel('Company details', '<div class="panel-body stack">' + companyFacts(details) + '<p class="muted fine">An owner of your company’s first workspace can change these.</p></div>');
  const owners = (state.members ?? []).filter(item => item.role === 'owner').map(item => [item.user_id, item.name ? item.name + ' (' + item.email + ')' : item.email]);
  const known = owners.some(([id]) => id === details.person_id);
  const input = (title, name, max, more = '') => '<label class="field"><span>' + title + '</span><input name="' + name + '" required maxlength="' + max + '" value="' + html(details[name]) + '"' + more + '></label>';
  return panel('Company details', '<form id="company-details-form" class="panel-body stack"><p class="muted fine">Everyone in your company’s first workspace can read these, and so can SignalOps.</p>' +
    '<div class="groups"><fieldset class="group"><legend>Your company</legend>' + input('Industry', 'industry', 80, ' autocomplete="off"') +
    '<label class="field"><span>Company size</span><select name="size" required>' + options([...(details.size ? [] : [['', 'Choose the number of people']]), ...companySizes], details.size) + '</select></label>' +
    input('Country', 'country', 60, ' autocomplete="country-name"') + '</fieldset>' +
    '<fieldset class="group"><legend>Responsible person</legend><label class="field"><span>Account</span><select name="person_id" id="responsible-person" required>' +
    options([...(known ? [] : [['', 'Choose an owner']]), ...owners], known ? details.person_id : '') + '</select></label>' +
    input('Full name', 'name', 80, ' autocomplete="off"') + input('Job title', 'job_title', 80, ' autocomplete="off"') + '</fieldset></div>' +
    '<p class="form-error" id="company-details-error" role="alert"></p><div>' + button('Save details', { type: 'submit' }) + '</div></form>');
}

/** Someone else is chosen: their name replaces the last one, and their title is asked for. */
export function fillResponsible(select, state) {
  const { registration: saved } = state;
  const same = select.value === saved.person_id;
  select.form.elements.name.value = same ? saved.name : state.members.find(item => item.user_id === select.value)?.name ?? '';
  select.form.elements.job_title.value = same ? saved.job_title : '';
}

// ---- Audit log --------------------------------------------------------------------------------

const events = {
  'campaign.created': 'Created a campaign', 'campaign.run': 'Ran a campaign', 'campaign.retried': 'Retried a run', 'campaign.cancelled': 'Cancelled a run',
  'campaign.sources_added': 'Added sources', 'campaign.watched': 'Started watching', 'campaign.unwatched': 'Stopped watching', 'campaign.expired': 'Deleted an unused campaign',
  'draft.edited': 'Edited a draft', 'draft.rewritten': 'Had a draft rewritten', 'draft.approved': 'Approved a draft', 'draft.unapproved': 'Undid an approval',
  'draft.outcome_recorded': 'Recorded what happened', 'draft.outcome_cleared': 'Cleared a recorded result', 'draft.commented': 'Commented on a draft', 'draft.change_requested': 'Asked for a change', 'draft.change_resolved': 'Resolved a request',
  'draft.sent_to_hubspot': 'Sent a draft to HubSpot', 'profile.created': 'Built a profile', 'profile.changed': 'Edited a profile', 'profile.deleted': 'Deleted a profile',
  'member.invited': 'Invited', 'member.uninvited': 'Withdrew an invitation', 'member.joined': 'Joined', 'member.changed': 'Changed a role', 'member.removed': 'Removed',
  'key.created': 'Made an API key', 'key.revoked': 'Revoked an API key', 'integrations.changed': 'Changed integrations',
  'company.suspended': 'Suspended the company', 'company.reactivated': 'Reactivated the company', 'company.limit_changed': 'Changed the company’s live run limit', 'company.contract_changed': 'Changed the contract',
  'company.closing_scheduled': 'Scheduled closing the company', 'company.closing_cancelled': 'Kept the company', 'workspace.closing_scheduled': 'Scheduled closing the company', 'workspace.closing_cancelled': 'Kept the company',
  'company.domain_approved': 'Approved an email domain', 'company.domain_proven': 'Proved an email domain', 'company.domain_removed': 'Removed an email domain', 'company.sso_optional': 'Stopped requiring single sign-on',
  'sso.signed_in': 'Signed in with single sign-on', 'sso.refused': 'Refused a single sign-on', 'sso.changed': 'Changed single sign-on', 'sso.required': 'Required single sign-on',
  'sso.optional': 'Stopped requiring single sign-on', 'sso.role_changed': 'Changed the single sign-on role', 'sso.removed': 'Turned off single sign-on',
  'workspace.created': 'Created the workspace', 'workspace.renamed': 'Renamed the workspace', 'workspace.budget_changed': 'Changed the live run limit', 'workspace.rules_changed': 'Changed the writing rules', 'workspace.company_changed': 'Changed the company details', 'workspace.retention_changed': 'Changed how long campaigns are kept',
  'agent.created': 'Made an agent', 'agent.changed': 'Edited an agent', 'agent.paused': 'Paused an agent', 'agent.resumed': 'Resumed an agent', 'agent.deleted': 'Deleted an agent',
  'campaign.agents_changed': 'Changed a campaign’s agents', 'signal.judged': 'Marked a signal', 'contact.searched': 'Looked for contacts', 'contact.chosen': 'Chose a contact',
  'contact.unchosen': 'Undid a contact choice', 'contact.deleted': 'Removed a contact', 'contact.suppressed': 'Added to do not contact', 'contact.allowed': 'Took off do not contact',
  'export.downloaded': 'Exported'
};
const areas = [['', 'Everything'], ['draft', 'Drafts and approvals'], ['campaign', 'Campaigns'], ['agent', 'Agents'], ['signal', 'Signal marks'], ['contact', 'Contacts'], ['member', 'People'], ['key', 'API keys'], ['integrations', 'Integrations'],
  ['profile', 'Seller profiles'], ['export', 'Exports'], ['workspace', 'Workspace'], ['sso', 'Single sign-on']];

export function auditPage(state) {
  const audit = state.audit;
  return pageHead('Audit log', 'Who did what in ' + currentWorkspace(state).name + '. Entries cannot be edited.',
    '<a class="button secondary" href="' + html(scopedUrl('/api/audit/export')) + '">Export CSV</a>') +
    '<div class="filters"><label class="field"><span>Show</span><select id="audit-area">' + options(areas, audit.area) + '</select></label></div>' +
    (audit.events.length ? '<table class="audit"><thead><tr><th scope="col">When</th><th scope="col">Who</th><th scope="col">What</th></tr></thead><tbody>' + audit.events.map(item =>
      '<tr data-testid="audit-event"><td>' + when(item.at) + '</td><td>' + html(item.actor) + '</td><td><strong>' + html(events[item.action] ?? item.action) + '</strong> <span class="muted break">' + html(item.summary) + '</span></td></tr>').join('') +
      '</tbody></table>' + (audit.more ? '<div class="more-events">' + button('Show earlier', { action: 'more-audit' }) + '</div>' : '')
      : empty('Nothing recorded yet', 'Runs, edits, approvals and team changes appear here as they happen.'));
}

// ---- The signed-in person ---------------------------------------------------------------------

/** A browser's name from its user agent, good enough to recognise a device. */
function device(agent) {
  const browser = /Edg\//.test(agent) ? 'Edge' : /Firefox\//.test(agent) ? 'Firefox' : /Chrome\//.test(agent) ? 'Chrome' : /Safari\//.test(agent) ? 'Safari' : 'Unknown browser';
  const system = /iPhone|iPad/.test(agent) ? 'iOS' : /Android/.test(agent) ? 'Android' : /Windows/.test(agent) ? 'Windows' : /Mac OS/.test(agent) ? 'Mac' : /Linux/.test(agent) ? 'Linux' : '';
  return browser + (system ? ' on ' + system : '');
}

export function accountSettingsPage(state) {
  const { user } = state.session;
  const sessions = state.sessions ?? [];
  return pageHead('Your account', user.email, button('Sign out', { action: 'sign-out', always: true })) + '<div class="narrow">' + invitationList(state) +
    panel('Profile', '<form id="name-form" class="panel-body stack"><div class="inline-form"><label class="field"><span>Your name</span><input name="name" value="' + html(user.name) + '" maxlength="80" autocomplete="name"></label>' +
      button('Save name', { type: 'submit', always: true }) + '</div><p class="form-error" id="name-error" role="alert"></p><p class="fine muted">Your team sees it beside what you approve.</p></form>') +
    digestPanel(state) +
    panel('Where you are signed in', '<ul class="people">' + sessions.map(item =>
      row(device(item.agent) + (item.current ? ' (this one)' : ''), 'Last used ' + when(item.seen_at), '')).join('') + '</ul>' +
      (sessions.length > 1 ? '<div class="panel-body">' + button('Sign out everywhere else', { action: 'end-sessions', always: true }) + '</div>' : '')) +
    panel('Delete your account', '<div class="panel-body stack"><p class="muted fine">This removes your sign-in and every workspace only you belong to. Workspaces you share stay with the other people in them.' + (currentWorkspace(state)?.company ? ' To close a company with a team, an owner opens Settings.' : '') + '</p><div>' +
      button('Delete account', { action: 'delete-account', style: 'danger', always: true }) + '</div></div>') + '</div>';
}

export function deleteAccountForm() {
  return '<label class="field"><span>Type your email address to confirm</span><input name="email" type="email" required autocomplete="off"></label>' +
    '<p class="form-error" id="delete-account-error" role="alert"></p><div class="dialog-actions">' + button('Cancel', { action: 'close-dialog' }) +
    button('Delete account', { type: 'submit', style: 'danger', always: true }) + '</div>';
}

export function invitationList(state) {
  const waiting = state.session.invitations ?? [];
  return waiting.length ? panel('Invitations', '<ul class="people">' + waiting.map(item =>
    row(item.workspace_name, 'As ' + roleNames[item.role].toLowerCase(), button('Join', { action: 'accept-invitation', value: item.id, style: 'primary', small: true, always: true }))).join('') + '</ul>') : '';
}

/** Signed in, but in no workspace: they left, or were removed. */
export function noWorkspacePage(state) {
  const { suspended = [], support } = state.session;
  if (suspended.length) return '<section class="first-run"><h1>Access for ' + html(suspended.join(' and ')) + ' is paused</h1><p>Your work is safe and nothing was deleted. ' +
    (support ? 'Write to ' + html(support) + ' to restore access.' : 'Contact SignalOps to restore access.') + '</p><div class="cluster">' + button('Sign out', { action: 'sign-out', always: true }) + '</div></section><div class="narrow">' + invitationList(state) + '</div>';
  if (state.session.signups === 'company' && !state.session.invitations.length) return '<section class="first-run"><h1>You are not in a company</h1><p>Register yours, or ask a colleague to invite you.</p><div class="cluster"><a class="button primary" href="/register">Register your company</a>' + button('Sign out', { action: 'sign-out', always: true }) + '</div></section>';
  return '<section class="first-run"><h1>You are not in a workspace</h1><p>' +
    (state.session.invitations.length ? 'Join one below.' : state.session.signups === 'open' ? 'Create one to start, or ask someone to invite you.' : 'Ask the person who runs SignalOps at your company to invite you.') + '</p></section><div class="narrow">' + invitationList(state) +
    (state.session.signups === 'open' ? '<form id="workspace-form" class="stack"><label class="field"><span>Workspace name</span><input name="name" required maxlength="80"></label><p class="form-error" id="workspace-error" role="alert"></p><div>' +
      button('Create workspace', { type: 'submit', style: 'primary', always: true }) + '</div></form>' : '') +
    '<p class="fine">' + button('Sign out', { action: 'sign-out', style: 'text', always: true }) + '</p></div>';
}

export function personLink(state, current) {
  const { session } = state;
  if (!session?.accounts) return '';
  if (!session.user) return '<a class="nav-link person" href="/signin">Sign in</a>';
  const { user } = session;
  return '<a class="nav-link person" href="#me"' + (current === 'me' ? ' aria-current="page"' : '') + '><span class="client-name"><strong>' + html(person(user)) + '</strong>' +
    (user.name ? '<small>' + html(user.email) + '</small>' : '') + '</span>' + (session.invitations.length ? '<span class="nav-count" aria-label="' + session.invitations.length + ' invitations">' + session.invitations.length + '</span>' : '') + '</a>';
}

export const viewerNote = state => isViewer(state) && state.session?.user ? alert('You can read and export this workspace, and leave feedback on any draft.') : '';
