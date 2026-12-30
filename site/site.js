const menu = document.querySelector('.menu');
menu.hidden = false;
function toggleMenu(open) {
  menu.setAttribute('aria-expanded', String(open));
}
menu.addEventListener('click', () => toggleMenu(menu.getAttribute('aria-expanded') !== 'true'));
document.addEventListener('click', event => {
  if (!menu.contains(event.target)) toggleMenu(false);
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && menu.getAttribute('aria-expanded') === 'true') {
    toggleMenu(false);
    menu.focus();
  }
});

// Gleiche Frühlingsszene wie in der App, unabhängig vom Standort der Besucher.
globalThis.walkingScene?.render('2026-05-04', {icon: 'clear-day', temperature_c: 16});

const reset = document.querySelector('.reset');
reset.hidden = false;
reset.onclick = () => {
  const phone = document.querySelector('.phone iframe');
  phone.src = 'demo.html';
  phone.scrollIntoView({block: 'nearest'});
};
