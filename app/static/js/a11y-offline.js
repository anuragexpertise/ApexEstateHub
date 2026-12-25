// Loaded through external_scripts (an html.Script inside a Dash layout never executes).
(function () {
    try {
        var mode = localStorage.getItem('eh-a11y') || 'none';
        var root = document.documentElement;
        root.classList.toggle('large-text', mode === 'large' || mode === 'both');
        root.classList.toggle('high-contrast', mode === 'contrast' || mode === 'both');
    } catch (e) { /* storage blocked: keep the default look */ }

    var banner = null;
    function update() {
        if (navigator.onLine) {
            if (banner) banner.remove();
            banner = null;
        } else if (!banner && document.body) {
            banner = document.createElement('div');
            banner.id = 'offline-banner';
            banner.setAttribute('role', 'alert');
            banner.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:21000;padding:8px 12px;'
                + 'text-align:center;background:#fdecea;color:#b00000;font-size:14px';
            banner.textContent = 'Offline: passes cannot be checked. Verify visitors manually.';
            document.body.appendChild(banner);
        }
    }
    window.addEventListener('online', update);
    window.addEventListener('offline', update);
    document.addEventListener('DOMContentLoaded', update);
})();
