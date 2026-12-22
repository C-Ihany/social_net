/* Choix des membres d'une conversation de groupe (création, ajout) : recherche dans la liste,
   compteur, et blocage au-delà du nombre de places. */
(function () {
    'use strict';
    function norm(s) { return (s || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, ''); }
    document.querySelectorAll('.gc-pick-list').forEach(function (list) {
        var scope = list.closest('form') || document;
        var counter = scope.querySelector('.gc-pick-count');
        var search = scope.querySelector('.gc-pick-search input');
        var max = counter ? parseInt(counter.getAttribute('data-max'), 10) : 0;
        function boxes() { return list.querySelectorAll('input[type=checkbox]'); }
        function sync() {
            var n = list.querySelectorAll('input[type=checkbox]:checked').length;
            if (counter) counter.textContent = n + ' / ' + max;
            boxes().forEach(function (b) {
                b.disabled = !b.checked && max > 0 && n >= max;
                b.closest('.gc-pick-row').classList.toggle('is-disabled', b.disabled);
            });
        }
        list.addEventListener('change', sync);
        if (search) search.addEventListener('input', function () {
            var q = norm(search.value.trim());
            list.querySelectorAll('.gc-pick-row').forEach(function (row) {
                row.hidden = !!q && norm(row.getAttribute('data-name')).indexOf(q) === -1;
            });
        });
        sync();
    });
})();
