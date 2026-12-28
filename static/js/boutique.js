/* Boutiques du Bazar : ajout au panier sans recharger la page, choix du mode de réception,
   vérification des rayons par le commerçant. Sans ce script, tout fonctionne
   quand même (formulaires classiques). */
(function () {
    'use strict';

    function toast(message, type) {
        if (window.vzToast) { window.vzToast(message, type || 'info'); }
    }

    /* ── Ajout au panier ── */
    document.querySelectorAll('form[data-bq-add]').forEach(function (form) {
        form.addEventListener('submit', function (event) {
            if (!window.fetch) { return; }
            event.preventDefault();
            var button = form.querySelector('button[type="submit"]');
            var release = function () {
                if (window.vzReleaseForm) { window.vzReleaseForm(form); }
                button.disabled = false;
            };
            button.disabled = true;
            fetch(form.action, {
                method: 'POST', body: new FormData(form), credentials: 'same-origin',
                headers: { 'X-Requested-With': 'XMLHttpRequest' }
            }).then(function (response) {
                return response.json().then(function (data) { return { ok: response.ok, data: data }; });
            }).then(function (result) {
                release();
                if (!result.ok || !result.data.ok) {
                    toast(result.data.error || '', 'error');
                    return;
                }
                var label = form.querySelector('[data-bq-label]');
                if (label) { label.textContent = (label.dataset.incart || '{n}').replace('{n}', result.data.quantity); }
                button.classList.remove('vz-btn--primary');
                button.classList.add('vz-btn--tonal');
                var bar = document.querySelector('[data-bq-cartbar]');
                if (bar) {
                    bar.classList.remove('is-empty');
                    bar.querySelector('[data-bq-count]').textContent = result.data.count;
                    bar.querySelector('[data-bq-total]').textContent = result.data.subtotal;
                }
            }).catch(function () {
                release();
                form.submit();
            });
        });
    });

    /* ── Commande : livraison ou retrait ── */
    var checkout = document.querySelector('form[data-bq-checkout]');
    if (checkout) {
        var syncMode = function () {
            var checked = checkout.querySelector('input[name="mode"]:checked');
            var delivery = !checked || checked.value === 'delivery';
            checkout.querySelectorAll('[data-bq-delivery]').forEach(function (el) { el.hidden = !delivery; });
            checkout.querySelectorAll('[data-bq-pickup]').forEach(function (el) { el.hidden = delivery; });
        };
        checkout.querySelectorAll('input[name="mode"]').forEach(function (radio) {
            radio.addEventListener('change', syncMode);
        });
        syncMode();
    }

    /* ── Vérification des rayons ── */
    var review = document.querySelector('form[data-bq-review]');
    if (review) {
        var inputs = review.querySelectorAll('input[data-max]');
        var label = review.querySelector('[data-bq-review-label]');
        var syncReview = function () {
            var all = true, any = false;
            inputs.forEach(function (input) {
                var max = parseInt(input.dataset.max, 10);
                var value = parseInt(input.value, 10);
                if (isNaN(value) || value < 0) { value = 0; }
                if (value > max) { value = max; input.value = max; }
                if (value < max) { all = false; }
                if (value > 0) { any = true; }
                input.classList.toggle('is-short', value < max);
            });
            if (label) { label.textContent = all ? label.dataset.all : (any ? label.dataset.some : label.dataset.none); }
        };
        inputs.forEach(function (input) { input.addEventListener('input', syncReview); });
        review.querySelectorAll('[data-bq-none]').forEach(function (button) {
            button.addEventListener('click', function () {
                var input = button.parentNode.querySelector('input[data-max]');
                input.value = 0;
                syncReview();
            });
        });
        syncReview();
    }
    /* ── Fiche d'un article : un service n'a pas de stock ── */
    var kindBox = document.querySelector('[data-bq-kind]');
    if (kindBox) {
        var syncKind = function () {
            var checked = kindBox.querySelector('input[name="kind"]:checked');
            var service = !!checked && checked.value === 'service';
            kindBox.querySelectorAll('[data-bq-article-only]').forEach(function (el) { el.hidden = service; });
            kindBox.querySelectorAll('[data-bq-service-only]').forEach(function (el) { el.hidden = !service; });
        };
        kindBox.querySelectorAll('input[name="kind"]').forEach(function (input) { input.addEventListener('change', syncKind); });
        syncKind();
    }
})();
