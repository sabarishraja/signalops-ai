import { button, html, isCustomer, pageHead, panel, safeLink } from './ui.js';
import { productForm } from './setup.js';

// Fallback names for older servers; /api/settings sends the current list as signal_types.
const fallbackNames = {
  ai_launch: 'AI product launch', ai_hiring: 'AI engineering hiring', platform_hiring: 'Platform engineering hiring',
  ai_scale: 'Generative AI scaling', api_expansion: 'API platform expansion', developer_platform: 'Developer platform launch',
  microservices: 'Microservices migration', kubernetes: 'Kubernetes adoption', multi_cloud: 'Multi-cloud expansion',
  modernization: 'Infrastructure modernization'
};
let signalTypes = Object.entries(fallbackNames).map(([key, label]) => ({key, label, kind:'technical'}));
const signalName = key => signalTypes.find(item => item.key === key)?.label ?? key;

export function setSignalTypes(types) {
  if (Array.isArray(types) && types.length) signalTypes = types;
}

/** Checkboxes for the signals a product fits. */
export function signalChecks(name, chosen = []) {
  const boxes = types => '<div class="checks">' + types.map(item => '<label class="check"><input type="checkbox" name="' + name + '" value="' + html(item.key) + '"' + (chosen.includes(item.key) ? ' checked' : '') + '> ' + html(item.label) + '</label>').join('') + '</div>';
  const timing = signalTypes.filter(item => item.kind === 'timing');
  return boxes(signalTypes.filter(item => item.kind !== 'timing')) + (timing.length ? '<p class="fine muted">Events that say why now</p>' + boxes(timing) : '');
}

function pageLink(url) {
  const href = safeLink(url);
  if (!href) return html(url);
  const parts = new URL(href);
  const shown = parts.hostname.replace(/^www\./,'') + (parts.pathname === '/' ? '' : parts.pathname);
  return '<a class="source-page" href="' + html(href) + '" target="_blank" rel="noopener noreferrer">' + html(shown) + '</a>';
}

export function profileCard(profile, { example = false } = {}) {
  const signals = [...new Set(profile.products.flatMap(product => product.categories))];
  const body = '<div class="panel-body stack">' +
    (profile.origin ? '<p class="fine muted">' + html(profile.origin) + '</p>' : '') +
    (profile.description ? '<p>' + html(profile.description) + '</p>' : '') +
    '<ol class="profile-products">' + profile.products.map(product =>
      '<li><h3>' + html(product.name) + '</h3><p>' + html(product.description) + '</p>' +
      '<p class="fine muted">' + (profile.origin === 'Written by your team' ? 'Product page: ' : 'Found on ') + pageLink(product.url) + '</p>' +
      '<p class="fine"><span class="muted">Buyer roles:</span> ' + html(product.personas.map(item => item.role).join(', ') || 'Not set') + '</p></li>'
    ).join('') + '</ol>' +
    '<p><strong>Signals it will look for:</strong> ' + signals.map(key => html(signalName(key))).join(' · ') + '</p>' +
    (profile.edited_at ? '<p class="fine muted">Edited since it was created.</p>' : '') +
    (example ? '' : '<div class="cluster">' + button('Find accounts for this profile',{action:'campaign-for',value:profile.id,style:'primary'}) +
      (profile.origin ? button('Edit profile',{action:'edit-profile',value:profile.id}) +
        button('Delete',{action:'delete-profile',value:profile.id}) : '') + '</div>') +
    '</div>';
  return '<div data-testid="seller-profile">' + panel(profile.name + (example && !/example/i.test(profile.name) ? ' (example)' : ''),body) + '</div>';
}

export function companyPage(state) {
  const settings = state.settings;
  const generated = (settings.sellers ?? []).filter(seller => seller.origin);
  const head = pageHead('Your company','Build a seller profile from your own website, then find accounts with reasons to talk to you.');
  if (isCustomer()) {
    return pageHead('Your company','What you sell, who buys it and the signals the agents look for.') + '<div class="sections">' + generated.map(profile => profileCard(profile)).join('') +
      panel('Add another product','<div class="panel-body">' + productForm(state,'Save product') + '</div>') + '</div>';
  }
  if (!settings.model_configured) {
    const example = (settings.sellers ?? []).find(seller => seller.id === 'lumen');
    return head + '<div class="notice warning"><span>Building a profile from a website needs a model, and this server has none configured. ' +
      'The operator can set OPENAI_API_KEY to turn it on. Below is a hand-written example of what a profile contains.</span></div>' +
      '<div class="sections">' + (example ? profileCard(example,{example:true}) : '') +
      generated.map(profile => profileCard(profile)).join('') + '</div>';
  }
  const cost = state.public?.enabled ? ' It counts as one of your live runs for today.' : '';
  const form = panel('Build a profile','<form id="company-form" class="panel-body stack">' +
    '<label class="field"><span>Company website</span><input name="website" required minlength="3" maxlength="200" placeholder="yourcompany.com" autocomplete="url"></label>' +
    '<p class="fine muted">SignalOps reads your home page and up to three product pages, then drafts your products, buyer roles and the signals to look for. ' +
    'Every product links to the page it came from. It takes up to a minute.' + html(cost) + '</p>' +
    '<p class="form-error" id="company-error" role="alert"></p>' +
    '<div>' + button('Build profile',{type:'submit',style:'primary'}) + '</div></form>');
  return head + '<div class="sections">' + form + generated.map(profile => profileCard(profile)).join('') + '</div>';
}

const PERSONA_FIELDS = [['role','Role',80],['responsibilities','Responsibilities',240],['priorities','Priorities',200],['concerns','Concerns',200],['angle','Conversation angle',240]];
const PRODUCT_FIELDS = [['description','Description',400],['problem','Problem it addresses',300],['value','Value',300],['question','Discovery question',240],['disqualifier','Disqualifier',240]];

function input(name, value, max, title, { area = false } = {}) {
  // A separate label: a control nested in its label would add its own text to the field's accessible name.
  const id = 'profile-' + name.replace(/[^a-z0-9]+/gi,'-');
  const control = area
    ? '<textarea id="' + id + '" name="' + name + '" rows="2" required maxlength="' + max + '">' + html(value) + '</textarea>'
    : '<input id="' + id + '" name="' + name + '" value="' + html(value) + '" required maxlength="' + max + '">';
  return '<div class="field' + (area ? ' full' : '') + '"><label for="' + id + '">' + html(title) + '</label>' + control + '</div>';
}

/** The dialog body for correcting a generated profile. Each product keeps the page it was found on. */
export function profileEditForm(profile) {
  const technical = signalTypes.filter(item => item.kind !== 'timing');
  const timing = signalTypes.filter(item => item.kind === 'timing');
  const checks = (product, index, types) => types.map(item =>
    '<label class="check"><input type="checkbox" name="p' + index + '.categories" value="' + html(item.key) + '"' +
    (product.categories.includes(item.key) ? ' checked' : '') + '> ' + html(item.label) + '</label>').join('');
  return '<div class="form-grid">' +
    input('name',profile.name,80,'Company name') + input('discovery_topics',profile.discovery_topics,80,'Discovery topics') +
    input('description',profile.description,400,'Company description',{area:true}) +
    input('competitor_hint',profile.competitor_hint,100,'Competing vendors') + '</div>' +
    profile.products.map((product, index) =>
      '<fieldset class="edit-product" data-product="' + index + '"><legend>' + html(product.name) + '</legend>' +
      '<input type="hidden" name="p' + index + '.id" value="' + html(product.id) + '">' +
      '<p class="fine muted">Product page: ' + pageLink(product.url) + '. It stays with the product.</p>' +
      '<div class="form-grid">' + input('p' + index + '.name',product.name,80,'Product name') +
      '<label class="check keep"><input type="checkbox" name="p' + index + '.keep" checked> Keep this product</label>' +
      PRODUCT_FIELDS.map(([key,title,max]) => input('p' + index + '.' + key,product[key],max,title,{area:true})).join('') + '</div>' +
      '<div class="check-group"><p class="fine muted">Signals it fits</p><div class="checks">' + checks(product,index,technical) + '</div>' +
      (timing.length ? '<p class="fine muted">Timing signals</p><div class="checks">' + checks(product,index,timing) + '</div>' : '') + '</div>' +
      product.personas.map((persona, slot) => '<details class="edit-persona"' + (slot ? '' : ' open') + '><summary>Buyer role: ' + html(persona.role) + '</summary><div class="form-grid">' +
        PERSONA_FIELDS.map(([key,title,max]) => input('p' + index + '.r' + slot + '.' + key,persona[key],max,title,{area:key !== 'role'})).join('') +
        '</div></details>').join('') +
      '</fieldset>').join('') +
    '<p class="form-error" id="profile-edit-error" role="alert"></p>';
}

/** Read the edit form back into the API's SellerEdit shape. */
export function readProfileEdit(form, profile) {
  const fields = new FormData(form);
  const text = name => String(fields.get(name) ?? '');
  return {
    name:text('name'), description:text('description'), discovery_topics:text('discovery_topics'), competitor_hint:text('competitor_hint'),
    products: profile.products.map((product, index) => ({product, index})).filter(({index}) => fields.get('p' + index + '.keep')).map(({product, index}) => ({
      id:text('p' + index + '.id'), name:text('p' + index + '.name'),
      ...Object.fromEntries(PRODUCT_FIELDS.map(([key]) => [key, text('p' + index + '.' + key)])),
      categories: fields.getAll('p' + index + '.categories').map(String),
      personas: product.personas.map((_, slot) => Object.fromEntries(PERSONA_FIELDS.map(([key]) => [key, text('p' + index + '.r' + slot + '.' + key)])))
    }))
  };
}
