self.addEventListener('push', function (event) {
    let data = { title: 'ShadowTrade Alert', body: 'New trading update', url: '/' };
    try {
        if (event.data) {
            data = Object.assign(data, event.data.json());
        }
    } catch (e) {
        if (event.data) data.body = event.data.text();
    }
    event.waitUntil(
        self.registration.showNotification(data.title || 'ShadowTrade Alert', {
            body: data.body || '',
            icon: '/static/images/crypto/btc.svg',
            badge: '/static/images/crypto/btc.svg',
            data: { url: data.url || '/' },
        })
    );
});

self.addEventListener('notificationclick', function (event) {
    event.notification.close();
    const targetUrl = (event.notification.data && event.notification.data.url) || '/';
    event.waitUntil(
        clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function (clientList) {
            for (const client of clientList) {
                if ('focus' in client) return client.focus();
            }
            if (clients.openWindow) return clients.openWindow(targetUrl);
        })
    );
});
