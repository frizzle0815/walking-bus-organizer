document.getElementById('sendBroadcast').addEventListener('click', async event => {
    const button = event.currentTarget;
    const result = document.getElementById('broadcastResult');
    const input = document.getElementById('broadcastMessage');
    const message = input.value.trim();
    const target = document.getElementById('broadcastTarget').value;

    if (!target) return alert('Bitte die Empfänger auswählen.');
    if (!message) {
        alert('Bitte eine Nachricht eingeben.');
        return;
    }

    if (target === 'all' && !confirm('Nachricht wirklich an alle Buslinien senden?')) return;
    button.disabled = input.readOnly = true;
    result.textContent = 'Wird gesendet …';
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
            result.textContent = `${sent} von ${results.length} Nachrichten versendet.`;
            if (!sent || sent < results.length) return;
            input.value = '';
        } else {
            throw new Error('Fehler beim Senden der Nachricht');
        }
    } catch {
        result.textContent = 'Fehler beim Senden der Nachricht.';
    } finally {
        button.disabled = input.readOnly = false;
    }
});

document.querySelectorAll('.delete-subscription').forEach(button => {
    button.addEventListener('click', async () => {
        if (!confirm('Dieses pausierte Gerät wirklich löschen?')) return;
        try {
            const response = await adminFetch(button.dataset.delete, {method: 'DELETE'});
            if (response.ok) location.reload();
            else alert('Gerät konnte nicht gelöscht werden. Bitte aktualisieren.');
        } catch {
            alert('Fehler beim Löschen des Abos.');
        }
    });
});
