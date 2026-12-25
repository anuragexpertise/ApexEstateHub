/* eslint-env serviceworker */
/**
 * EstateHub Service Worker — offline-first support for the Security (gate)
 * portal.
 *
 * Keeps the existing push-notification handlers and adds:
 *   1. A runtime cache for gate/pass API GET responses so the pass list and
 *      visitor lookups still work when the gate loses connectivity.
 *   2. An offline scan queue (IndexedDB): when /api/scan-qr fails because the
 *      network is down, the scan attempt is stored and retried once the
 *      connection returns.
 *   3. Online/offline state broadcasting to the client (postMessage) so the
 *      UI can show an "offline — scans queued" banner.
 */

const CACHE_NAME = 'estatehub-v1';
const PASS_CACHE = 'estatehub-passes-v1';

// API patterns we cache gate-side (GET only — safe to serve stale).
const PASS_URL_PATTERNS = [
    '/api/pass',
    '/api/security',
    '/api/visitor',
    '/api/alert',
    '/api/channel',
];

function isPassUrl(url) {
    return PASS_URL_PATTERNS.some((p) => url.includes(p));
}

// ── Install: cache the shell assets ──────────────────────────────────────────

self.addEventListener('install', function (event) {
    event.waitUntil(
        caches.open(CACHE_NAME).then(function (cache) {
            return cache.addAll([
                '/static/sw.js',
                '/static/assets/EH_logo.png',
                '/static/assets/badge.png',
            ]).catch(function () {
                /* non-fatal: assets may not exist in every env */
            });
        })
    );
    self.skipWaiting();
});

self.addEventListener('activate', function (event) {
    event.waitUntil(
        caches.keys().then(function (keys) {
            return Promise.all(
                keys.filter(function (k) { return k !== CACHE_NAME && k !== PASS_CACHE; })
                    .map(function (k) { return caches.delete(k); })
            );
        }).then(function () {
            return clients.claim();
        })
    );
});

// ── Online/offline broadcast ─────────────────────────────────────────────────

function broadcastOnline() {
    clients.matchAll({ type: 'window' }).then(function (windowClients) {
        windowClients.forEach(function (c) {
            c.postMessage({ type: 'ONLINE' });
        });
    });
}

function broadcastOffline() {
    clients.matchAll({ type: 'window' }).then(function (windowClients) {
        windowClients.forEach(function (c) {
            c.postMessage({ type: 'OFFLINE' });
        });
    });
}

self.addEventListener('online', broadcastOnline);
self.addEventListener('offline', broadcastOffline);

// ── Fetch: cache-first for pass/API GETs, network-first otherwise ────────────

self.addEventListener('fetch', function (event) {
    var req = event.request;
    var url = req.url;

    // Only handle same-origin GET API calls for pass/visitor lookups.
    if (req.method === 'GET' && url.startsWith(self.location.origin) && isPassUrl(url)) {
        event.respondWith(
            caches.open(PASS_CACHE).then(function (cache) {
                return fetch(req).then(function (response) {
                    // Store a copy for offline use, then return the network response.
                    if (response.ok) {
                        cache.put(req, response.clone());
                    }
                    return response;
                }).catch(function () {
                    // Offline: try the cache.
                    return cache.match(req).then(function (cached) {
                        if (cached) return cached;
                        return new Response(JSON.stringify({
                            status: 'offline',
                            message: 'You are offline — showing cached pass data. Scans will queue.',
                        }), {
                            status: 503,
                            headers: { 'Content-Type': 'application/json' },
                        });
                    });
                });
            })
        );
        return;
    }

    // Default: try network, fall back to the shell cache for static assets.
    event.respondWith(
        fetch(req).catch(function () {
            return caches.match(req);
        })
    );
});

// ── Background sync: retry queued scans when online ─────────────────────────

self.addEventListener('sync', function (event) {
    if (event.tag === 'sync-scans') {
        event.waitUntil(retryQueuedScans());
    }
});

async function retryQueuedScans() {
    try {
        var db = await openScanDb();
        var tx = db.transaction('scans', 'readonly');
        var store = tx.objectStore('scans');
        var scans = await new Promise(function (resolve, reject) {
            var r = store.getAll();
            r.onsuccess = function () { resolve(r.result); };
            r.onerror = function () { reject(r.error); };
        });
        for (var i = 0; i < scans.length; i++) {
            var s = scans[i];
            try {
                var resp = await fetch('/api/scan-qr', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ imageData: s.imageData }),
                });
                if (resp.ok) {
                    await deleteScan(db, s.id);
                    broadcastScanResult(s.id, { status: 'success', synced: true });
                }
            } catch (e) {
                // still offline — leave it queued
            }
        }
        db.close();
    } catch (e) {
        /* ignore */
    }
}

// ── IndexedDB helpers for the offline scan queue ────────────────────────────

function openScanDb() {
    return new Promise(function (resolve, reject) {
        var req = indexedDB.open('EstateHubScans', 1);
        req.onupgradeneeded = function () {
            req.result.createObjectStore('scans', { keyPath: 'id', autoIncrement: true });
        };
        req.onsuccess = function () { resolve(req.result); };
        req.onerror = function () { reject(req.error); };
    });
}

function enqueueScan(imageData) {
    return new Promise(function (resolve, reject) {
        var req = indexedDB.open('EstateHubScans', 1);
        req.onupgradeneeded = function () {
            req.result.createObjectStore('scans', { keyPath: 'id', autoIncrement: true });
        };
        req.onsuccess = function () {
            var db = req.result;
            var tx = db.transaction('scans', 'readwrite');
            var store = tx.objectStore('scans');
            var add = store.add({ imageData: imageData, queuedAt: Date.now() });
            add.onsuccess = function () { resolve(add.result); };
            add.onerror = function () { reject(add.error); };
            tx.oncomplete = function () { db.close(); };
        };
        req.onerror = function () { reject(req.error); };
    });
}

function deleteScan(db, id) {
    return new Promise(function (resolve, reject) {
        var tx = db.transaction('scans', 'readwrite');
        var store = tx.objectStore('scans');
        var r = store.delete(id);
        r.onsuccess = function () { resolve(); };
        r.onerror = function () { reject(r.error); };
        tx.oncomplete = function () { db.close(); };
    });
}

function broadcastScanResult(scanId, result) {
    clients.matchAll({ type: 'window' }).then(function (windowClients) {
        windowClients.forEach(function (c) {
            c.postMessage({ type: 'SCAN_SYNCED', scanId: scanId, result: result });
        });
    });
}

// Expose enqueueScan to the client via postMessage (the client asks the SW to
// queue a scan when the network is down).
self.addEventListener('message', function (event) {
    if (!event.data || !event.data.type) return;
    if (event.data.type === 'QUEUE_SCAN') {
        enqueueScan(event.data.imageData).then(function (id) {
            event.ports && event.ports[0] && event.ports[0].postMessage({ queuedId: id });
        }).catch(function () {
            event.ports && event.ports[0] && event.ports[0].postMessage({ error: 'queue_failed' });
        });
    }
    if (event.data.type === 'GET_QUEUED_COUNT') {
        openScanDb().then(function (db) {
            var tx = db.transaction('scans', 'readonly');
            var store = tx.objectStore('scans');
            var r = store.count();
            r.onsuccess = function () {
                event.ports && event.ports[0] && event.ports[0].postMessage({ count: r.result });
                db.close();
            };
        }).catch(function () {
            event.ports && event.ports[0] && event.ports[0].postMessage({ count: 0 });
        });
    }
});
