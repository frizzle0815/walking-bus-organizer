async function revokeToken(url) {
    if (confirm('Diesen Zugang deaktivieren? Das Gerät muss sich danach neu anmelden.')) {
        try {
            const response = await adminFetch(url, {
                method: 'DELETE'
            });

            if (response.ok) {
                location.reload();
            } else {
                const data = await response.json();
                alert(data.error || 'Zugang konnte nicht deaktiviert werden.');
            }
        } catch (error) {
            alert('Ein Fehler ist aufgetreten');
        }
    }
}

document.querySelectorAll('[data-revoke]').forEach(button => {
    button.addEventListener('click', () => revokeToken(button.dataset.revoke));
});

// Auto-refresh every 5 minutes to show current token states
setInterval(() => {
    location.reload();
}, 300000);
