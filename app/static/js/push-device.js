// Shared by the settings page and the service worker.
async function ensurePushDevice(registration, publicKey, expiredEndpoint) {
    const manager = registration.pushManager;
    let device = await manager.getSubscription();
    const key = device?.options?.applicationServerKey;
    const encoded = key && btoa(String.fromCharCode(...new Uint8Array(key)))
        .replace(/=/g, '').replace(/\+/g, '-').replace(/\//g, '_');
    if (device && ((encoded && encoded !== publicKey) || device.endpoint === expiredEndpoint)) {
        await device.unsubscribe();
        device = null;
    }
    return device || manager.subscribe({userVisibleOnly: true, applicationServerKey: publicKey});
}
