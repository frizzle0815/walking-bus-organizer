'use strict';
// Nur die kurzlebige Prüfseite lädt das externe Skript. Sie enthält keine Formulardaten.
if (parent !== window) {
  const box = document.querySelector('#check');
  const report = (type, value) => parent.postMessage({ type, value }, location.origin);
  const apiScript = document.createElement('script');
  apiScript.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
  apiScript.onerror = () => report('unavailable');
  apiScript.onload = () => {
    try {
      const id = window.turnstile.render(box, {
        sitekey: box.dataset.sitekey,
        action: box.dataset.action,
        size: 'flexible',
        language: 'de',
        retry: 'never',
        'response-field': false,
        callback: (value) => report('verified', value),
        'before-interactive-callback': () => report('interactive'),
        'error-callback': () => {
          report('unavailable');
          return true;
        },
        'timeout-callback': () => report('unavailable'),
        'expired-callback': () => report('unavailable'),
      });
      window.addEventListener('pagehide', () => window.turnstile.remove(id), { once: true });
    } catch {
      report('unavailable');
    }
  };
  document.head.append(apiScript);
}
