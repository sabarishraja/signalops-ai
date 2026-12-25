import { alert, badge, button, html, options, panel } from './ui.js';

const field = (title, attributes) => '<label class="field"><span>' + title + '</span><input ' + attributes + '></label>';
const roles = [['viewer','Viewer: can read, export and give feedback'], ['member','Member: can research, edit and approve']];

/** A company's single sign-on, in Settings. `state.sso` is null for anyone who cannot see it. */
export function ssoPanel(state) {
  const { sso } = state;
  if (!sso) return '';
  const support = state.session?.support;
  if (!sso.home) return panel('Single sign-on','<div class="panel-body"><p class="muted fine">An owner of your company’s first workspace manages this.</p></div>');
  if (!sso.can_store) return panel('Single sign-on','<div class="panel-body"><p class="muted fine">Single sign-on is not available on this server yet. ' + (support ? 'Write to ' + html(support) + '.' : 'Contact SignalOps.') + '</p></div>');
  const stage = !sso.configured ? badge('pending','Not set up') : !sso.domains.length ? badge('awaiting_review','Waiting for an approved domain')
    : sso.required ? badge('ready','Required') : sso.proven ? badge('ready','Working') : badge('awaiting_review','Not tested yet');
  const domains = sso.domains.length ? html(sso.domains.join(', '))
    : 'None yet. SignalOps approves a domain after checking that your company owns it.' + (support ? ' Write to ' + html(support) + '.' : '');
  const form = '<form id="sso-form" class="stack"><p class="muted fine">In Okta, Entra ID or Google Workspace, add a web application that uses OpenID Connect, and give it the redirect address above. Then copy these from it.</p>' +
    field('Issuer','name="issuer" type="url" required maxlength="300" autocomplete="off" placeholder="https://yourcompany.okta.com" value="' + html(sso.issuer ?? '') + '"') +
    field('Client ID','name="client_id" required maxlength="300" autocomplete="off" value="' + html(sso.client_id ?? '') + '"') +
    field('Client secret','name="client_secret" type="password" maxlength="500" autocomplete="new-password"' + (sso.configured ? ' placeholder="Saved. Leave empty to keep it"' : ' required')) +
    '<p class="muted fine">The secret is encrypted and never shown again.' + (sso.required ? ' Saving stops requiring single sign-on until someone signs in with the new settings.' : '') + '</p>' +
    '<p class="form-error" id="sso-error" role="alert"></p><div class="cluster">' + button('Save single sign-on',{type:'submit',style:'primary'}) +
    (sso.configured ? button('Turn off',{action:'remove-sso'}) : '') + '</div></form>';
  const rules = !sso.configured ? '' : '<div class="stack"><label class="field"><span>New people join as</span><select id="sso-role">' + options(roles,sso.role) + '</select></label>' +
    (sso.required
      ? '<p class="muted fine">People at your approved domains cannot use emailed links.</p><div>' + button('Allow emailed links again',{action:'require-sso',value:'no'}) + '</div>'
      : sso.proven && sso.domains.length
        ? '<p class="muted fine">You can stop emailed links for your approved domains. People at other domains, such as invited clients, keep them.</p><div>' + button('Require single sign-on',{action:'require-sso',value:'yes'}) + '</div>'
        : '<p class="muted fine">To require single sign-on, sign in with it once first. That way nobody is locked out.</p>') + '</div>';
  return panel('Single sign-on','<div class="panel-body stack"><dl class="facts-grid"><dt>Status</dt><dd>' + stage + '</dd><dt>Email domains</dt><dd>' + domains + '</dd><dt>Redirect address</dt><dd><code class="break">' + html(sso.redirect_uri) + '</code></dd></dl>' +
    '<div>' + button('Copy redirect address',{action:'copy-redirect',value:sso.redirect_uri,small:true}) + '</div>' + form + rules + '</div>');
}

/** The operator's side: which email domains a company's provider may speak for. */
export function domainsPanel(company) {
  return panel('Single sign-on',(company.domains.length ? '<ul class="people">' + company.domains.map(domain => '<li><div><strong>' + html(domain) + '</strong></div>' +
      '<button type="button" class="button secondary small" data-action="remove-domain" data-value="' + html(domain) + '">Remove<span class="sr-only"> ' + html(domain) + '</span></button></li>').join('') + '</ul>' : '') +
    '<form id="domain-form" class="panel-body stack" data-company="' + html(company.id) + '">' +
    '<p>' + (company.sso_issuer ? 'Provider: <strong class="break">' + html(company.sso_issuer) + '</strong>' : 'No provider is set up.') + '</p>' +
    (company.sso_required ? alert('This company requires single sign-on. If its provider stopped working, let people use emailed links again.','warning') + '<div>' + button('Allow emailed links',{action:'allow-links',value:company.id}) + '</div>' : '') +
    '<div class="inline-form">' + field('Approve an email domain','name="domain" required minlength="3" maxlength="253" autocomplete="off" placeholder="company.com"') + button('Approve domain',{type:'submit'}) + '</div>' +
    '<p class="muted fine">Check first that the company owns it, for example with a DNS record you ask for. Its provider can then sign in as anyone at that domain.</p>' +
    '<p class="form-error" id="domain-error" role="alert"></p></form>');
}

/** Why a sign-in did not work. The server sends only the code. */
const problems = {
  expired: 'That sign-in took too long or was already used. Try again.',
  provider: 'Your company’s sign-in provider did not complete the sign-in. Try again, or ask your administrator.',
  token: 'SignalOps could not trust the answer from your company’s sign-in provider. Ask your administrator to check the settings.',
  email: 'Your company’s sign-in provider did not confirm your email address. Ask your administrator.',
  domain: 'This address cannot sign in this way. Use your work account, or ask your administrator.',
  removed: 'You no longer have access. Ask an owner to invite you.',
  full: 'Your company’s workspace is full. Ask an owner to make room.'
};
export const ssoProblem = code => code ? (Object.hasOwn(problems,code) ? problems[code] : 'Signing in did not work. Try again.') : '';
