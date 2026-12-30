// Runs inside a page. Returns what a person who uses a keyboard, a screen reader or a zoomed screen would stumble over.
// It covers part of WCAG 2.2 AA: names, labels, structure, unique ids, text contrast and target size. It cannot judge wording or reading order.
() => {
  const found = [];
  const where = element => element.tagName.toLowerCase() + (element.id ? '#' + element.id : '') + (typeof element.className === 'string' && element.className ? '.' + element.className.trim().split(/\s+/).join('.') : '') +
    ' "' + (element.textContent ?? '').trim().replace(/\s+/g, ' ').slice(0, 50) + '"';
  const report = (rule, element) => found.push(rule + ': ' + where(element));
  const visible = element => element.checkVisibility({ visibilityProperty: true, opacityProperty: true }) && !element.closest('[aria-hidden="true"]');
  const all = selector => [...document.querySelectorAll(selector)].filter(visible);
  const named = element => {
    const ids = element.getAttribute('aria-labelledby');
    if (ids) return ids.split(/\s+/).map(id => document.getElementById(id)?.textContent ?? '').join('').trim();
    const label = element.getAttribute('aria-label')?.trim();
    if (label) return label;
    if (element.labels?.length) return [...element.labels].map(item => item.textContent).join('').trim();
    return '';
  };

  if (!document.documentElement.lang) found.push('no language on the page');
  if (!document.title.trim()) found.push('no title');
  if (all('main').length !== 1) found.push(all('main').length + ' main areas');
  if (all('h1').length !== 1) found.push(all('h1').length + ' first-level headings');
  const seen = new Set();
  for (const { id } of document.querySelectorAll('[id]')) { if (seen.has(id)) found.push('repeated id: ' + id); seen.add(id); }

  let level = 0;
  for (const heading of all('h1,h2,h3,h4,h5,h6')) {
    const next = Number(heading.tagName[1]);
    if (level && next > level + 1) report('heading skips from h' + level + ' to h' + next, heading);
    if (!heading.textContent.trim()) report('empty heading', heading);
    level = next;
  }
  for (const field of all('input:not([type="hidden"]),select,textarea')) if (!named(field)) report('field without a label', field);
  for (const control of all('button,a[href],summary,[role="button"]')) {
    const picture = [...control.querySelectorAll('img[alt],svg[aria-label],svg title')].some(item => (item.getAttribute('alt') ?? item.getAttribute('aria-label') ?? item.textContent).trim());
    if (!named(control) && !control.textContent.trim() && !picture) report('control without a name', control);
  }
  for (const image of all('img:not([alt])')) report('image without a description', image);
  for (const element of all('[aria-labelledby],[aria-describedby],[aria-controls]')) {
    for (const name of ['aria-labelledby', 'aria-describedby']) {
      for (const id of (element.getAttribute(name) ?? '').split(/\s+/).filter(Boolean)) if (!document.getElementById(id)) report(name + ' names nothing (' + id + ')', element);
    }
  }
  for (const element of all('[tabindex]')) if (Number(element.getAttribute('tabindex')) > 0) report('its own tab order', element);

  // Target size, 2.5.8: 24 by 24 CSS pixels, or that much room: a 24-pixel circle on its centre touches no other control.
  const targets = all('button,summary,[role="button"],select,a[href]').map(element => [element, element.getBoundingClientRect()]).filter(([, box]) => box.width);
  const crowded = (element, box) => {
    const [x, y] = [box.x + box.width / 2, box.y + box.height / 2];
    return targets.some(([other, area]) => other !== element && !other.contains(element) && !element.contains(other) &&
      Math.hypot(Math.max(area.left - x, 0, x - area.right), Math.max(area.top - y, 0, y - area.bottom)) < 12);
  };
  for (const [control, box] of targets) {
    if (control.tagName !== 'A' && (box.width < 23.5 || box.height < 23.5) && crowded(control, box)) report('smaller than 24 pixels (' + Math.round(box.width) + 'x' + Math.round(box.height) + ')', control);
  }

  // Contrast, 1.4.3. Text over an image or a gradient is skipped: one colour cannot be measured there.
  const canvas = Object.assign(document.createElement('canvas'), { width: 1, height: 1 }).getContext('2d', { willReadFrequently: true });
  const colour = value => { canvas.clearRect(0, 0, 1, 1); canvas.fillStyle = value; canvas.fillRect(0, 0, 1, 1); const [r, g, b, a] = canvas.getImageData(0, 0, 1, 1).data; return [r, g, b, a / 255]; };
  const over = (top, under) => [0, 1, 2].map(index => top[index] * top[3] + under[index] * (1 - top[3])).concat(1);
  const light = rgb => rgb.slice(0, 3).map(value => value / 255).map(value => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4).reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0);
  const behind = element => {
    const layers = [];
    for (let item = element; item; item = item.parentElement) {
      const style = getComputedStyle(item);
      if (style.backgroundImage !== 'none') return null;
      const layer = colour(style.backgroundColor);
      if (layer[3]) layers.push(layer);
      if (layer[3] === 1) break;
    }
    return layers.reverse().reduce((under, layer) => over(layer, under), [255, 255, 255, 1]);
  };
  const reported = new Set();
  for (const element of all('body *')) {
    if (![...element.childNodes].some(node => node.nodeType === 3 && node.textContent.trim()) || element.closest('svg,noscript,script,style,:disabled')) continue;
    const box = element.getBoundingClientRect();
    if (box.width < 2 || box.height < 2) continue;
    const back = behind(element);
    if (!back) continue;
    const style = getComputedStyle(element);
    const size = parseFloat(style.fontSize);
    const needed = size >= 24 || (size >= 18.66 && Number(style.fontWeight) >= 700) ? 3 : 4.5;
    const [one, two] = [light(over(colour(style.color), back)), light(back)].sort((a, b) => b - a);
    const ratio = (one + 0.05) / (two + 0.05);
    const key = style.color + back + needed;
    if (ratio < needed && !reported.has(key)) { reported.add(key); report('contrast ' + ratio.toFixed(2) + ', needs ' + needed, element); }
  }
  return found;
}
