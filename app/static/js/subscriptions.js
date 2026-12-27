document.getElementById('sendBroadcast').addEventListener('click', async () => {
    const message = document.getElementById('broadcastMessage').value.trim();
    const target = document.getElementById('broadcastTarget').value;

    if (!message) {
        alert('Bitte geben Sie eine Nachricht ein');
        return;
    }

    try {
        const response = await fetchWithAuth('/api/notifications/broadcast', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                message,
                target_bus_id: target === 'all' ? null : parseInt(target)
            })
        });

        if (response.ok) {
            alert('Nachricht wurde gesendet');
            document.getElementById('broadcastMessage').value = '';
        } else {
            throw new Error('Fehler beim Senden der Nachricht');
        }
    } catch (error) {
        alert('Fehler beim Senden der Nachricht');
        console.error(error);
    }
});

document.querySelectorAll('.delete-subscription').forEach(button => {
    button.addEventListener('click', async (e) => {
        const button = e.target.closest('button');
        const endpoint = button.dataset.endpoint;
        const tokenIdentifier = button.dataset.token;

        console.log('Deleting subscription:', {
            endpoint,
            tokenIdentifier
        });

        if (confirm('Möchten Sie diese pausierte Geräteregistrierung wirklich löschen?')) {
            try {
                const response = await fetchWithAuth(`/api/notifications/subscription`, {
                    method: 'DELETE',
                    headers: {
                        'Content-Type': 'application/json'
                    },
                    body: JSON.stringify({
                        endpoint: endpoint,
                        token_identifier: tokenIdentifier,
                        complete_removal: true,
                        user_initiated: true
                    })
                });

                if (response.ok) {
                    window.location.reload();
                } else {
                    throw new Error('Fehler beim Löschen der Subscription');
                }
            } catch (error) {
                alert('Fehler beim Löschen der Subscription');
                console.error(error);
            }
        }
    });
});
