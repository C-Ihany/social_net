/* Tableau de bord de l'administration : graphiques dessinés en SVG, sans bibliothèque.
   Les données viennent du bloc JSON #vza-data (personal/admin_dashboard.py).
   Les couleurs sont des variables CSS (static/css/admin-vazimba.css) : le mode sombre suit tout seul. */
(function () {
    'use strict';

    var NS = 'http://www.w3.org/2000/svg';
    var nf = new Intl.NumberFormat('fr-FR');
    var dayFmt = new Intl.DateTimeFormat('fr-FR', { day: 'numeric', month: 'short' });
    var dayLong = new Intl.DateTimeFormat('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' });
    var tip = document.getElementById('vza-tip');

    function el(name, attrs, parent) {
        var node = document.createElementNS(NS, name);
        for (var k in attrs) node.setAttribute(k, attrs[k]);
        if (parent) parent.appendChild(node);
        return node;
    }
    function parseDay(iso) { var p = iso.split('-'); return new Date(+p[0], +p[1] - 1, +p[2]); }
    function plural(n, unit) { return unit ? nf.format(n) + ' ' + unit + (n > 1 ? 's' : '') : nf.format(n); }

    function showTip(x, y, strong, text) {
        if (!tip) return;
        tip.textContent = '';
        var s = document.createElement('strong'); s.textContent = strong; tip.appendChild(s);
        tip.appendChild(document.createTextNode(text));
        tip.hidden = false;
        var half = tip.offsetWidth / 2 + 8;
        tip.style.left = Math.min(window.innerWidth - half, Math.max(half, x)) + 'px';
        tip.style.top = Math.max(tip.offsetHeight + 8, y - 10) + 'px';
    }
    function hideTip() { if (tip) tip.hidden = true; }

    /* Graduations « rondes » : 0, pas, 2 × pas… (au plus 4 traits) */
    function niceStep(max) {
        if (max <= 4) return 1;
        var raw = max / 4, pow = Math.pow(10, Math.floor(Math.log10(raw))), base = raw / pow;
        return (base <= 1 ? 1 : base <= 2 ? 2 : base <= 5 ? 5 : 10) * pow;
    }

    /* Colonnes par jour : une seule série, donc pas de légende (le titre de la carte la nomme). */
    function drawColumns(host, labels, values, unit) {
        host.textContent = '';
        var W = host.clientWidth, H = host.clientHeight;
        if (!W || !H) return;
        var max = Math.max.apply(null, values);
        var step = niceStep(Math.max(max, 1));
        var top = Math.max(step, Math.ceil(max / step) * step);
        var m = { l: String(nf.format(top)).length * 7 + 10, r: 6, t: 8, b: 22 };
        var pw = W - m.l - m.r, ph = H - m.t - m.b, n = values.length;
        var band = pw / n, bw = Math.max(2, Math.min(24, band - 2));

        var svg = el('svg', { viewBox: '0 0 ' + W + ' ' + H, tabindex: '0', 'aria-hidden': 'false', focusable: 'true' }, host);
        svg.setAttribute('aria-label', 'Graphique : flèches gauche et droite pour lire chaque jour.');

        for (var v = 0; v <= top; v += step) {
            var y = m.t + ph - (v / top) * ph;
            el('line', { x1: m.l, x2: W - m.r, y1: y, y2: y, 'class': v === 0 ? 'axis' : 'grid' }, svg);
            var t = el('text', { x: m.l - 6, y: y + 4, 'text-anchor': 'end' }, svg);
            t.textContent = nf.format(v);
        }

        var every = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(pw / 70))));
        var bars = [], bands = [];
        values.forEach(function (val, i) {
            var x0 = m.l + i * band;
            bands.push(el('rect', { x: x0, y: m.t, width: band, height: ph, 'class': 'band' }, svg));
            var h = (val / top) * ph;
            if (val > 0) {
                h = Math.max(h, 2);
                var x = x0 + (band - bw) / 2, yTop = m.t + ph - h, r = Math.min(4, bw / 2, h);
                /* bout arrondi côté valeur, pied droit sur la ligne de base */
                var d = 'M' + x + ',' + (m.t + ph) + 'V' + (yTop + r) + 'Q' + x + ',' + yTop + ' ' + (x + r) + ',' + yTop +
                        'H' + (x + bw - r) + 'Q' + (x + bw) + ',' + yTop + ' ' + (x + bw) + ',' + (yTop + r) + 'V' + (m.t + ph) + 'Z';
                bars[i] = el('path', { d: d, 'class': 'bar' }, svg);
            }
            /* Étiquettes comptées depuis le dernier jour : il est toujours daté, sans chevauchement */
            if ((n - 1 - i) % every === 0) {
                var cx0 = x0 + band / 2, last = i === n - 1, first = cx0 - m.l < 24;
                var lx = el('text', { x: last ? W - m.r : first ? m.l : cx0, y: H - 6, 'text-anchor': last ? 'end' : first ? 'start' : 'middle' }, svg);
                lx.textContent = dayFmt.format(parseDay(labels[i]));
            }
        });

        if (max === 0) {
            var empty = document.createElement('div');
            empty.className = 'vza-chart-empty';
            empty.textContent = 'Rien sur cette période';
            host.appendChild(empty);
        }

        var current = -1;
        function select(i, viaKeyboard) {
            if (current >= 0) { bands[current].classList.remove('is-on'); if (bars[current]) bars[current].classList.remove('is-on'); }
            current = i;
            if (i < 0) { hideTip(); return; }
            bands[i].classList.add('is-on');
            if (bars[i]) bars[i].classList.add('is-on');
            var box = svg.getBoundingClientRect();
            var cx = box.left + (m.l + (i + .5) * band) * (box.width / W);
            var cy = box.top + (m.t + ph - (values[i] / top) * ph) * (box.height / H);
            showTip(cx, cy, plural(values[i], unit), dayLong.format(parseDay(labels[i])));
        }
        svg.addEventListener('pointermove', function (e) {
            var box = svg.getBoundingClientRect();
            var x = (e.clientX - box.left) * (W / box.width);
            var i = Math.floor((x - m.l) / band);
            select(i >= 0 && i < n ? i : -1);
        });
        svg.addEventListener('pointerleave', function () { select(-1); });
        svg.addEventListener('blur', function () { select(-1); });
        svg.addEventListener('focus', function () { if (current < 0) select(n - 1, true); });
        svg.addEventListener('keydown', function (e) {
            if (e.key === 'ArrowLeft') { select(Math.max(0, (current < 0 ? n : current) - 1), true); e.preventDefault(); }
            else if (e.key === 'ArrowRight') { select(Math.min(n - 1, current + 1), true); e.preventDefault(); }
            else if (e.key === 'Escape') { select(-1); }
        });
    }

    function drawTable(host, labels, values, title) {
        host.textContent = '';
        var table = document.createElement('table'), head = table.createTHead().insertRow();
        ['Jour', title].forEach(function (h) { var th = document.createElement('th'); th.textContent = h; head.appendChild(th); });
        var body = table.createTBody();
        for (var i = labels.length - 1; i >= 0; i--) {
            var row = body.insertRow();
            row.insertCell().textContent = dayLong.format(parseDay(labels[i]));
            row.insertCell().textContent = nf.format(values[i]);
        }
        host.appendChild(table);
    }

    /* Barres horizontales : la valeur est écrite au bout de chaque barre. */
    function drawBars(host, items, unit) {
        host.textContent = '';
        if (!items.length || !items.some(function (it) { return it.value > 0; })) {
            var p = document.createElement('p'); p.className = 'vza-empty'; p.textContent = 'Aucune donnée pour l’instant.';
            host.appendChild(p); return;
        }
        var max = Math.max.apply(null, items.map(function (it) { return it.value; }));
        var grid = document.createElement('div'); grid.className = 'vza-bars';
        items.forEach(function (it) {
            var row = document.createElement('div'); row.className = 'row'; row.tabIndex = -1;
            var lab = document.createElement('span'); lab.className = 'lab'; lab.textContent = it.label; lab.title = it.label;
            var track = document.createElement('span'); track.className = 'track';
            var fill = document.createElement('span'); fill.className = 'fill';
            fill.style.width = (it.value ? Math.max(1, it.value / max * 100) : 0) + '%';
            if (!it.value) fill.style.minWidth = '0';
            track.appendChild(fill);
            var val = document.createElement('span'); val.className = 'val'; val.textContent = nf.format(it.value);
            row.appendChild(lab); row.appendChild(track); row.appendChild(val);
            track.addEventListener('pointermove', function (e) { showTip(e.clientX, e.clientY, plural(it.value, unit), it.label); });
            track.addEventListener('pointerleave', hideTip);
            grid.appendChild(row);
        });
        host.appendChild(grid);
    }

    /* « il y a 3 h » pour les dates des listes */
    function ago(iso) {
        var s = (Date.now() - new Date(iso).getTime()) / 1000;
        if (isNaN(s)) return '';
        if (s < 90) return 'à l’instant';
        if (s < 3600) return 'il y a ' + Math.round(s / 60) + ' min';
        if (s < 86400) return 'il y a ' + Math.round(s / 3600) + ' h';
        if (s < 86400 * 30) return 'il y a ' + Math.round(s / 86400) + ' j';
        return dayFmt.format(new Date(iso));
    }

    function render(data) {
        (data.charts || []).forEach(function (c) {
            var host = document.querySelector('[data-vza-chart="' + c.id + '"]');
            if (host) drawColumns(host, data.day_labels, c.values, c.unit);
            var table = document.querySelector('[data-vza-table="' + c.id + '"]');
            if (table && !table.firstChild) drawTable(table, data.day_labels, c.values, c.title);
        });
    }

    var raw = document.getElementById('vza-data');
    if (raw) {
        var data = JSON.parse(raw.textContent);
        render(data);
        document.querySelectorAll('[data-vza-bars]').forEach(function (host) {
            drawBars(host, data[host.getAttribute('data-vza-bars')] || [], host.getAttribute('data-unit'));
        });
        var timer;
        window.addEventListener('resize', function () { clearTimeout(timer); timer = setTimeout(function () { hideTip(); render(data); }, 120); });
        window.addEventListener('scroll', hideTip, { passive: true });
    }

    document.querySelectorAll('[data-vza-num]').forEach(function (node) {
        var n = Number(node.getAttribute('data-vza-num'));
        if (!isNaN(n)) node.textContent = nf.format(n);
    });
    document.querySelectorAll('[data-vza-ago]').forEach(function (node) {
        node.textContent = ago(node.getAttribute('data-vza-ago'));
        node.title = new Date(node.getAttribute('data-vza-ago')).toLocaleString('fr-FR');
    });

    /* Liste des rubriques : mise en grille + recherche instantanée */
    var apps = document.querySelector('.vza-apps');
    if (apps) {
        var grid = document.createElement('div'); grid.className = 'vza-apps-grid';
        var modules = Array.prototype.slice.call(apps.querySelectorAll(':scope > div[class*="app-"]'));
        if (modules.length) {
            apps.insertBefore(grid, modules[0]);
            modules.forEach(function (mod) { grid.appendChild(mod); });
        }
        var filter = document.getElementById('vza-app-filter');
        if (filter) filter.addEventListener('input', function () {
            var q = filter.value.trim().toLowerCase();
            modules.forEach(function (mod) {
                var shown = 0, title = (mod.querySelector('caption') || mod).textContent.toLowerCase();
                var titleHit = q && title.indexOf(q) !== -1;
                mod.querySelectorAll('tbody tr').forEach(function (tr) {
                    var hit = !q || titleHit || tr.textContent.toLowerCase().indexOf(q) !== -1;
                    tr.hidden = !hit; if (hit) shown++;
                });
                mod.hidden = shown === 0;
            });
        });
    }
})();
