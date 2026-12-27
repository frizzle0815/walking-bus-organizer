document.addEventListener('DOMContentLoaded', function() {
    const generateBtn = document.getElementById('generateBtn');
    const errorMessage = document.getElementById('errorMessage');

    generateBtn.addEventListener('click', async function() {
        try {
            const response = await window.fetchWithAuth('/api/generate-temp-token');
            const data = await response.json();

            if (response.ok) {
                // Nach erfolgreicher Generierung Seite neu laden
                location.reload();
            } else {
                errorMessage.textContent = data.error;
                errorMessage.classList.remove('d-none');
            }
        } catch (error) {
            errorMessage.textContent = 'Beim Generieren des Links ist ein Fehler aufgetreten.';
            errorMessage.classList.remove('d-none');
        }
    });
});

function copyUrl(button) {
    const input = button.parentElement.querySelector('input');
    input.select();
    document.execCommand('copy');

    const originalHTML = button.innerHTML;
    button.innerHTML = '<i class="bi bi-check"></i>';
    setTimeout(() => button.innerHTML = originalHTML, 2000);
}

function showQrModal(img) {
    const modalImg = document.getElementById('modalQrCode');
    modalImg.src = img.src;
    const modal = new bootstrap.Modal(document.getElementById('qrModal'));
    modal.show();
}

async function deleteToken(token) {
    console.log('Deleting token:', token);
    if (confirm('Möchten Sie diesen Link wirklich löschen?')) {
        try {
            const response = await window.fetchWithAuth(`/api/temp-token/${token}`, {
                method: 'DELETE'
            });

            if (response.ok) {
                location.reload();
            } else {
                const data = await response.json();
                errorMessage.textContent = data.error;
                errorMessage.classList.remove('d-none');
            }
        } catch (error) {
            errorMessage.textContent = 'Beim Löschen ist ein Fehler aufgetreten.';
            errorMessage.classList.remove('d-none');
        }
    }
}

// Automatische Aktualisierung
setInterval(() => {
    location.reload();
}, 60000);
