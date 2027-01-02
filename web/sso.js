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
  const stage = !sso.configured ? badge('pending','Not set up') : !sso.domains.length ? badge('awaiting_review','Waiting for an email domain')
    : sso.required ? badge('ready','Required') : sso.proven ? badge('ready','Working') : badge('awaiting_review','Not tested yet');
  const domains = sso.domains.length ? html(sso.domains.join(', ')) : 'None yet. Add one below.';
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
    '<div>' + button('Copy redirect address',{action:'copy-redirect',value:sso.redirect_uri,small:true}) + '</div>' + proof(sso.pending) + form + rules + '</div>');
}

/** Proving an email domain: the DNS records to add, and the form that asks for one. */
function proof(pending) {
  return '<div class="stack">' + pending.map(item => {
    const copy = (label, value) => '<div class="cluster"><code class="break">' + html(value) + '</code><button type="button" class="button secondary small" data-action="copy-record" data-value="' + html(value) + '">Copy<span class="sr-only"> ' + label + ' for ' + html(item.domain) + '</span></button></div>';
    const act = (label, action, style) => '<button type="button" class="button ' + style + ' small" data-action="' + action + '" data-value="' + html(item.domain) + '">' + label + '<span class="sr-only"> ' + html(item.domain) + '</span></button>';
    return '<section class="stack" data-domain="' + html(item.domain) + '"><h3>Prove that you own ' + html(item.domain) + '</h3><p class="muted fine">Add this record where your company manages its DNS, then check it here. It can take an hour or more to appear. The code works for 14 days.</p>' +
      '<dl class="facts-grid"><dt>Type</dt><dd>TXT</dd><dt>Name</dt><dd>' + copy('name',item.name) + '<small class="muted">Some providers add your domain by themselves. There, leave the domain out.</small></dd><dt>Value</dt><dd>' + copy('value',item.value) + '</dd></dl>' +
      '<p class="form-error" role="alert"></p><div class="cluster">' + act('Check','check-domain','primary') + act('Cancel','cancel-domain','secondary') + '</div></section>';
  }).join('') + '<form id="ask-domain-form" class="stack"><div class="inline-form">' + field('Add an email domain','name="domain" required minlength="3" maxlength="253" autocomplete="off" placeholder="company.com"') + button('Add domain',{type:'submit'}) + '</div><p class="form-error" id="ask-domain-error" role="alert"></p></form></div>';
}

/** The operator's side: which email domains a company's provider may speak for. */
export function domainsPanel(company) {
  return panel('Single sign-on',(company.domains.length ? '<ul class="people">' + company.domains.map(domain => '<li><div><strong>' + html(domain) + '</strong></div>' +
      '<button type="button" class="button secondary small" data-action="remove-domain" data-value="' + html(domain) + '">Remove<span class="sr-only"> ' + html(domain) + '</span></button></li>').join('') + '</ul>' : '') +
    '<form id="domain-form" class="panel-body stack" data-company="' + html(company.id) + '">' +
    '<p>' + (company.sso_issuer ? 'Provider: <strong class="break">' + html(company.sso_issuer) + '</strong>' : 'No provider is set up.') + '</p>' +
    (company.sso_required ? alert('This company requires single sign-on. If its provider stopped working, let people use emailed links again.','warning') + '<div>' + button('Allow emailed links',{action:'allow-links',value:company.id}) + '</div>' : '') +
    '<div class="inline-form">' + field('Approve an email domain','name="domain" required minlength="3" maxlength="253" autocomplete="off" placeholder="company.com"') + button('Approve domain',{type:'submit'}) + '</div>' +
    '<p class="muted fine">A company can prove its domain itself, with a DNS record, in its Settings. If you approve one by hand, check first that the company owns it: its provider can then sign in as anyone at that domain.</p>' +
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
