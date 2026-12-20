const paths = {
  company: '<path d="M4 20V6l7-3v17M11 20V9l9 3v8M2 20h20M7 8v.01M7 12v.01M7 16v.01M15 14v.01M15 17v.01"/>',
  logo: '<path d="M6 6.5h12M6 17.5h8" stroke-width="2.6"/><path d="M4.5 12h15" stroke="#FFE873" stroke-width="3.6"/>',
  overview: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  campaigns: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  accounts: '<rect x="4" y="3" width="13" height="18" rx="2"/><path d="M17 9h3v10a2 2 0 0 1-2 2H9M8 8h5m-5 4h5m-5 4h1"/>',
  signals: '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
  outreach: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>',
  activity: '<path d="M3 5h4m-4 7h4m-4 7h4m3-14h11m-11 7h11m-11 7h11"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M9 3h6l.7 3 2 .9 2.9-.8 3 5.2-2.1 2.1-.2 2.2 2 2.2-3 5.2-2.8-.8-2 .9-.7 3h-6l-.7-3-2-.9-2.8.8-3-5.2 2-2.2-.2-2.2-2.1-2.1 3-5.2 2.9.8 2-.9Z" transform="translate(2 1) scale(.82)"/>',
  arrow: '<path d="M4 12h15m-6-6 6 6-6 6"/>',
  back: '<path d="M20 12H5m6 6-6-6 6-6"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  play: '<path d="m8 5 12 7-12 7V5Z"/>',
  download: '<path d="M12 3v12m-4-4 4 4 4-4M4 16v4h16v-4"/>',
  check: '<path d="m5 12 4 4L19 6"/>',
  alert: '<path d="M10.5 4.5 3 18a1 1 0 0 0 .9 1.5h16.2A1 1 0 0 0 21 18L13.5 4.5a1.7 1.7 0 0 0-3 0ZM12 9v4m0 3h.01"/>',
  chevron: '<path d="m8 10 4 4 4-4"/>',
  expand: '<path d="m9 18 6-6-6-6"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  link: '<path d="M13 5h6v6m0-6-9 9m7-1v6H5V7h6"/>',
  source: '<path d="M5 3h10l4 4v14H5zM9 11h6m-6 4h6"/>',
  layers: '<path d="m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5m-18 4 9 5 9-5"/>',
  user: '<circle cx="12" cy="8" r="3"/><path d="M5 20v-2a4 4 0 0 1 4-4h6a4 4 0 0 1 4 4v2Z"/>',
  branch: '<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="9" r="2"/><path d="M6 7v10m0-3h7a5 5 0 0 0 5-3"/>',
  shield: '<path d="M12 22S4 18 4 11V5l8-3 8 3v6c0 7-8 11-8 11Z"/><path d="m9 12 2 2 4-4"/>',
  search: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4 4"/>',
  filter: '<path d="M4 7h16M7 12h10m-7 5h4"/>',
  refresh: '<path d="M20 8a8 8 0 0 0-13-3L4 8m0-4v4h4m-4 8a8 8 0 0 0 13 3l3-3m0 4v-4h-4"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 4H6a2 2 0 0 0-2 2v10"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  cloud: '<path d="M6 18h12a4 4 0 0 0 .8-7.9A7 7 0 0 0 5.5 9 4.5 4.5 0 0 0 6 18Z"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="1"/>',
  bell: '<path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4l2-2Zm4 4h4"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16v4Zm9-13 4 4"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/>'
};

export function icon(name, size = 18) {
  return '<svg aria-hidden="true" width="' + size + '" height="' + size + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">' + (paths[name] ?? paths.info) + '</svg>';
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

const stateStyles = {
  high: 'positive', medium: 'warm', low: 'neutral', approved: 'positive',
  completed: 'positive', succeeded: 'positive', success: 'positive', done: 'positive',
  researched: 'positive', ready: 'positive', passed: 'positive', pass: 'positive', verified: 'positive',
  running: 'info', queued: 'info', pending: 'neutral', draft: 'neutral',
  awaiting_review: 'warm', review: 'warm', needs_review: 'warm', partial: 'warm',
  failed: 'danger', blocked: 'danger', cancelled: 'neutral', simulated: 'info',
  demo: 'info', live: 'positive'
};

export function badge(value, text = label(value)) {
  return '<span class="badge ' + (stateStyles[String(value).toLowerCase()] ?? 'neutral') + '">' + html(text) + '</span>';
}

export function button(text, { action, icon: glyph, style = 'secondary', value, disabled = false, type = 'button' } = {}) {
  const data = action ? ' data-action="' + html(action) + '"' : '';
  const arg = value !== undefined ? ' data-value="' + html(value) + '"' : '';
  return '<button class="button ' + style + '" type="' + type + '"' + data + arg + (disabled ? ' disabled' : '') + '>' +
    (glyph ? icon(glyph, 16) : '') + html(text) + '</button>';
}

export function empty(title, description, glyph = 'inbox', action = '') {
  return '<div class="empty"><span class="empty-icon">' + icon(glyph === 'inbox' ? 'accounts' : glyph, 23) + '</span><h3>' + html(title) + '</h3><p>' + html(description) + '</p>' + action + '</div>';
}

export function alert(message, kind = 'info') {
  return '<div class="notice ' + (kind === 'info' ? 'info' : 'warning') + '">' + icon(kind === 'info' ? 'info' : 'alert', 17) + '<span>' + html(message) + '</span></div>';
}

export function pageHead(title, description, actions = '') {
  return '<div class="page-head"><div><h1>' + html(title) + '</h1><p>' + html(description) + '</p></div>' +
    (actions ? '<div class="page-actions">' + actions + '</div>' : '') + '</div>';
}

export function panel(title, body, { text = '', action = '', className = '', glyph = '' } = {}) {
  return '<section class="panel ' + className + '"><header class="panel-head"><div>' +
    '<h2>' + (glyph ? icon(glyph, 17) : '') + html(title) + '</h2>' + (text ? '<p>' + html(text) + '</p>' : '') +
    '</div>' + action + '</header>' + body + '</section>';
}

export function options(entries, current) {
  return entries.map(([value, text]) => '<option value="' + html(value) + '"' + (String(current) === String(value) ? ' selected' : '') + '>' + html(text) + '</option>').join('');
}

export function list(items = []) {
  return items.length ? '<ul class="text-list">' + items.map(item => '<li>' + html(typeof item === 'string' ? item : item.text ?? item.message ?? item.reason ?? '') + '</li>').join('') + '</ul>' : '';
}
