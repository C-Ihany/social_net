/* ── Application installée (Capacitor) : notifications de l'appareil ─────────
   Chargé pour un membre connecté. Dans un navigateur, ce fichier ne fait rien.
   Dans l'application, le Web Push n'existe pas : l'application obtient un jeton
   d'appareil (auprès d'Apple sur iPhone, de Google sur Android) et la page le
   confie au serveur (/notif/push/device/), qui envoie alors les notifications
   par APNs ou par Firebase. */
(function () {
    'use strict';
    var cap = window.Capacitor;
    if (!cap || typeof cap.isNativePlatform !== 'function' || !cap.isNativePlatform()) return;
    var plugins = cap.Plugins || {};
    var platform = typeof cap.getPlatform === 'function' ? cap.getPlatform() : '';
    var cfg = window.VZ_NATIVE || {};

    /* ── Liens internes : on reste dans l'application ──
       Un lien « nouvel onglet » (target="_blank", window.open) sort de l'application et
       s'ouvre dans le navigateur du téléphone. Pour une page de Vazimba (profil depuis le
       chat, annonce…), on l'ouvre donc ici même ; les liens vers l'extérieur (WhatsApp,
       itinéraire, fichiers) continuent de sortir. */
    function internalUrl(href) {
        try {
            var u = new URL(href, location.href);
            return (u.protocol === 'https:' || u.protocol === 'http:') &&
                /^(www\.)?vazimba\.io$/.test(u.hostname) ? u.href : null;
        } catch (e) { return null; }
    }
    document.addEventListener('click', function (e) {
        var a = e.target && e.target.closest ? e.target.closest('a[target="_blank"]') : null;
        if (!a || a.hasAttribute('download') || e.defaultPrevented) return;
        var url = internalUrl(a.getAttribute('href') || '');
        if (!url) return;
        e.preventDefault();
        location.assign(url);
    });
    var nativeOpen = window.open;
    window.open = function (href, target) {
        var url = href ? internalUrl(String(href)) : null;
        if (url && (!target || target === '_blank')) { location.assign(url); return window; }
        return nativeOpen.apply(window, arguments);
    };

    /* ── Notifications push (iPhone, Android) ── */
    var push = plugins.PushNotifications;
    if (!push || (platform !== 'ios' && platform !== 'android') || !cfg.registerUrl) return;

    /* Android : les notifications passent par un « canal » que l'application déclare une fois
       (son et affichage en bandeau). Son identifiant est celui qu'envoie le serveur
       (notification/fcm.py). */
    if (platform === 'android' && typeof push.createChannel === 'function') {
        push.createChannel({ id: 'vz-default', name: 'Vazimba', importance: 4, visibility: 1, vibration: true })
            .catch(function () {});
    }

    function csrf() {
        if (window.VZ_CSRF) return window.VZ_CSRF;
        var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
    }
    function post(url, body) {
        return fetch(url, {
            method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
            body: JSON.stringify(body)
        });
    }
    function optedOut() { try { return localStorage.getItem('vz-push-off') === '1'; } catch (e) { return false; } }
    function setOptedOut(off) { try { off ? localStorage.setItem('vz-push-off', '1') : localStorage.removeItem('vz-push-off'); } catch (e) {} }
    function lastToken() { try { return localStorage.getItem('vz-device-token') || ''; } catch (e) { return ''; } }
    function label(state) {
        var paint = function () {
            var btn = document.getElementById('push-notif-btn'), txt = document.getElementById('push-notif-label');
            var icon = document.getElementById('push-notif-icon');
            if (btn) { btn.hidden = false; btn.setAttribute('aria-pressed', state === 'on' ? 'true' : 'false'); }
            if (txt && cfg.t && cfg.t[state]) txt.textContent = cfg.t[state];
            if (icon) icon.textContent = state === 'on' ? 'notifications_active' : state === 'blocked' ? 'notifications_off' : 'notifications_none';
        };
        if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', paint); else paint();
    }

    push.addListener('registration', function (info) {
        var token = info && info.value;
        if (!token) return;
        try { localStorage.setItem('vz-device-token', token); } catch (e) {}
        post(cfg.registerUrl, { token: token, platform: platform }).then(function () { label('on'); }).catch(function () {});
    });
    push.addListener('registrationError', function () { label('off'); });

    // Toucher une notification ouvre la page concernée (y compris au lancement de l'application)
    push.addListener('pushNotificationActionPerformed', function (action) {
        var data = (action && action.notification && action.notification.data) || {};
        var url = data.url;
        if (typeof url !== 'string' || !url) return;
        if (url.charAt(0) !== '/' || url.charAt(1) === '/') return;          // seulement une adresse du site
        if (location.pathname + location.search !== url) window.location.assign(url);
    });

    function register() { return push.register(); }

    push.checkPermissions().then(function (status) {
        var state = status && status.receive;
        if (state === 'granted') { if (!optedOut()) register(); else label('off'); return; }
        if (state === 'denied') { label('blocked'); return; }
        // Jamais demandé : on pose la question une fois la page affichée (pas pendant le chargement)
        if (optedOut()) { label('off'); return; }
        setTimeout(function () {
            push.requestPermissions().then(function (res) {
                if (res && res.receive === 'granted') register(); else label('off');
            }).catch(function () {});
        }, 1500);
    }).catch(function () {});

    // Le bouton « notifications » du menu (défini pour le Web Push dans l'en-tête) agit ici sur l'appareil
    window.togglePushNotif = window.requestPushPermission = function () {
        push.checkPermissions().then(function (status) {
            var state = status && status.receive;
            if (state === 'denied') {
                if (window.vzToast && cfg.t) vzToast(cfg.t.blockedHelp, { type: 'info', duration: 6000 });
                return;
            }
            if (state === 'granted' && !optedOut()) {
                setOptedOut(true);
                var token = lastToken();
                if (token && cfg.unregisterUrl) post(cfg.unregisterUrl, { token: token }).catch(function () {});
                label('off');
                if (window.vzToast && cfg.t) vzToast(cfg.t.disabled, 'info');
                return;
            }
            setOptedOut(false);
            push.requestPermissions().then(function (res) {
                if (res && res.receive === 'granted') register(); else label('blocked');
            });
        });
    };
})();
