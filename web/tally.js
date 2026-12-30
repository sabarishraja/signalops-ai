// The accuracy squares: they fill in when they are first seen, and two buttons show real examples from the unseen set.
const tally = document.getElementById('tally');

if (tally) {
  const squares = [...tally.querySelectorAll('.squares > i')], example = document.getElementById('example');
  squares.forEach((item, index) => item.style.setProperty('--i', index));
  document.getElementById('examples').hidden = false;

  const at = { missed: -1, wrong: -1 };
  const said = { missed: 'It missed', wrong: 'It wrongly saw' };
  function show(item, kind) {
    squares.forEach(square => square.classList.toggle('shown', square === item));
    const quote = document.createElement('q');
    quote.textContent = item.dataset.text;
    example.replaceChildren(`${said[kind]} “${item.dataset.signal}” here: `, quote);
  }
  tally.addEventListener('click', event => {
    const kind = event.target.closest('[data-show]')?.dataset.show;
    if (!kind) return;
    const those = squares.filter(square => square.classList.contains(kind));
    at[kind] = (at[kind] + 1) % those.length;
    show(those[at[kind]], kind);
  });

  if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
    tally.classList.add('waiting');
    const watch = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) return;
      tally.classList.remove('waiting');
      watch.disconnect();
    }, { threshold: 0.6 });
    watch.observe(tally.querySelector('.squares'));
  }
}
