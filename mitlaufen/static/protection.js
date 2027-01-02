'use strict';

function protectionPanel() {
  const p = state.protection,
    m = state.mail;
  let delivery = 'Ausgeschaltet';
  if (m.unreadable) delivery = 'Zugangsdaten prüfen';
  else if (m.enabled) {
    if (!m.verified) delivery = 'Noch keine bestätigte Adresse';
    else if (m.failure && (!m.success || m.failure > m.success))
      delivery = 'Versandfehler · Kommunikation prüfen';
    else delivery = m.success ? 'Letzter Versand am ' + stamp(m.success) : 'Noch kein erfolgreicher Versand';
  }
  root.insertAdjacentHTML(
    'beforeend',
    `<section class="grid">
    <div class="panel"><h2>Spam-Schutz</h2>
      <p>Der lokale Schutz ist immer aktiv. Für mehr Schutz könnt ihr Cloudflare Turnstile zuschalten.</p>
      <form id="protection">
        ${select(
          'Schutzstufe',
          'mode',
          [
            ['local', 'Standard · Nur lokal'],
            ['auto', 'Erweitert · Bei Auffälligkeiten'],
            ['always', 'Streng · Bei jeder Anmeldung'],
          ],
          p.mode,
        )}
        <div id="cloud-settings">
        <p>Tragt bei Cloudflare den Hostnamen <strong>${esc(p.host)}</strong> ein. Kopiert die beiden Schlüssel aus eurem Widget.</p>
        ${input('Site Key (öffentlich)', 'sitekey', p.sitekey || '', 'text', 'autocomplete="off" spellcheck="false" autocapitalize="none"')}
        ${input('Secret Key (verschlüsselt)', 'secret', '', 'password', 'autocomplete="new-password" ' + (p.configured ? 'placeholder="Unverändert lassen"' : ''))}
        <small>Cloudflare erhält beim Prüfen unter anderem die IP-Adresse und Browserinformationen. Ergänzt eure Datenschutzhinweise. Bei Ausfall kommen betroffene Anmeldungen zur manuellen Prüfung.</small>
        </div>
        <div><button class="primary">Schutz speichern</button></div>
        <small>Änderungen sind bis fünf Minuten nach Anmeldung möglich.</small>
      </form>
    </div>
    <div class="panel"><h2>Systemprüfung</h2>
      <p><strong>Datenbank</strong><br>Verbunden</p>
      <p><strong>E-Mail</strong><br>${esc(delivery)}</p>
      <p><strong>Besucher-IP</strong><br>${p.proxy === null ? 'Direkte Verbindung erkannt' : p.proxy ? esc(p.proxy) : 'Weitergeleitete Adresse erkannt'}</p>
      <p><strong>Lokaler Spam-Schutz</strong><br>Aktiv</p>
      <p><strong>Cloudflare Turnstile</strong><br>${p.mode === 'local' ? 'Ausgeschaltet' : esc(p.error || (p.tested ? 'Erfolgreich getestet am ' + stamp(p.tested) : 'Bitte Funktion testen'))}</p>
      ${p.mode === 'local' ? '' : btn('Funktion testen', 'test-widget') + '<div id="widget-test"></div><small>Testet die gespeicherten Schlüssel. Es wird keine Anmeldung angelegt.</small>'}
    </div>
  </section>`,
  );
  const form = $('#protection');
  function toggle() {
    const local = form.elements.mode.value === 'local';
    $('#cloud-settings').hidden = local;
    form.elements.sitekey.required = !local;
    form.elements.secret.required = !local && !p.configured;
  }
  form.onchange = toggle;
  toggle();
}
async function protect(op, data) {
  const revision = state.protection.revision;
  if (op === 'test') {
    const form = $('#protection');
    if (
      form.elements.secret.value ||
      form.elements.sitekey.value !== state.protection.sitekey ||
      form.elements.mode.value !== state.protection.mode
    )
      throw Error('Bitte die Änderungen zuerst speichern.');
    const check = await checkWidget($('#widget-test'), true);
    data = {
      'cf-turnstile-response': check['cf-turnstile-response'],
      unavailable: check.turnstileUnavailable,
    };
  } else if (data.mode === 'local') {
    data = { mode: 'local' };
  } else {
    data.secret = data.secret.trim();
    data.sitekey = data.sitekey.trim();
  }
  const answer = await api('admin/protection', { ...data, revision, op });
  state.protection = answer.protection;
  if (page !== 'Spam-Schutz') return;
  render(page);
  notify(
    op === 'save'
      ? 'Schutz gespeichert.'
      : answer.protection.error || 'Turnstile funktioniert. Der Testcode war nur einmal verwendbar.',
  );
}
