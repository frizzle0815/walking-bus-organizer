document.getElementById('sendBroadcast').addEventListener('click', async () => {
    const message = document.getElementById('broadcastMessage').value.trim();
    const target = document.getElementById('broadcastTarget').value;

    if (!target) return alert('Bitte die Empfänger auswählen.');
    if (!message) {
        alert('Bitte geben Sie eine Nachricht ein');
        return;
    }

    if (target === 'all' && !confirm('Nachricht wirklich an alle Buslinien senden?')) return;
    try {
        const response = await adminFetch('/api/notifications/broadcast', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                message,
                target_bus_id: target === 'all' ? 'all' : Number(target)
            })
        });

        if (response.ok) {
            const {results} = await response.json();
            const sent = results.filter(result => result.success).length;
            alert(`${sent} von ${results.length} Nachrichten versendet.`);
            if (!sent || sent < results.length) return;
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
    button.addEventListener('click', async () => {
        if (!confirm('Möchten Sie diese pausierte Geräteregistrierung wirklich löschen?')) return;
        try {
            const response = await adminFetch(button.dataset.delete, {method: 'DELETE'});
            if (response.ok) location.reload();
            else alert('Gerät konnte nicht gelöscht werden. Bitte aktualisieren.');
        } catch {
            alert('Fehler beim Löschen des Abos.');
        }
    });
});
