async function revokeToken(url) {
    if (confirm('Möchten Sie diesen Token wirklich deaktivieren?')) {
        try {
            const response = await adminFetch(url, {
                method: 'DELETE'
            });

            if (response.ok) {
                location.reload();
            } else {
                const data = await response.json();
                alert(data.error || 'Fehler beim Deaktivieren des Tokens');
            }
        } catch (error) {
            alert('Ein Fehler ist aufgetreten');
        }
    }
}

document.querySelectorAll('[data-revoke]').forEach(button => {
    button.addEventListener('click', () => revokeToken(button.dataset.revoke));
});

document.querySelectorAll('[data-bs-toggle="collapse"]').forEach(button => {
    button.addEventListener('click', () => {
        const icon = button.querySelector('i');
        icon.classList.toggle('fa-rotate-90');
    });
});

// Auto-refresh every 5 minutes to show current token states
setInterval(() => {
    location.reload();
}, 300000);
