import { ssoProblem } from './sso.js';
import { companySizes } from './team.js';
import { button, html, options } from './ui.js';

const main = document.querySelector('#signin');
// The link carries its token after the #, so it never reaches a server log. Take it out of the address bar at once.
const arrived = new URLSearchParams(location.hash.slice(1));
const token = arrived.get('token');
const failed = ssoProblem(arrived.get('sso'));  // A code from the server, never text from the address.
const registering = location.pathname === '/register';
if (token || failed) history.replaceState(null, '', location.pathname);

/** What to correct when the server refuses a value that the form let through. */
function toCorrect(detail) {
  const fields = Array.isArray(detail) ? detail.map(item => item.loc?.at(-1)) : ['email'];
  return fields.includes('email') || !registering ? 'Enter an email address, for example name@company.com.'
    : 'Check the ' + fields.map(name => String(name).replace('_', ' ')).join(' and the ') + ', then try again.';
}

async function send(url, body) {
  let response;
  try {
    response = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  } catch {
    throw new Error('SignalOps could not be reached. Check your connection and try again.');
  }
  if (response.ok) return response.json().catch(() => ({}));
  const { detail } = await response.json().catch(() => ({}));
  throw new Error(typeof detail === 'string' ? detail : toCorrect(detail));
}

/** Run one form's request, showing a refusal under the form. */
function handle(form, action) {
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    submit.disabled = true;
    form.querySelector('.form-error').textContent = '';
    try {
      await action(new FormData(form));
    } catch (error) {
      if (form.isConnected) form.querySelector('.form-error').textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });
}

function askForEmail(session, problem = '') {
  main.innerHTML = '<h1>Sign in to SignalOps</h1><p>We email you a link. There is no password.' +
    (session.signups === 'company' ? '' : session.signups === 'open' ? ' If you are new, this makes your account.' : ' Accounts here are by invitation.') + '</p>' +
    '<form class="stack"><label class="field"><span>Work email</span><input name="email" type="email" required maxlength="254" autocomplete="email" inputmode="email"></label>' +
    '<p class="form-error" role="alert">' + html(problem) + '</p>' + button('Email me a link', { type: 'submit', style: 'primary' }) + '</form>' +
    (session.signups === 'company' ? '<p class="signin-other">New to SignalOps? <a href="/register">Register your company</a></p>' : '') +
    (session.hosted ? '<p class="signin-other"><a href="/app">Try the demo without an account</a></p>' : '');
  handle(main.querySelector('form'), async fields => {
    const email = String(fields.get('email')).trim();
    if (session.signups === 'company' && (await send('/api/auth/sso/lookup', { email })).sso) {
      offerSingleSignOn(session, email);
      return;
    }
    await send('/api/auth/request', { email });
    checkEmail(session, email);
  });
  main.querySelector('input').focus();
}

/** The address's company has single sign-on. A link still works unless the company requires it, which we do not say here. */
function offerSingleSignOn(session, email) {
  main.innerHTML = '<h1>Sign in to SignalOps</h1><p><strong>' + html(email) + '</strong> can use the company’s single sign-on.</p>' +
    '<form class="stack"><p class="form-error" role="alert"></p>' + button('Continue with single sign-on', { type: 'submit', style: 'primary' }) + '</form>' +
    '<p class="signin-other">' + button('Email me a link instead', { action: 'link', style: 'text' }) + ' · ' + button('Use another address', { action: 'again', style: 'text' }) + '</p>';
  const form = main.querySelector('form');
  handle(form, async () => location.assign((await send('/api/auth/sso/start', { email })).url));
  main.querySelector('[data-action="again"]').addEventListener('click', () => askForEmail(session));
  main.querySelector('[data-action="link"]').addEventListener('click', async () => {
    try {
      await send('/api/auth/request', { email });
      checkEmail(session, email, true);
    } catch (error) {
      form.querySelector('.form-error').textContent = error.message;
    }
  });
  form.querySelector('button').focus();
}

function askToRegister(session) {
  document.title = 'Register your company · SignalOps';
  const field = (title, attributes) => '<label class="field"><span>' + title + '</span><input ' + attributes + '></label>';
  main.innerHTML = '<h1>Register your company</h1><p>We email you a link to finish. There is no password.</p><form class="stack">' +
    '<fieldset class="group"><legend>Your company</legend>' +
    field('Company name','name="company" required maxlength="80" autocomplete="organization"') +
    field('Company website','name="website" required minlength="3" maxlength="200" autocomplete="url" placeholder="yourcompany.com"') +
    field('Industry','name="industry" required maxlength="80" autocomplete="off" placeholder="Logistics software"') +
    '<label class="field"><span>Company size</span><select name="size" required>' + options([['','Choose the number of people'],...companySizes],'') + '</select></label>' +
    field('Country','name="country" required maxlength="60" autocomplete="country-name"') + '</fieldset>' +
    '<fieldset class="group"><legend>Responsible person</legend><p class="fine muted">You, the person registering. You will own the account.</p>' +
    field('Full name','name="name" required maxlength="80" autocomplete="name"') +
    field('Job title','name="job_title" required maxlength="80" autocomplete="organization-title"') +
    field('Work email','name="email" type="email" required maxlength="254" autocomplete="email" inputmode="email"') + '</fieldset>' +
    '<label class="confirm"><input type="checkbox" name="confirmed" required> I am allowed to register this company and am responsible for its account.</label>' +
    (session.terms ? '<label class="confirm"><input type="checkbox" name="terms" required> <span>I accept the <a href="/terms" target="_blank" rel="noopener">terms</a> on behalf of my company.</span></label>' : '') +
    '<p class="form-error" role="alert"></p>' + button('Register', { type: 'submit', style: 'primary' }) + '</form>' +
    '<p class="signin-other">Already registered? <a href="/signin">Sign in</a>. Read how we handle <a href="/privacy">your data</a>.</p>';
  handle(main.querySelector('form'), async fields => {
    const details = { ...Object.fromEntries([...fields].map(([key, value]) => [key, String(value).trim()])), confirmed: fields.has('confirmed'), terms: fields.has('terms') ? session.terms : '' };
    await send('/api/auth/register', details);
    main.innerHTML = '<h1>Check your email</h1><p>We sent a link to <strong>' + html(details.email) + '</strong>. Open it to finish registering. It works once, for 24 hours.</p>' +
      '<p>Nothing after a few minutes? Look in spam, or try again.</p><div>' + button('Change the details') + '</div>';
    main.querySelector('button').addEventListener('click', () => {
      askToRegister(session);
      for (const [key, value] of Object.entries(details)) {
        const input = main.querySelector('[name="' + key + '"]');
        if (input?.type === 'checkbox') input.checked = Boolean(value); else if (input) input.value = value;
      }
    });
    main.focus();
  });
  main.querySelector('input').focus();
}

function checkEmail(session, email, single = false) {
  main.innerHTML = '<h1>Check your email</h1><p>If <strong>' + html(email) + '</strong> can sign in here, a link is on its way. It works once, for 15 minutes.</p>' +
    '<p>Nothing after a few minutes? Look in spam, ' + (session.signups === 'open' ? 'or try another address.' : 'or ask the person who runs this workspace to invite you.') + (single ? ' If your company requires single sign-on, no link is sent.' : '') + '</p>' +
    '<div>' + button('Use another address', { action: 'again' }) + '</div>';
  main.querySelector('button').addEventListener('click', () => askForEmail(session));
  main.focus();
}

/** Mail scanners open links to check them, so a link is only used after a click. */
function confirm(session) {
  main.innerHTML = '<h1>One more click</h1><p>Your link is ready. Sign in on this device to continue.</p><form><p class="form-error" role="alert"></p>' +
    button('Sign in', { type: 'submit', style: 'primary' }) + '</form>';
  handle(main.querySelector('form'), async () => {
    try {
      await send('/api/auth/verify', { token });
    } catch (error) {
      askForEmail(session, error.message);
      return;
    }
    location.replace('/app');
  });
  main.querySelector('button').focus();
}

const session = await fetch('/api/session').then(response => response.json()).catch(() => null);
if (!session) main.innerHTML = '<h1>SignalOps is unavailable</h1><p role="alert">Try again in a minute.</p>';
else if (token) confirm(session);
else if (registering && session.accounts && session.signups === 'company') askToRegister(session);  // Signed in or not.
else if (!session.accounts || session.user) location.replace('/app');
else askForEmail(session, failed);
