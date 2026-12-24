// The agency's name and logo are kept in this browser only. Nothing is uploaded.
const NAME = 'signalops_agency_name';
const LOGO = 'signalops_agency_logo';
const find = id => document.getElementById(id);
const status = find('brand-status');

function store(key, value) {
  try {
    if (value) localStorage.setItem(key, value);
    else localStorage.removeItem(key);
    return true;
  } catch {
    return false;  // Storage is off or full: the value still shows until the page closes.
  }
}

function stored(key) {
  try {
    return localStorage.getItem(key) ?? '';
  } catch {
    return '';
  }
}

function showName() {
  const name = find('agency').value.trim();
  find('prepared-by').textContent = name ? 'by ' + name + ' ' : '';
}

function showLogo(data) {
  const slot = find('logo');
  slot.querySelector('img')?.remove();
  const safe = /^data:image\/(png|jpeg|webp);base64,/.test(data);
  slot.classList.toggle('set', safe);
  slot.querySelector('span').hidden = safe;
  find('clear-logo').hidden = !safe;
  if (!safe) return;
  const image = new Image();
  image.alt = '';
  image.src = data;
  slot.prepend(image);
}

find('print').addEventListener('click', () => window.print());
find('agency').value = stored(NAME);
find('agency').addEventListener('input', () => {
  store(NAME, find('agency').value.trim());
  showName();
});
find('logo-file').addEventListener('change', event => {
  const file = event.target.files[0];
  if (!file) return;
  if (file.size > 1_000_000) {
    status.textContent = 'That image is over 1 MB. Choose a smaller one.';
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    showLogo(reader.result);
    status.textContent = store(LOGO, reader.result) ? 'Your name and logo stay in this browser.' : 'The logo shows now, but this browser could not keep it.';
  };
  reader.readAsDataURL(file);
});
find('clear-logo').addEventListener('click', () => {
  store(LOGO, '');
  find('logo-file').value = '';
  showLogo('');
  find('logo-file').focus();
});
showName();
showLogo(stored(LOGO));
