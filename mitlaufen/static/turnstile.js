'use strict';
function checkWidget(box, test = false) {
  return new Promise((resolve, reject) => {
    const frame = document.createElement('iframe');
    frame.title = 'Cloudflare Turnstile';
    frame.className = 'turnstile-frame';
    frame.src = '/turnstile-widget' + (test ? '?test=1' : '');
    const status = document.createElement('small');
    status.setAttribute('role', 'status');
    status.textContent = 'Sicherheitsprüfung läuft …';
    let timeout;
    function finish(answer) {
      clearTimeout(timeout);
      window.removeEventListener('message', receive);
      modal.removeEventListener('close', cancel);
      observer.disconnect();
      frame.remove();
      status.remove();
      if (answer) resolve(answer);
      else reject(new DOMException('Prüfung abgebrochen.', 'AbortError'));
    }
    function cancel() {
      finish(null);
    }
    function wait(ms) {
      clearTimeout(timeout);
      timeout = setTimeout(() => finish({ turnstileUnavailable: true }), ms);
    }
    function receive(event) {
      if (event.origin !== location.origin || event.source !== frame.contentWindow) return;
      const { type, value } = event.data || {};
      if (type === 'interactive') {
        status.textContent = 'Bitte schließe die Sicherheitsprüfung ab.';
        wait(120000);
      }
      if (type === 'verified') finish({ 'cf-turnstile-response': value });
      if (type === 'unavailable') finish({ turnstileUnavailable: true });
    }
    const observer = new MutationObserver(() => {
      if (!frame.isConnected) cancel();
    });
    observer.observe(root, { childList: true, subtree: true });
    if (!test) {
      observer.observe(modal, { childList: true, subtree: true });
      modal.addEventListener('close', cancel, { once: true });
    }
    window.addEventListener('message', receive);
    wait(15000);
    box.replaceChildren(status, frame);
    frame.scrollIntoView({ block: 'nearest' });
  });
}
