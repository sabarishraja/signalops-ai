import { badge, button, html, pageHead, panel, safeLink } from './ui.js';

const signalNames = {
  ai_launch: 'AI product launch', ai_hiring: 'AI engineering hiring', platform_hiring: 'Platform engineering hiring',
  ai_scale: 'Generative AI scaling', api_expansion: 'API platform expansion', developer_platform: 'Developer platform launch',
  microservices: 'Microservices migration', kubernetes: 'Kubernetes adoption', multi_cloud: 'Multi-cloud expansion',
  modernization: 'Infrastructure modernization'
};

function pageLink(url) {
  const href = safeLink(url);
  if (!href) return html(url);
  const parts = new URL(href);
  const shown = parts.hostname.replace(/^www\./,'') + (parts.pathname === '/' ? '' : parts.pathname);
  return '<a class="source-page" href="' + html(href) + '" target="_blank" rel="noopener noreferrer">' + html(shown) + '</a>';
}

export function profileCard(profile, { example = false } = {}) {
  const signals = [...new Set(profile.products.flatMap(product => product.categories))];
  const body = '<div class="panel-body stack compact">' +
    (profile.origin ? '<p class="fine muted">' + html(profile.origin) + '</p>' : '') +
    (profile.description ? '<p>' + html(profile.description) + '</p>' : '') +
    '<ol class="profile-products">' + profile.products.map(product =>
      '<li><h3>' + html(product.name) + '</h3><p>' + html(product.description) + '</p>' +
      '<p class="fine muted">Found on ' + pageLink(product.url) + '</p>' +
      '<p class="fine"><span class="muted">Buyer roles:</span> ' + html(product.personas.map(item => item.role).join(', ') || 'Not set') + '</p></li>'
    ).join('') + '</ol>' +
    '<div><p class="fine muted">Signals it will look for</p><div class="cluster">' +
    signals.map(key => badge('neutral', signalNames[key] ?? key)).join('') + '</div></div>' +
    (example ? '' : '<div>' + button('Find accounts for this profile',{action:'campaign-for',value:profile.id,style:'primary',icon:'search'}) + '</div>') +
    '</div>';
  return '<div data-testid="seller-profile">' + panel(profile.name + (example && !/example/i.test(profile.name) ? ' (example)' : ''),body,{glyph:'company'}) + '</div>';
}

export function companyPage(state) {
  const settings = state.settings;
  const generated = (settings.sellers ?? []).filter(seller => seller.origin);
  const head = pageHead('Your company','Build a seller profile from your own website, then find accounts with reasons to talk to you.');
  if (!settings.model_configured) {
    const example = (settings.sellers ?? []).find(seller => seller.id === 'lumen');
    return head + '<div class="notice warning">Building a profile from a website needs a model, and this server has none configured. ' +
      'The operator can set OPENAI_API_KEY to turn it on. Below is a hand-written example of what a profile contains.</div>' +
      '<div class="stack section-space">' + (example ? profileCard(example,{example:true}) : '') +
      generated.map(profile => profileCard(profile)).join('') + '</div>';
  }
  const cost = state.public?.enabled ? ' It counts as one of your live runs for today.' : '';
  const form = panel('Build a profile','<form id="company-form" class="panel-body stack compact">' +
    '<label class="field"><span>Company website</span><input name="website" required minlength="3" maxlength="200" placeholder="yourcompany.com" autocomplete="url"></label>' +
    '<p class="fine muted">SignalOps reads your home page and up to three product pages, then drafts your products, buyer roles and the signals to look for. ' +
    'Every product links to the page it came from. It takes up to a minute.' + html(cost) + '</p>' +
    '<p class="form-error" id="company-error" role="alert"></p>' +
    '<div>' + button('Build profile',{type:'submit',style:'primary',icon:'company'}) + '</div></form>',{glyph:'company'});
  return head + '<div class="stack">' + form + generated.map(profile => profileCard(profile)).join('') + '</div>';
}
