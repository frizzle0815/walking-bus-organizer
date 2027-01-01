'use strict';

function mailPanel() {
  const m = state.mail;
  return `<section class="panel" id="mail-panel">
  <div class="bar"><h2>E-Mail bei neuen Anmeldungen</h2><strong>${m.enabled ? 'Aktiv' : 'Aus'}</strong></div>
  <p>Alle aktiven Admins mit bestätigter Adresse erhalten einen Hinweis mit Schule, Zeitpunkt und Link zum Adminbereich. Namen und Kontaktdaten der Familien bleiben in der App.</p>
  ${m.unreadable ? '<p class="field-error">SMTP-Daten nicht lesbar. Bitte den Registrierungsschlüssel prüfen oder die Zugangsdaten neu speichern.</p>' : ''}
  <details ${m.configured ? '' : 'open'}><summary>SMTP einrichten</summary>
  <form id="smtp">
    <small>Änderungen sind bis fünf Minuten nach Anmeldung möglich. Die Zugangsdaten werden verschlüsselt gespeichert.</small>
    <div class="grid">
    ${input('SMTP-Server', 'host', m.host, 'text', 'required placeholder="smtp.beispiel.de"')}
    ${select(
      'Port und Verschlüsselung',
      'port',
      [
        [587, '587 · STARTTLS'],
        [465, '465 · TLS'],
      ],
      m.port,
    )}
    ${input('Benutzername', 'username', m.username, 'text', 'required autocomplete="off"')}
    ${input('SMTP-Passwort', 'password', '', 'password', 'autocomplete="new-password" ' + (m.configured ? 'placeholder="Unverändert lassen"' : 'required'))}
    ${input('Absenderadresse', 'sender', m.sender, 'email', 'required')}
    ${input('Absendername', 'name', m.name, 'text', 'required maxlength="100"')}
    </div>
    ${tick('Benachrichtigungen aktivieren', 'enabled', m.enabled)}
    <div><button class="primary">SMTP speichern</button></div>
  </form></details>
  ${
    m.configured
      ? `<div class="grid">
  <div><h3>Meine E-Mail-Adresse</h3>
  ${
    m.address
      ? `<strong>${esc(m.address)} · bestätigt</strong>
    <div class="actions">${btn('Testmail senden', 'mail-test')}${btn('Adresse entfernen', 'mail-remove', 'link')}</div>`
      : '<small>Hinterlege eine Adresse und bestätige sie mit dem Code aus der E-Mail.</small>'
  }
  <details ${m.address && !m.pending ? '' : 'open'}><summary>${m.address ? 'Adresse ändern' : 'Adresse bestätigen'}</summary>
  <form id="verify-email">${input('Meine Adresse', 'address', m.pending || '', 'email', 'required autocomplete="email"')}<button>Code anfordern</button></form>
  ${m.pending ? `<form id="confirm-email">${input('Bestätigungscode · 15 Minuten gültig', 'code', '', 'text', 'inputmode="numeric" pattern="[0-9]{8}" required autocomplete="one-time-code"')}<button class="primary">Code bestätigen</button></form>` : ''}</details></div>
  <div><h3>Versandstatus</h3>
  <p>${m.verified} bestätigte Adressen · ${m.queued} ausstehend</p>
  <small>Letzter Versand · ${m.success ? stamp(m.success) : 'Noch keiner'}</small>
  ${m.failure ? `<small>Letzter Fehler · ${stamp(m.failure)}<br>${esc(m.error)}</small>` : ''}
  ${!m.verified && m.enabled ? '<p class="field-error">Noch keine bestätigte Empfängeradresse.</p>' : ''}</div></div>`
      : ''
  }
  </section>`;
}
async function mailAction(op, data = {}) {
  if (op === 'remove' && !confirm('Eigene Adresse und ausstehende Benachrichtigungen entfernen?')) return;
  if (op === 'save') {
    data.port = Number(data.port);
    data.revision = state.mail.revision;
  }
  const result = await api('admin/mail', { ...data, op });
  state.mail = result.mail;
  $('#mail-panel').outerHTML = mailPanel();
  notify(
    {
      save: 'SMTP gespeichert.',
      verify: 'Bestätigungscode verschickt.',
      confirm: 'Adresse bestätigt.',
      test: 'Testmail verschickt.',
      remove: 'Adresse entfernt.',
    }[op],
  );
}
