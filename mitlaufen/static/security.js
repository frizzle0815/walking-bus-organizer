'use strict';
let enrolling = false;
function login(invited = false) {
  $('#nav').innerHTML = '';
  root.innerHTML = `<section class="panel narrow"><div class="eyebrow">Organisation</div><h1>${invited ? 'Zugang einrichten' : 'Willkommen zurück!'}</h1>
 <form id="login">${invited ? input('Einladungscode', 'invite', '', 'text', 'required') : input('Benutzername', 'name', '', 'text', 'required autocomplete="username"')}
 ${input(invited ? 'Neues Passwort · mindestens 12 Zeichen' : 'Passwort', 'password', '', 'password', 'required autocomplete="' + (invited ? 'new' : 'current') + '-password"')}
 <button class="primary">Weiter →</button></form>
 ${btn(invited ? 'Zur Anmeldung' : 'Ich habe eine Einladung', invited ? 'login' : 'claim', 'link')}</section>`;
}
function factors(result) {
  enrolling = result.stage === 'setup';
  root.innerHTML = `<section class="panel narrow"><div class="eyebrow">Zweiter Faktor</div><h2>${enrolling ? 'Zugang absichern' : 'Anmeldung bestätigen'}</h2>
 ${result.keys || enrolling ? btn(enrolling ? 'Passkey einrichten' : 'Mit Passkey bestätigen', 'passkey', 'primary big') + '<p>Verwende z. B. Face ID, Fingerabdruck oder deine Geräte-PIN.</p>' : ''}
 ${enrolling ? btn('Authenticator-App einrichten', 'totp') : `<form id="code">${input(result.totp ? 'Authenticator- oder Wiederherstellungscode' : 'Wiederherstellungscode', 'code', '', 'text', 'required autocomplete="one-time-code"')}<button>Code bestätigen</button></form>`}
 ${btn('Zurück', 'logout', 'link')}</section>`;
}
function securityView() {
  const a = state.admin;
  return `<section class="grid"><div class="panel"><h2>Meine Sicherheit</h2><p>${esc(a.name)} · Änderungen bis fünf Minuten nach Anmeldung möglich.</p>
 <h3>Passkeys</h3>${a.keys.map((k) => `<div class="bar">${esc(k.name)}${btn('Umbenennen', 'rename', 'link', k.id)}${btn('Entfernen', 'remove', 'link', k.id)}</div>`).join('')}
 ${btn('+ Passkey hinzufügen', 'passkey', 'primary')}
 <h3>Authenticator-App</h3>${a.totp ? btn('Entfernen', 'removeTotp') : btn('Einrichten', 'totp')}
 <h3>${a.codes} Wiederherstellungscodes verfügbar</h3>${btn('Neue Codes erzeugen', 'codes')}
 <details><summary>Passwort ändern</summary><form id="password">${input('Neues Passwort', 'password', '', 'password', 'required minlength="12"')}<button>Ändern</button></form></details></div>
 <div class="panel"><h2>Organisationsteam</h2>${state.admins.map((u) => `<div class="bar">${esc(u.name)} · ${!u.active ? 'Deaktiviert' : u.invited ? 'Eingeladen' : 'Aktiv'}${u.active && u.id !== a.id ? btn('Deaktivieren', 'disable', 'link', u.id) : ''}</div>`).join('')}
 <form id="invite">${input('Neuer Benutzername', 'name', '', 'text', 'required')}<button>Einladung erstellen</button></form></div></section>`;
}
const decode = (s) => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));
const encode = (bytes) =>
  btoa(String.fromCharCode(...new Uint8Array(bytes)))
    .replace(/\+/g, '-')
    .replace(/\//g, '_')
    .replace(/=+$/, '');
async function passkey() {
  if (!window.PublicKeyCredential)
    throw Error('Dieser Browser unterstützt keine Passkeys. Bitte die Authenticator-App verwenden.');
  const create = enrolling || !!state.admin;
  const name = create ? prompt('Name für den Passkey', 'Mein Gerät') : '';
  if (create && !name) return;
  const o = await api('factor/start', { method: 'passkey' });
  o.challenge = decode(o.challenge);
  if (o.user) o.user.id = decode(o.user.id);
  for (const k of o.allowCredentials || o.excludeCredentials || []) k.id = decode(k.id);
  const c = await navigator.credentials[create ? 'create' : 'get']({ publicKey: o });
  const r = c.response;
  const response = { clientDataJSON: encode(r.clientDataJSON) };
  if (create) response.attestationObject = encode(r.attestationObject);
  else
    Object.assign(response, {
      authenticatorData: encode(r.authenticatorData),
      signature: encode(r.signature),
      userHandle: r.userHandle ? encode(r.userHandle) : null,
    });
  await verified({ credential: { id: c.id, rawId: encode(c.rawId), type: c.type, response }, name });
}
function showCodes(codes) {
  popup(
    'Wiederherstellungscodes',
    `<p>Jeder Code gilt einmal. Speichere diese Liste jetzt getrennt von deinem Gerät. Bisherige Codes sind ungültig.</p><pre>${codes.join('\n')}</pre>${btn('Gesichert', 'close', 'primary')}`,
  );
}
async function verified(data) {
  const r = await api('factor/finish', data);
  modal.close();
  enrolling = false;
  await reload(state.admin ? 'Sicherheit' : 'Interessenten');
  if (r.codes) showCodes(r.codes);
}
async function authAction(op, id, data = {}) {
  if (op === 'claim' || op === 'login') return login(op === 'claim');
  if (op === 'logout') {
    await api('logout', {});
    location.reload();
    return;
  }
  if (op === 'passkey') return passkey();
  if (op === 'totp') {
    const r = await api('factor/start', { method: 'totp' });
    popup(
      'Authenticator einrichten',
      `<p>Scanne diesen QR-Code in deiner Authenticator-App oder gib den Schlüssel ein.</p><img width="220" src="data:image/png;base64,${r.qr}" alt="TOTP QR-Code"><pre>${esc(r.secret)}</pre><form id="code">${input('Sechsstelliger Code', 'code', '', 'text', 'required inputmode="numeric"')}<button>Bestätigen</button></form>`,
    );
    return;
  }
  if (op === 'rename') {
    data.name = prompt('Neuer Name');
    if (!data.name) return;
  }
  if (['disable', 'remove', 'removeTotp', 'codes'].includes(op) && !confirm('Änderung wirklich durchführen?'))
    return;
  const result = await api('admin/security', { op, id, ...data });
  await reload('Sicherheit');
  if (result.codes) showCodes(result.codes);
  if (result.invite)
    popup(
      'Einladung',
      `<p>Gib der Person den Benutzernamen und diesen einmaligen Code über einen sicheren Weg. Der Code gilt 24 Stunden unter „Ich habe eine Einladung“.</p><pre>${esc(result.invite)}</pre>`,
    );
}
