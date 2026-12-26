// People at an account: who Hunter names for the suggested roles, who a person chose, and who must not be contacted.
import { alert, button, count, html, isReadOnly, panel, safeLink, shortDay } from './ui.js';

const checks = { valid:['ok','Address works'], accept_all:['plain','Cannot be confirmed: this server accepts every address'], unknown:['plain','Address not checked'], invalid:['bad','Address does not work'] };

function person(account, contact, demo, listed, fixed) {
  const name = [contact.first_name,contact.last_name].filter(Boolean).join(' ') || contact.email;
  const [tone, word] = checks[contact.verification] ?? checks.unknown;
  const profile = demo ? '' : safeLink(contact.linkedin);
  const seen = contact.sources.map(item => ({ url:safeLink(item.url), day:item.seen_on })).filter(item => item.url);
  return '<li data-testid="contact"><h3>' + html(name) + (contact.chosen ? ' <span class="status ok">Chosen</span>' : '') + '</h3><p>' + html(contact.title || 'Title unknown') + '</p><p class="break">' + html(contact.email) + '</p>' +
    '<p class="fine"><span class="status ' + tone + '">' + word + '</span>' + (contact.verified_on ? ' <span class="muted">· checked ' + shortDay(contact.verified_on) + '</span>' : '') + (contact.confidence === null ? '' : ' <span class="muted">· ' + (demo ? 'Confidence ' : 'Hunter’s confidence ') + html(contact.confidence) + '%</span>') + '</p>' +
    (seen.length && !demo ? '<details class="reasons"><summary>Seen on ' + count(seen.length,'page') + '</summary><ul class="text-list">' + seen.map(item => '<li><a class="link plain break" href="' + html(item.url) + '" target="_blank" rel="noopener noreferrer">' + html(new URL(item.url).hostname) + '</a>' + (item.day ? ' <span class="muted">' + shortDay(item.day) + '</span>' : '') + '</li>').join('') + '</ul></details>' : '') +
    (profile ? '<p class="fine"><a class="link plain" href="' + html(profile) + '" target="_blank" rel="noopener noreferrer">LinkedIn profile, from Hunter</a></p>' : '') +
    (isReadOnly() || fixed ? '' : '<div class="cluster">' + (contact.verification === 'invalid' && !contact.chosen ? '' : button(contact.chosen ? 'Undo choice' : 'Choose',{action:contact.chosen ? 'unchoose-contact' : 'choose-contact',value:contact.id,small:true})) +
      button('Remove',{action:'remove-contact',value:contact.id + '~' + account.id,small:true}) + (listed ? button('Do not contact',{action:'never-contact',value:contact.id + '~' + account.id,small:true}) : '') + '</div>') + '</li>';
}

/** A hosted demo server keeps no list, not even for people who sign in. */
export const keepsList = state => !state.public?.enabled && !state.session?.hosted;

/** The roles research suggests, and the people found for them. `view` is null when it could not be loaded. */
export function contactsPanel(state, account, view, fixed = false) {
  if (!account.personas.length) return '';
  const demo = account.mode === 'demo';
  const roles = account.personas.map(item => '<p><strong>' + html(item.role) + '.</strong> ' + html(item.responsibilities) + '</p>').join('');
  if (!view) return panel('Who to talk to','<div class="section-text">' + roles + '</div>' + alert('Contacts could not be loaded. Reload the page to try again.','warning'));
  const searches = view.linkedin_searches.length ? '<div class="section-text"><p class="fine muted">Or look yourself. These open a LinkedIn search in your own browser. SignalOps never reads LinkedIn.</p><ul class="plain-list">' + view.linkedin_searches.map(item => {
    const url = safeLink(item.url);
    return url ? '<li><a class="link plain" href="' + html(url) + '" target="_blank" rel="noopener noreferrer">' + html(item.role) + ' on LinkedIn</a></li>' : '';
  }).join('') + '</ul></div>' : '';
  const find = view.available ? button(view.searched_at ? 'Search again' : 'Find contacts',{action:view.searched_at && !demo ? 'find-again' : 'find-contacts',value:account.id,small:true}) : '';
  const cost = demo ? 'These people are simulated.' : view.available ? 'Uses your Hunter account: up to 5 credits a search.' : '';
  return panel('Who to talk to','<div class="section-text">' + roles + '</div>' +
    (view.contacts.length ? '<ul class="contacts">' + view.contacts.map(item => person(account,item,demo,keepsList(state),fixed)).join('') + '</ul>' : '') +
    '<div class="section-text stack">' + (view.reason ? '<p class="fine muted" role="status">' + html(view.reason) + '</p>' : '') + (find ? '<div>' + find + '</div>' : '') + (cost ? '<p class="fine muted">' + cost + '</p>' : '') +
    (view.contacts.some(item => item.chosen) ? '<p class="fine muted">The sequencer export is addressed to the person you chose. “Hi team” becomes their first name there.</p>' : '') + '</div>' + searches);
}

/** `list` is null when this workspace has no list, as in the public demo. */
export function doNotContactPanel(list) {
  if (!list) return '';
  return panel('Do not contact','<div class="panel-body stack"><p class="muted fine">Nobody here is kept as a contact or exported.' + (isReadOnly() ? '' : ' Add an address, or a domain to cover everyone at it.') + '</p>' +
    (list.length ? '<ul class="people">' + list.map(item => '<li data-testid="suppressed"><div><strong>' + html(item.value) + '</strong><small class="muted">Added ' + shortDay(item.added_at) + '</small></div>' + button('Take off',{action:'allow-contact',value:item.value,small:true}) + '</li>').join('') + '</ul>' : '') +
    (isReadOnly() ? '' : '<form id="suppress-form" class="inline-form"><label class="field"><span>Address or domain</span><input name="value" required minlength="3" maxlength="254" autocomplete="off" placeholder="name@company.com"></label>' + button('Add',{type:'submit'}) + '</form><p class="form-error" id="suppress-error" role="alert"></p>') + '</div>');
}
