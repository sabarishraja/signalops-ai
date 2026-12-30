// The run section: the sheet beside the steps shows the step being read. Scrolling back rewinds it.
const stage = document.getElementById('stage');
const steps = [...document.querySelectorAll('#story .steps > li')];

function show(step) {
  stage.dataset.step = step + 1;
  steps.forEach((item, index) => item.classList.toggle('now', index === step));
}

if (stage && steps.length) {
  show(0);
  // On a phone the sheet covers the top of the window, so the line that counts sits lower.
  const line = matchMedia('(max-width: 900px)').matches ? '-72% 0px -27% 0px' : '-52% 0px -47% 0px';
  const watch = new IntersectionObserver(entries => {
    for (const entry of entries) if (entry.isIntersecting) show(steps.indexOf(entry.target));
  }, { rootMargin: line });
  steps.forEach(item => watch.observe(item));
}
