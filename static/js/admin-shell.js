/* Coque de l'administration : menu latéral (tiroir sur petit écran, recherche de rubrique)
   et menu du compte. Aucune dépendance. */
(function () {
    'use strict';
    var nav = document.getElementById('vza-nav');
    var toggle = document.getElementById('vza-nav-toggle');
    var backdrop = document.getElementById('vza-nav-backdrop');

    function setOpen(open) {
        document.body.classList.toggle('vza-nav-open', open);
        if (toggle) { toggle.setAttribute('aria-expanded', open ? 'true' : 'false'); }
        if (backdrop) { backdrop.hidden = !open; }
    }
    if (nav && toggle) {
        toggle.addEventListener('click', function () {
            setOpen(!document.body.classList.contains('vza-nav-open'));
        });
        if (backdrop) { backdrop.addEventListener('click', function () { setOpen(false); }); }
        document.addEventListener('keydown', function (e) { if (e.key === 'Escape') { setOpen(false); } });
    }

    // Recherche : ne garde que les rubriques dont le nom (ou celui du groupe) contient le texte.
    var filter = document.getElementById('vza-nav-filter');
    if (nav && filter) {
        var apps = Array.prototype.slice.call(nav.querySelectorAll('.vza-nav-app'));
        var none = nav.querySelector('.vza-nav-none');
        var norm = function (s) { return s.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, ''); };
        filter.addEventListener('input', function () {
            var q = norm(filter.value.trim());
            var shown = 0;
            apps.forEach(function (app) {
                var appHit = !q || norm(app.querySelector('.vza-nav-app-name').textContent).indexOf(q) !== -1;
                var any = false;
                app.querySelectorAll('li').forEach(function (li) {
                    var hit = appHit || norm(li.textContent).indexOf(q) !== -1;
                    li.hidden = !hit;
                    any = any || hit;
                });
                app.hidden = !any;
                if (any) { shown += 1; }
                app.open = q ? any : app.hasAttribute('data-current');
            });
            if (none) { none.hidden = shown > 0; }
        });
    }

    // Filtres de liste : sur écran moyen ou petit ils sont au-dessus du tableau ; on replie ceux
    // qui sont sur « Tous » et on marque ceux qui filtrent réellement.
    var filters = document.querySelectorAll('#changelist-filter details');
    if (filters.length) {
        var narrow = window.matchMedia('(max-width: 1400px)').matches;
        var first = filters[0];
        var br = document.createElement('div'); br.className = 'vza-filter-break';
        first.parentNode.insertBefore(br, first);
        filters.forEach(function (d) {
            var firstChoice = d.querySelector('li');
            var isDefault = !firstChoice || firstChoice.classList.contains('selected');
            d.classList.toggle('is-set', !isDefault);
            if (narrow) { d.open = false; }
        });
    }

    // Menu du compte : se referme quand on clique ailleurs.
    var user = document.querySelector('.vza-user');
    if (user) {
        document.addEventListener('click', function (e) { if (!user.contains(e.target)) { user.open = false; } });
    }
})();
