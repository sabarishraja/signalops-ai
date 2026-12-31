// The guiding thread: it leaves the board and runs down the margin as the page is read, with a knot at each section and its
// end at the last button. The scroll position alone moves it, so it never runs by itself. The header marks the same place.
const page = document.getElementById('top');
const still = matchMedia('(prefers-reduced-motion: reduce)');
const SVG = 'http://www.w3.org/2000/svg';
const links = [...document.querySelectorAll('.nav nav a[href^="#"]')];
const stops = ['setup', 'how', 'controls', 'accuracy'].map(id => document.getElementById(id)).filter(Boolean);

// ---- The header: a line under the link of the section being read ----------------------------------------------------
const nav = document.querySelector('.nav nav');
const here = Object.assign(document.createElement('span'), { className: 'here' });
here.setAttribute('aria-hidden', 'true');
nav.append(here);
let current = null;

function mark(section) {
  const link = links.find(item => item.hash === '#' + section?.id) ?? null;
  if (link === current) return;
  current = link;
  for (const item of links) item === link ? item.setAttribute('aria-current', 'true') : item.removeAttribute('aria-current');
  underline();
}
function underline() {
  here.style.opacity = current ? 1 : 0;
  if (current) here.style.transform = `translate(${current.offsetLeft}px, ${current.offsetTop + current.offsetHeight - 9}px) scaleX(${current.offsetWidth})`;
}

// ---- The thread in the margin ---------------------------------------------------------------------------------------
const svg = document.createElementNS(SVG, 'svg');
svg.setAttribute('class', 'guide');
svg.setAttribute('aria-hidden', 'true');
page.append(svg);
let parts = [], tip = null;

function shape(tag, name) {
  const item = document.createElementNS(SVG, tag);
  item.setAttribute('class', name);
  svg.append(item);
  return item;
}

function build() {
  svg.replaceChildren();
  parts = []; tip = null;
  underline();
  const base = page.getBoundingClientRect(), first = document.querySelector('.hero .paper:last-child')?.getBoundingClientRect();
  const last = [...page.querySelectorAll('.closing .btn, #sample .btn')][0];
  const lane = (first?.left ?? 0) - 46;
  if (!first || !last || lane < 22) return;  // No margin to run in.
  const spot = (x, y) => ({ x: x - base.left, y: y - base.top });
  const knots = stops.map(section => {
    const box = section.querySelector('h2').getBoundingClientRect(), line = parseFloat(getComputedStyle(section.querySelector('h2')).lineHeight);
    return spot(lane, box.top + line / 2);
  });
  let from = spot(first.left + 24, first.bottom);
  const x = spot(lane, 0).x;
  knots.forEach((knot, index) => {
    const drop = knot.y - from.y, sway = index % 2 ? -9 : 9;
    const lead = index ? `M${x} ${from.y}` : `M${from.x} ${from.y}C${from.x} ${from.y + 74} ${x} ${from.y + 44} ${x} ${from.y + 128}`;
    const top = index ? from.y : from.y + 128;
    // A slack line, then one small loop that closes on the knot.
    add(`${lead}C${x + sway} ${top + (knot.y - top) * 0.3} ${x - sway} ${top + (knot.y - top) * 0.7} ${x} ${knot.y - 30}` +
      `C${x + 2} ${knot.y - 12} ${x + 19} ${knot.y - 12} ${x + 17} ${knot.y - 1}C${x + 15} ${knot.y + 9} ${x + 1} ${knot.y + 8} ${x} ${knot.y}`, from.y, from.y + drop, knot);
    from = knot;
  });
  const goal = last.getBoundingClientRect(), dark = last.closest('.closing'), end = spot(goal.left, goal.top + goal.height / 2);
  if (dark) {  // The last section is dark, so the thread is light there.
    const edge = spot(0, dark.getBoundingClientRect().top).y;
    add(`M${x} ${from.y}C${x + 9} ${from.y + (edge - from.y) * 0.3} ${x - 9} ${from.y + (edge - from.y) * 0.7} ${x} ${edge}`, from.y, edge);
    const low = dark.getBoundingClientRect().bottom - base.top - 26;
    add(`M${x} ${edge}C${x} ${low} ${x + 10} ${low} ${x + 60} ${low}L${end.x - 90} ${low}C${end.x - 40} ${low} ${end.x - 40} ${end.y} ${end.x} ${end.y}`, edge, end.y + 40, end, 'light');
  } else {
    add(`M${x} ${from.y}C${x + 9} ${from.y + (end.y - from.y) * 0.3} ${x - 9} ${from.y + (end.y - from.y) * 0.6} ${x} ${end.y - 40}C${x} ${end.y - 10} ${x + 12} ${end.y} ${end.x} ${end.y}`, from.y, end.y, end);
  }
  tip = shape('circle', 'tip');
  tip.setAttribute('r', 3.5);
  draw();
}

function add(path, top, bottom, knot, tone = '') {
  const line = shape('path', tone);
  line.setAttribute('d', path);
  const part = { line, top, bottom, length: line.getTotalLength(), knot: null };
  line.style.strokeDasharray = `${part.length} ${part.length + 10}`;
  if (knot) {
    part.knot = shape('circle', 'knot ' + tone);
    part.knot.setAttribute('cx', knot.x); part.knot.setAttribute('cy', knot.y); part.knot.setAttribute('r', 5);
  }
  parts.push(part);
}

function draw() {
  asked = 0;
  const room = document.documentElement.scrollHeight - innerHeight, top = page.getBoundingClientRect().top;
  // The tip is a little below the middle of the window, and reaches the bottom of it at the bottom of the page.
  const read = innerHeight * (0.56 + 0.44 * Math.min(1, Math.max(0, scrollY / (room || 1)) ** 4));
  const passed = stops.filter(section => section.getBoundingClientRect().top < innerHeight * 0.45);
  const after = stops.at(-1)?.getBoundingClientRect().bottom < innerHeight * 0.45;
  mark(after ? null : passed.at(-1));
  if (!parts.length) return;
  const head = still.matches ? Infinity : read - top;
  let point = null;
  for (const part of parts) {
    const share = Math.min(1, Math.max(0, (head - part.top) / (part.bottom - part.top)));
    part.line.style.strokeDashoffset = part.length * (1 - share);
    part.line.style.opacity = share ? 1 : 0;
    part.knot?.classList.toggle('tied', share === 1);
    if (share > 0 && share < 1) point = part.line.getPointAtLength(part.length * share);
    if (point && share > 0) tip.classList.toggle('light', part.line.classList.contains('light'));
  }
  tip.style.opacity = point ? 1 : 0;
  if (point) { tip.setAttribute('cx', point.x); tip.setAttribute('cy', point.y); }
}

let asked = 0;
const ask = () => { asked ||= requestAnimationFrame(draw); };
addEventListener('scroll', ask, { passive: true });
new ResizeObserver(build).observe(page);
document.fonts?.ready.then(build);
