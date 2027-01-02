/* Cartes des lieux : repère d'une boutique ou d'un cabinet.
   - [data-vz-map]       : carte en lecture, avec data-lat / data-lng / data-label
   - [data-vz-map-pick]  : choix du repère dans un formulaire (champs latitude / longitude)
   La bibliothèque de carte n'est téléchargée que si la page en a besoin. */
(function () {
    'use strict';
    if (window.vzMapReady) return;
    var LEAFLET = 'https://unpkg.com/leaflet@1.9.4/dist/leaflet';
    var loading = null;
    window.vzMapReady = function () {
        if (window.L) return Promise.resolve(window.L);
        if (loading) return loading;
        loading = new Promise(function (resolve, reject) {
            var css = document.createElement('link');
            css.rel = 'stylesheet'; css.href = LEAFLET + '.css'; css.crossOrigin = '';
            document.head.appendChild(css);
            var js = document.createElement('script');
            js.src = LEAFLET + '.js'; js.crossOrigin = '';
            js.onload = function () { resolve(window.L); };
            js.onerror = function () { loading = null; reject(new Error('carte')); };
            document.head.appendChild(js);
        });
        return loading;
    };
    function tiles(map) {
        window.L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
            { maxZoom: 19, attribution: '\u00a9 OpenStreetMap' }).addTo(map);
    }
    function num(v) { var n = parseFloat(v); return isNaN(n) ? null : n; }

    /* ── Lecture ── */
    function show(el) {
        if (el._vzMap) return; el._vzMap = 1;
        var lat = num(el.dataset.lat), lng = num(el.dataset.lng);
        if (lat === null || lng === null) return;
        window.vzMapReady().then(function (L) {
            var map = L.map(el, { scrollWheelZoom: false }).setView([lat, lng], 16);
            tiles(map);
            var m = L.marker([lat, lng]).addTo(map);
            if (el.dataset.label) m.bindPopup(document.createTextNode(el.dataset.label));
        }).catch(function () { el.hidden = true; });
    }

    /* ── Choix du repère ── */
    function pick(box) {
        if (box._vzMap) return; box._vzMap = 1;
        var latEl = box.querySelector('[name=latitude]'), lngEl = box.querySelector('[name=longitude]');
        var canvas = box.querySelector('[data-vz-map-canvas]'), state = box.querySelector('[data-vz-map-state]');
        var clearBtn = box.querySelector('[data-vz-map-clear]'), locateBtn = box.querySelector('[data-vz-map-locate]');
        function say(key) { if (state) state.textContent = state.getAttribute('data-' + key) || ''; }
        window.vzMapReady().then(function (L) {
            var lat = num(latEl.value), lng = num(lngEl.value), has = lat !== null && lng !== null;
            var map = L.map(canvas).setView(has ? [lat, lng] : [10, 20], has ? 16 : 2);
            tiles(map);
            var marker = null;
            function set(ll) {
                if (marker) marker.setLatLng(ll);
                else marker = L.marker(ll, { draggable: true }).addTo(map).on('dragend', function (e) { set(e.target.getLatLng()); });
                latEl.value = ll.lat.toFixed(6); lngEl.value = ll.lng.toFixed(6);
                if (clearBtn) clearBtn.hidden = false;
                say('on');
            }
            function clear() {
                if (marker) { map.removeLayer(marker); marker = null; }
                latEl.value = ''; lngEl.value = '';
                if (clearBtn) clearBtn.hidden = true;
                say('off');
            }
            if (has) set(L.latLng(lat, lng)); else say('off');
            map.on('click', function (e) { set(e.latlng); });
            if (clearBtn) clearBtn.addEventListener('click', clear);
            if (locateBtn) locateBtn.addEventListener('click', function () {
                if (!navigator.geolocation) { say('denied'); return; }
                navigator.geolocation.getCurrentPosition(function (p) {
                    var ll = L.latLng(p.coords.latitude, p.coords.longitude);
                    map.setView(ll, 17); set(ll);
                }, function () { say('denied'); }, { enableHighAccuracy: true, timeout: 8000 });
            });
        }).catch(function () { canvas.hidden = true; say('fail'); });
    }

    function start() {
        document.querySelectorAll('[data-vz-map-pick]').forEach(pick);
        var views = document.querySelectorAll('[data-vz-map]');
        if (!views.length) return;
        if (!('IntersectionObserver' in window)) { views.forEach(show); return; }
        var io = new IntersectionObserver(function (entries) {
            entries.forEach(function (e) { if (e.isIntersecting) { io.unobserve(e.target); show(e.target); } });
        }, { rootMargin: '300px' });
        views.forEach(function (v) { io.observe(v); });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
