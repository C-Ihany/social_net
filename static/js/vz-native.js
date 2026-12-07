/* ── Application installée (Capacitor) : notifications de l'appareil ─────────
   Chargé pour un membre connecté. Dans un navigateur, ce fichier ne fait rien.
   Dans l'application iPhone, le Web Push n'existe pas : l'application obtient
   un jeton d'appareil auprès d'Apple et la page le confie au serveur
   (/notif/push/device/), qui envoie alors les notifications par APNs. */
(function () {
    'use strict';
    var cap = window.Capacitor;
    if (!cap || typeof cap.isNativePlatform !== 'function' || !cap.isNativePlatform()) return;
    var plugins = cap.Plugins || {};
    var platform = typeof cap.getPlatform === 'function' ? cap.getPlatform() : '';
    var cfg = window.VZ_NATIVE || {};

    /* ── Notifications push (iPhone) ── */
    var push = plugins.PushNotifications;
    if (!push || platform !== 'ios' || !cfg.registerUrl) return;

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
        post(cfg.registerUrl, { token: token, platform: 'ios' }).then(function () { label('on'); }).catch(function () {});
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
