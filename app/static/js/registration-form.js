(() => {
    'use strict';
    const {api, showError, icon} = window.WBRegistration;
    const form = document.getElementById('registration-form');
    const errorBox = document.getElementById('registration-error');
    const button = document.getElementById('register-submit');
    const success = document.getElementById('registration-success');
    let manualLocation = false;
    const manualOption = document.getElementById('manual-address-option');
    document.getElementById('submit-manual-address').addEventListener('click', () => {
        manualLocation = true;
        form.requestSubmit();
    });
    for (const field of ['street', 'postal_code', 'city']) form.elements[field].addEventListener('input', () => {
        manualLocation = false;
        manualOption.hidden = true;
    });
    form.addEventListener('submit', async event => {
        event.preventDefault();
        if (button.disabled || !form.reportValidity()) return;
        errorBox.hidden = true;
        const data = Object.fromEntries(new FormData(form));
        data.address = [data.street.trim(), [data.postal_code.trim(), data.city.trim()].join(' ')].join(', ');
        delete data.street;
        delete data.postal_code;
        delete data.city;
        data.allow_manual_location = manualLocation;
        manualOption.hidden = true;
        data.privacy_acknowledged = form.elements.privacy_acknowledged.checked;
        data.share_interest_area = Boolean(form.elements.share_interest_area?.checked);
        button.disabled = true;
        button.textContent = 'Interesse wird gespeichert …';
        try {
            const response = await api('/api/register', {method: 'POST', body: data});
            form.reset();
            form.hidden = true;
            document.getElementById('location-pending').hidden = !response.location_pending;
            success.hidden = false;
            success.focus();
        } catch (error) {
            showError(errorBox, error, true);
            manualOption.hidden = !error.manualLocationAllowed;
            manualLocation = false;
            const field = error.field === 'address' ? form.elements.street : form.elements[error.field];
            if (field) field.focus();
        } finally {
            button.disabled = false;
            button.textContent = 'Interesse unverbindlich anmelden';
            button.append(icon('arrow-right'));
        }
    });
})();
