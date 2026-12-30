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

// Nur die Beispielstation. Keine Verbindung zu einer echten Walking-Bus-Gruppe.
const station = document.querySelector('.station');
const statusText = station.querySelector('[role="status"]');
const reset = station.querySelector('.reset');
const children = Array.from(station.querySelectorAll('.kids > div'), row => {
  const [arrival, signup] = row.querySelectorAll('button');
  const initial = !row.classList.contains('absent');
  const child = { row, arrival, signup, initial, registered: initial, here: false };
  arrival.addEventListener('click', () => {
    child.here = !child.here;
    render();
  });
  signup.addEventListener('click', () => {
    child.registered = !child.registered;
    child.here = false;
    render();
  });
  return child;
});

function render() {
  let total = 0;
  let present = 0;
  for (const {row, arrival, signup, registered, here} of children) {
    total += Number(registered);
    present += Number(here);
    row.classList.toggle('absent', !registered);
    row.classList.toggle('arrived', here);
    arrival.disabled = !registered;
    arrival.setAttribute('aria-pressed', String(here));
    arrival.setAttribute('aria-label', arrival.textContent + ' ist da');
    signup.disabled = false;
    signup.textContent = registered ? '✓' : '×';
    signup.setAttribute('aria-label', arrival.textContent + (registered ? ' abmelden' : ' anmelden'));
  }
  const ready = total > 0 && total === present;
  station.classList.toggle('ready', ready);
  statusText.textContent = ready ? 'Alle da! Los geht’s.' :
    total === 0 ? 'Keine Zusagen' : present + ' von ' + total + (total === 1 ? ' Kind da' : ' Kindern da');
}
reset.disabled = false;
reset.addEventListener('click', () => {
  for (const child of children) {
    child.registered = child.initial;
    child.here = false;
  }
  render();
});
render();
