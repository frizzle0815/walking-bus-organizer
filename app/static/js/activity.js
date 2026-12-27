        // Nur sichtbare Nutzung zählt. SSE, Timer und Push ändern last_used nicht.
        (() => {
            let lastReport = 0;
            let pending = false;
            async function reportActivity() {
                if (document.visibilityState !== 'visible' || pending ||
                    Date.now() - lastReport < 60000) return;
                pending = true;
                try {
                    const token = await tokenManager.getToken();
                    if (!token) return;
                    const response = await fetch('/api/auth-activity', {
                        method: 'POST',
                        headers: { Authorization: 'Bearer ' + token }
                    });
                    if (!response.ok) return;
                    const data = await response.json();
                    if (data.new_auth_token) await tokenManager.storeToken(data.new_auth_token);
                    lastReport = Date.now();
                } catch (error) {
                    console.warn('Aktivität konnte nicht gespeichert werden', error);
                } finally {
                    pending = false;
                }
            }
            window.addEventListener('pageshow', reportActivity);
            document.addEventListener('visibilitychange', reportActivity);
            for (const event of ['pointerdown', 'keydown', 'wheel']) {
                document.addEventListener(event, reportActivity, { passive: true });
            }
        })();
