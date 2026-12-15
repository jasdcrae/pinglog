const systemDark = matchMedia('(prefers-color-scheme: dark)');
function appearance(choice = localStorage.getItem('appearance') || 'auto') {
  document.documentElement.dataset.theme = (choice === 'auto' ? systemDark.matches : choice === 'moon')
    ? 'dark'
    : 'light';
  document
    .querySelectorAll('[data-theme-choice]')
    .forEach((b) => b.setAttribute('aria-pressed', b.dataset.themeChoice === choice));
  if (window.Chart) Object.values(Chart.instances).forEach((c) => c.update('none'));
}
systemDark.addEventListener('change', () => appearance());
appearance();
