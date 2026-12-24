import { button, html } from './ui.js';

const main = document.querySelector('#signin');
// The link carries its token after the #, so it never reaches a server log. Take it out of the address bar at once.
const token = new URLSearchParams(location.hash.slice(1)).get('token');
if (token) history.replaceState(null, '', location.pathname);

async function send(url, body) {
  let response;
  try {
    response = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  } catch {
    throw new Error('SignalOps could not be reached. Check your connection and try again.');
  }
  if (response.ok) return;
  const { detail } = await response.json().catch(() => ({}));
  throw new Error(typeof detail === 'string' ? detail : 'Enter an email address, for example name@company.com.');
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
    (session.signups === 'open' ? ' If you are new, this makes your account.' : ' Accounts here are by invitation.') + '</p>' +
    '<form class="stack"><label class="field"><span>Work email</span><input name="email" type="email" required maxlength="254" autocomplete="email" inputmode="email"></label>' +
    '<p class="form-error" role="alert">' + html(problem) + '</p>' + button('Email me a link', { type: 'submit', style: 'primary' }) + '</form>' +
    (session.hosted ? '<p class="signin-other"><a href="/app">Try the demo without an account</a></p>' : '');
  handle(main.querySelector('form'), async fields => {
    const email = String(fields.get('email')).trim();
    await send('/api/auth/request', { email });
    checkEmail(session, email);
  });
  main.querySelector('input').focus();
}

function checkEmail(session, email) {
  main.innerHTML = '<h1>Check your email</h1><p>If <strong>' + html(email) + '</strong> can sign in here, a link is on its way. It works once, for 15 minutes.</p>' +
    '<p>Nothing after a few minutes? Look in spam, ' + (session.signups === 'open' ? 'or try another address.' : 'or ask the person who runs this workspace to invite you.') + '</p>' +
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
else if (!session.accounts || session.user) location.replace('/app');
else askForEmail(session);
