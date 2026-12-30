// The board on the front page: a thread runs from each draft line to the sentence that backs it. The line with no source has
// a thread with nothing at its end. Ropes are points joined by sticks (Verlet integration). They sleep when still.
const board = document.getElementById('board');
const still = matchMedia('(prefers-reduced-motion: reduce)');
const narrow = matchMedia('(max-width: 900px)');
const SVG = 'http://www.w3.org/2000/svg';
const POINTS = 20, GRAVITY = 0.42, DRAG = 0.972, STIFF = 14, LOOSE = 118;
const RESTING = 'Nothing backs it. Fix it, or confirm it yourself.';
const ease = t => 1 - (1 - t) ** 3;
const wait = ms => new Promise(done => setTimeout(done, ms));

function shape(tag, name, parent) {
  const item = document.createElementNS(SVG, tag);
  item.setAttribute('class', name);
  parent.append(item);
  return item;
}

function start() {
  const svg = shape('svg', 'threads', board);
  svg.setAttribute('aria-hidden', 'true');
  const verdict = document.getElementById('verdict'), look = document.getElementById('look');
  const threads = [['page', 'src'], ['profile', 'sel'], ['none', 'none']].map(([key, kind]) => ({
    key, kind, line: board.querySelector(`[data-line="${key}"]`), fact: document.getElementById('fact-' + key),
    yarn: shape('path', 'yarn ' + kind, svg), core: shape('path', 'core', svg), from: shape('circle', 'dot', svg), to: shape('circle', kind === 'none' ? 'knob' : 'dot', svg),
    points: [], reach: 0, end: null, length: LOOSE,
  }));
  const loose = threads[2];
  let subject = 'a Series C';  // What the unsupported line is about, until a visitor writes their own.
  const grab = shape('circle', 'grab', svg);
  grab.setAttribute('r', 26);
  let frame = 0, calm = 0, held = false, busy = false, seen = true;

  /** Where a thread leaves its line and where it should arrive, in the board's own coordinates. */
  function place() {
    const base = board.getBoundingClientRect();
    threads.forEach((thread, index) => {
      const line = thread.line.querySelector('.line').getBoundingClientRect(), box = board.querySelector('.draft').getBoundingClientRect();
      thread.start = { x: box.left - base.left, y: line.top - base.top + 15 };
      if (thread.fact) {
        const fact = thread.fact.closest('.paper').getBoundingClientRect(), words = thread.fact.getBoundingClientRect();
        thread.goal = { x: (narrow.matches ? fact.left : fact.right) - base.left, y: words.top - base.top + (narrow.matches ? 14 : words.height / 2) };
        thread.lane = 16 - index * 11;
        if (thread === loose) thread.goal.y += narrow.matches ? 18 : 17;  // Beside the thread that is already tied there.
      }
    });
  }

  const tied = thread => thread.fact && thread.reach >= 1;
  function lay(thread) {  // Points on a straight line, from which the rope settles.
    const end = thread.end ?? thread.start;
    thread.points = Array.from({ length: POINTS }, (_, index) => {
      const at = index / (POINTS - 1), x = thread.start.x + (end.x - thread.start.x) * at, y = thread.start.y + (end.y - thread.start.y) * at;
      return { x, y, px: x, py: y };
    });
  }

  function step(thread) {
    const { points } = thread, last = points.length - 1, fixed = thread.end;
    for (const point of points) {
      const dx = (point.x - point.px) * DRAG, dy = (point.y - point.py) * DRAG;
      point.px = point.x; point.py = point.y;
      point.x += dx; point.y += dy + GRAVITY;
    }
    const span = fixed ? Math.hypot(fixed.x - thread.start.x, fixed.y - thread.start.y) : 0;
    const rest = (fixed ? Math.max(span * 1.09, thread === loose ? LOOSE : 0) : LOOSE) / last;
    for (let pass = 0; pass < STIFF; pass++) {
      Object.assign(points[0], thread.start);
      if (fixed) Object.assign(points[last], fixed);
      for (let index = 0; index < last; index++) {
        const a = points[index], b = points[index + 1], dx = b.x - a.x, dy = b.y - a.y, far = Math.hypot(dx, dy) || 0.01;
        const pull = (far - rest) / far, first = index === 0, end = fixed && index + 1 === last;
        const left = first ? 0 : end ? 1 : 0.5, right = end ? 0 : first ? 1 : 0.5;
        a.x += dx * pull * left; a.y += dy * pull * left;
        b.x -= dx * pull * right; b.y -= dy * pull * right;
      }
    }
    return Math.max(...points.map(point => Math.abs(point.x - point.px) + Math.abs(point.y - point.py)));
  }

  function draw(thread) {
    let path;
    const { points, start: from } = thread;
    if (narrow.matches && thread.fact) {  // Stacked: the thread runs down the margin instead of hanging across the text.
      const { goal, lane } = thread;
      path = `M${from.x} ${from.y}C${lane - 8} ${from.y} ${lane} ${from.y - 10} ${lane} ${from.y - 36}L${lane} ${goal.y + 36}C${lane} ${goal.y + 10} ${lane - 8} ${goal.y} ${goal.x} ${goal.y}`;
      for (const item of [thread.yarn, thread.core]) { item.setAttribute('pathLength', 1); item.style.strokeDasharray = `${thread.reach} 1.1`; item.style.opacity = thread.reach ? 1 : 0; }
      thread.to.style.opacity = tied(thread) ? 1 : 0;
      put(thread.to, goal, 4);
    } else {
      for (const item of [thread.yarn, thread.core]) { item.removeAttribute('pathLength'); item.style.strokeDasharray = ''; item.style.opacity = 1; }
      path = `M${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`;
      for (let index = 1; index < points.length - 1; index++) {
        const a = points[index], b = points[index + 1];
        path += `Q${a.x.toFixed(1)} ${a.y.toFixed(1)} ${((a.x + b.x) / 2).toFixed(1)} ${((a.y + b.y) / 2).toFixed(1)}`;
      }
      const end = points.at(-1);
      path += `L${end.x.toFixed(1)} ${end.y.toFixed(1)}`;
      thread.to.style.opacity = 1;
      put(thread.to, end, thread === loose ? 7 : 4);
      if (thread === loose) put(grab, end);
    }
    put(thread.from, from, 4);
    thread.yarn.setAttribute('d', path);
    thread.core.setAttribute('d', path);
  }
  function put(circle, at, size) {
    circle.setAttribute('cx', at.x.toFixed(1)); circle.setAttribute('cy', at.y.toFixed(1));
    if (size) circle.setAttribute('r', size);
  }

  let before = 0, owed = 0;
  function tick(time) {
    owed = Math.min(owed + (time - (before || time - 16)), 50);  // The same speed on a 60 Hz and a 120 Hz screen.
    before = time;
    let moved = calm < 40 ? 0 : 1;
    while (owed >= 16) { owed -= 16; moved = Math.max(0, ...threads.map(step)); calm = moved < 0.06 + GRAVITY * 0.2 && !held && !busy ? calm + 1 : 0; }
    threads.forEach(draw);
    frame = calm < 40 && seen ? requestAnimationFrame(tick) : 0;
  }
  function wake() {
    calm = 0;
    if (!frame && seen && !still.matches) { before = 0; frame = requestAnimationFrame(tick); }
  }
  /** Without motion: settle everything at once and draw it. */
  function settle() {
    for (let turn = 0; turn < 260; turn++) threads.forEach(step);
    threads.forEach(draw);
  }

  /** Carry a thread's end to a place. */
  function carry(thread, to, ms) {
    if (still.matches) { thread.end = { ...to }; thread.reach = 1; settle(); return Promise.resolve(); }
    const from = { ...(thread.end ?? thread.points.at(-1)) };
    return new Promise(done => {
      let begun = 0;
      const move = time => {
        begun ||= time;
        const at = Math.min((time - begun) / ms, 1), eased = ease(at);
        thread.reach = eased;
        thread.end = { x: from.x + (to.x - from.x) * eased, y: from.y + (to.y - from.y) * eased - Math.sin(at * Math.PI) * 26 };
        wake();
        at < 1 ? requestAnimationFrame(move) : done();
      };
      requestAnimationFrame(move);
    });
  }

  const papers = [...board.querySelectorAll('.paper')];
  const nameOf = paper => paper.dataset.paper === 'page' ? 'The stored page' : 'Your profile';
  function edge(paper) {
    const base = board.getBoundingClientRect(), box = paper.getBoundingClientRect();
    return { x: (narrow.matches ? box.left + 6 : box.right) - base.left, y: box.top - base.top + box.height * 0.72 };
  }
  function refuse(paper) {
    paper.classList.remove('asked');
    void paper.offsetWidth;  // Restart the shake.
    paper.classList.add('asked');
    verdict.textContent = nameOf(paper) + (subject ? ` says nothing about ${subject}.` : ' does not back this line.');
  }
  function drop() {
    loose.end = null;
    wake();
    if (still.matches) settle();
  }

  /** The loose thread asks both sources, is turned down twice and falls. */
  async function search() {
    for (const paper of papers) {
      await carry(loose, edge(paper), 460);
      refuse(paper);
      await wait(620);
    }
    drop();
    verdict.textContent = `Neither source ${subject ? 'mentions ' + subject : 'backs it'}, so the line stays marked. Fix it, or confirm it yourself.`;
  }
  async function alone(work) {
    if (busy) return;
    busy = true;
    for (const button of [look, send]) button.setAttribute('aria-disabled', 'true');
    try { await work(); } finally {
      busy = false;
      for (const button of [look, send]) button.removeAttribute('aria-disabled');
    }
  }

  // A visitor's own line. The server's checker labels it, and the thread shows what it found.
  const own = document.getElementById('own'), field = document.getElementById('own-line'), send = own.querySelector('[type="submit"]');
  const chip = document.getElementById('own-chip'), words = document.getElementById('own-text');
  const LABEL = { evidence: ['src', 'Source'], seller: ['sel', 'Seller claim'], ask: ['plain', 'Question'], unsupported: ['no', 'No source'] };
  const FOUND = { evidence: 'The stored page backs it.', seller: 'Your profile backs it. It is marked as your claim, not as a fact.', ask: 'It claims nothing, so it needs no source.' };

  function untie() {
    loose.fact = null;
    loose.reach = 0;
    loose.end = null;
    loose.yarn.setAttribute('class', 'yarn none');
    svg.classList.remove('all-tied', 'no-loose');
    place();
    if (narrow.matches || still.matches) lay(loose);
  }

  async function judge() {
    const line = field.value.trim();
    if (!line) return;
    let result;
    try {
      const answer = await fetch('/api/try-line', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ line }) });
      if (!answer.ok) throw new Error();
      result = await answer.json();
    } catch {
      verdict.textContent = 'The checker did not answer. Try again.';
      return;
    }
    untie();
    subject = '';
    const [kind, label] = LABEL[result.kind];
    look.hidden = result.kind !== 'unsupported';
    chip.className = 'chip chip-' + (kind === 'no' ? 'no' : 'wait');
    chip.textContent = kind === 'no' ? label : 'Checking';
    words.className = kind === 'no' ? 'mark-no' : '';
    words.textContent = line;
    place();
    if (result.kind === 'unsupported') { await search(); return; }
    if (result.source) {
      loose.fact = document.getElementById('fact-' + result.source);
      loose.yarn.setAttribute('class', 'yarn ' + kind);
      svg.classList.add('all-tied');
      place();
      await carry(loose, loose.goal, 620);
    } else svg.classList.add('no-loose');
    chip.className = 'chip chip-' + kind;
    chip.textContent = label;
    words.className = kind === 'plain' ? '' : 'mark-' + kind + ' fresh';
    verdict.textContent = FOUND[result.kind];
  }

  look.addEventListener('click', () => alone(search));
  own.addEventListener('submit', event => { event.preventDefault(); alone(judge); });
  own.addEventListener('click', event => {
    const line = event.target.closest('[data-try]')?.dataset.try;
    if (!line || busy) return;
    field.value = line;
    alone(judge);
  });

  grab.addEventListener('pointerdown', event => {
    if (busy || loose.fact) return;
    held = true;
    grab.setPointerCapture(event.pointerId);
    grab.classList.add('held');
    verdict.textContent = 'Drag it to a source.';
    follow(event);
  });
  function follow(event) {
    const base = board.getBoundingClientRect();
    loose.end = { x: event.clientX - base.left, y: event.clientY - base.top };
    wake();
    if (still.matches) settle();
  }
  function release(event) {
    if (!held) return;
    held = false;
    grab.classList.remove('held');
    const paper = papers.find(item => {
      const box = item.getBoundingClientRect();
      return event.clientX > box.left - 12 && event.clientX < box.right + 12 && event.clientY > box.top - 12 && event.clientY < box.bottom + 12;
    });
    paper ? refuse(paper) : verdict.textContent = RESTING;
    drop();
  }
  grab.addEventListener('pointermove', event => held && follow(event));
  grab.addEventListener('pointerup', release);
  grab.addEventListener('pointercancel', release);

  // A pointer passing close by brushes the threads.
  board.addEventListener('pointermove', event => {
    if (held || busy || narrow.matches || still.matches || event.pointerType !== 'mouse') return;
    const base = board.getBoundingClientRect(), x = event.clientX - base.left, y = event.clientY - base.top;
    for (const { points } of threads) for (const point of points) {
      if (Math.hypot(point.x - x, point.y - y) > 26) continue;
      point.px -= Math.max(-3, Math.min(3, event.movementX * 0.12));
      point.py -= Math.max(-3, Math.min(3, event.movementY * 0.12));
      wake();
    }
  });

  function arrange() {
    place();
    for (const thread of threads) if (tied(thread)) thread.end = { ...thread.goal };
    if (still.matches || !threads[0].points.length) threads.forEach(lay);
    if (still.matches) settle(); else { threads.forEach(draw); wake(); }
  }

  async function play() {
    board.classList.replace('waiting', 'live');
    for (const thread of threads.slice(0, 2)) {
      await carry(thread, thread.goal, 620);
      thread.fact.classList.add('tied');
      await wait(260);
    }
    if (loose.end || busy || held) return;
    const reach = narrow.matches ? { x: loose.start.x - 14, y: loose.start.y + 40 } : { x: loose.start.x - 150, y: loose.start.y - 70 };  // It looks, and finds nothing.
    await carry(loose, reach, 520);
    if (!busy && !held) drop();
  }

  look.hidden = own.hidden = false;
  arrange();
  new ResizeObserver(arrange).observe(board);
  document.fonts?.ready.then(arrange);
  if (still.matches) {
    for (const thread of threads.slice(0, 2)) { thread.reach = 1; thread.end = { ...thread.goal }; lay(thread); }
    settle();
  } else {
    board.classList.add('waiting');
    let played = false;
    new IntersectionObserver(([entry]) => {
      seen = entry.isIntersecting;
      if (seen) wake();
      if (seen && !played) { played = true; setTimeout(play, 350); }
    }, { threshold: 0.15 }).observe(board);
  }
}

if (board) start();
