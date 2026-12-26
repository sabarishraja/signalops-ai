// The design's icons, drawn on a 20-unit grid. Everything below them uses 24.
const drawn = {
  logo: '<path d="M4.500 6h11M4.500 10h7M4.500 14h9" stroke-width="2"/>',
  updown: '<path d="M7 8l3-3 3 3M7 12l3 3 3-3"/>',
  overview: '<path d="M3 9l7-6 7 6v8H3z"/>',
  shield: '<path d="M10 2.500l6.500 2.500v5c0 4-3 6.500-6.500 7.500C6.500 16.500 3.500 14 3.500 10V5z"/><path d="M7.200 10l2 2 3.600-4"/>',
  outreach: '<path d="M12.500 4l3.500 3.500L7.500 16H4v-3.500z"/>',
  campaigns: '<circle cx="10" cy="10" r="7"/><circle cx="10" cy="10" r="2.500"/>',
  accounts: '<path d="M4 17V4h8v13M12 8h4v9M2.500 17h15M7 7.500h2M7 11h2"/>',
  signals: '<path d="M2.500 10h3.500l2-5 3.500 10 2-5h4"/>',
  bell: '<path d="M5 13.500V9a5 5 0 0110 0v4.500l1.500 1.500h-13zM8.500 17.500h3"/>',
  company: '<path d="M3 17V7l7-4 7 4v10zM8 17v-5h4v5"/>',
  agents: '<rect x="4" y="6.500" width="12" height="9.500" rx="2"/><path d="M10 3v3.500M7.500 10.500v1.500M12.500 10.500v1.500M2 10v3M18 10v3"/>',
  activity: '<path d="M3 5h1M7 5h10M3 10h1M7 10h10M3 15h1M7 15h10"/>',
  people: '<circle cx="7.500" cy="7" r="3"/><path d="M2 16.500c.4-3 2.700-4.500 5.500-4.500s5.100 1.500 5.500 4.500M13 4.300a3 3 0 010 5.400M15 12.300c1.700.7 2.800 2.100 3 4.200"/>',
  log: '<path d="M5 2.500h7l3.500 3.500v11.500H5zM11.500 2.500V6.500h4M7.500 10h5M7.500 13.500h5"/>',
  settings: '<circle cx="10" cy="10" r="2.500"/><path d="M10 2.500v2.500M10 15v2.500M2.500 10H5M15 10h2.500M4.700 4.700l1.800 1.800M13.500 13.500l1.800 1.800M15.300 4.700l-1.800 1.800M6.500 13.500l-1.800 1.800"/>',
  download: '<path d="M10 3v10M6 9.500l4 4 4-4M3.500 17h13"/>',
  plus: '<path d="M10 4v12M4 10h12"/>',
  alert: '<path d="M10 3l8 14H2zM10 8.500v3.500M10 14.500v.1"/>',
  arrow: '<path d="M4 10h12M11 5l5 5-5 5"/>',
  check: '<path d="M4 10.500l4 4 8-9"/>',
  menu: '<path d="M3 5.500h14M3 10h14M3 14.500h14"/>'
};
const paths = {
  expand: '<path d="m9 18 6-6-6-6"/>',
  link: '<path d="M13 5h6v6m0-6-9 9m7-1v6H5V7h6"/>',
  refresh: '<path d="M20 8a8 8 0 0 0-13-3L4 8m0-4v4h4m-4 8a8 8 0 0 0 13 3l3-3m0 4v-4h-4"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/>'
};

export function icon(name, size = 18) {
  const [box, width, body] = drawn[name] ? [20, 1.6, drawn[name]] : [24, 1.9, paths[name] ?? paths.info];
  return '<svg aria-hidden="true" width="' + size + '" height="' + size + '" viewBox="0 0 ' + box + ' ' + box + '" fill="none" stroke="currentColor" stroke-width="' + width +
    '" stroke-linecap="round" stroke-linejoin="round">' + body + '</svg>';
}

export function html(value = '') {
  return String(value ?? '').replace(/[&<>"']/g, char => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[char]);
}

export function safeLink(value) {
  try {
    const url = new URL(value);
    return ['https:', 'http:'].includes(url.protocol) ? url.href : '';
  } catch {
    return '';
  }
}

export function label(value = '') {
  return String(value ?? '').replace(/[_-]/g, ' ').replace(/^./, char => char.toUpperCase());
}

export function when(value) {
  if (!value) return 'Unknown';
  const timestamp = String(value);
  const date = new Date(/^\d{4}-\d{2}-\d{2}$/.test(timestamp) ? timestamp + 'T00:00:00' : timestamp);
  return Number.isNaN(+date) ? html(value) : new Intl.DateTimeFormat(undefined, {
    dateStyle: 'medium', ...(timestamp.includes('T') ? { timeStyle: 'short' } : {})
  }).format(date);
}

const day = (value, format) => {
  const text = String(value);
  const date = new Date(text.includes('T') ? text : text.slice(0, 10) + 'T00:00:00');  // A time is shown in the reader's own day.
  return Number.isNaN(+date) ? html(value) : new Intl.DateTimeFormat(undefined, format).format(date);
};

export const duration = ms => ms == null ? '—' : (ms < 1000 ? ms + ' ms' : (ms / 1000).toFixed(1) + ' s');

/** "Dec 6", with the year only when it is not this year. */
export function shortDay(value) {
  if (!value) return 'No date';
  const thisYear = String(value).startsWith(String(new Date().getFullYear()));
  return day(value, { month: 'short', day: 'numeric', ...(thisYear ? {} : { year: 'numeric' }) });
}

export const count = (number, one, many = one + 's') => number + ' ' + (number === 1 ? one : many);

const tones = {
  approved: 'ok', completed: 'ok', researched: 'ok', ready: 'ok', pass: 'ok',
  awaiting_review: 'warn', needs_review: 'warn', partial: 'warn', failed: 'bad', blocked: 'bad', running: 'strong', queued: 'strong'
};

/** A status in words. The colour only repeats what the word says. */
export function badge(value, text = label(value)) {
  return '<span class="status ' + (tones[String(value).toLowerCase()] ?? 'plain') + '">' + html(text) + '</span>';
}

// A client who can only view a workspace gets pages without the controls that change it. The server refuses those
// changes anyway; this keeps the page honest.
const changes = new Set(['try-sample','own-sample','add-source','add-research-sources','campaign-for','edit-profile','delete-profile','delete-workspace','watch-campaign','unwatch-campaign',
  'read-alerts','run-campaign','retry-run','cancel-run','reset-demo','clear-integration','test-webhook','regenerate-draft','sync-crm','review-remove-line','undo-approval',
  'review-approve','approve-draft','resolve-feedback','pause-agent','delete-agent','choose-agents','judge-signal','find-contacts','find-again',
  'choose-contact','unchoose-contact','remove-contact','never-contact','allow-contact','add-line','remove-line','cite-source','use-quote','save-draft','discard-edits']);
// Companies that registered never see sample data, so its buttons are left out for them.
const demoOnly = new Set(['try-sample','suggest-public-urls','reset-demo']);
let customer = false;
export const setCustomer = value => { customer = value; };
export const isCustomer = () => customer;
let readOnly = false;
export const setReadOnly = value => { readOnly = value; };
export const isReadOnly = () => readOnly;

/** `always` keeps a button that a viewer may use, such as saving their own name. */
export function button(text, { action, icon: glyph, style = 'secondary', value, disabled = false, type = 'button', small = false, name = '', always = false } = {}) {
  if (customer && demoOnly.has(action)) return '';
  if (readOnly && !always && (type === 'submit' || changes.has(action))) return '';
  const data = action ? ' data-action="' + html(action) + '"' : '';
  const arg = value !== undefined ? ' data-value="' + html(value) + '"' : '';
  return '<button class="button ' + style + (small ? ' small' : '') + '" type="' + type + '"' + data + arg + (name ? ' name="' + html(name) + '" value="' + html(value) + '"' : '') + (disabled ? ' disabled' : '') + '>' +
    (glyph ? icon(glyph, 16) : '') + html(text) + '</button>';
}

/** A button that reads as a link, for actions inside a sentence. */
export const textButton = (text, action, value) => button(text, { action, value, style: 'text' });

export function empty(title, description, action = '') {
  return '<div class="empty"><h3>' + html(title) + '</h3><p>' + html(description) + '</p>' + action + '</div>';
}

export function alert(message, kind = 'info') {
  return '<div class="notice ' + (kind === 'info' ? 'info' : 'warning') + '">' + icon(kind === 'info' ? 'info' : 'alert', 18) + '<span>' + html(message) + '</span></div>';
}

export function pageHead(title, description, actions = '') {
  return '<div class="page-head"><div><h1>' + html(title) + '</h1>' + (description ? '<p>' + html(description) + '</p>' : '') + '</div>' +
    (actions ? '<div class="page-actions">' + actions + '</div>' : '') + '</div>';
}

/** A flat section: a heading over a rule, then its content. */
export function panel(title, body, { text = '', action = '', className = '' } = {}) {
  return '<section class="panel ' + className + '"><header class="panel-head"><h2>' + html(title) + '</h2>' +
    (text ? '<p>' + html(text) + '</p>' : '') + action + '</header>' + body + '</section>';
}

export function options(entries, current) {
  return entries.map(([value, text]) => '<option value="' + html(value) + '"' + (String(current) === String(value) ? ' selected' : '') + '>' + html(text) + '</option>').join('');
}

export function list(items = []) {
  return items.length ? '<ul class="text-list">' + items.map(item => '<li>' + html(typeof item === 'string' ? item : item.text ?? item.message ?? item.reason ?? '') + '</li>').join('') + '</ul>' : '';
}
