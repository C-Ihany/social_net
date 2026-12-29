/* Boutiques du Bazar : ajout au panier sans recharger la page, choix du mode de réception,
   vérification des rayons par le commerçant. Sans ce script, tout fonctionne
   quand même (formulaires classiques). */
(function () {
    'use strict';

    function toast(message, type) {
        if (window.vzToast) { window.vzToast(message, type || 'info'); }
    }

    /* ── Rayons : on en choisit un, ses articles s'affichent ── */
    var rayons = document.querySelector('[data-bq-rayons]');
    if (rayons) {
        var chips = Array.prototype.slice.call(rayons.querySelectorAll('[data-bq-rayon]'));
        var showRayon = function (id) {
            var found = chips.some(function (c) { return c.getAttribute('data-bq-rayon') === id; });
            if (!found) { id = chips[0].getAttribute('data-bq-rayon'); }
            chips.forEach(function (c) {
                var on = c.getAttribute('data-bq-rayon') === id;
                c.classList.toggle('active', on);
                if (on) { c.setAttribute('aria-current', 'true'); } else { c.removeAttribute('aria-current'); }
            });
            document.querySelectorAll('.bq-rayon').forEach(function (s) { s.classList.toggle('is-shown', s.id === id); });
        };
        if (chips.length) {
            document.documentElement.classList.add('bq-rayons-on');
            showRayon((window.location.hash || '').slice(1));
            chips.forEach(function (c) {
                c.addEventListener('click', function (event) {
                    event.preventDefault();
                    var id = c.getAttribute('data-bq-rayon');
                    showRayon(id);
                    if (window.history.replaceState) { window.history.replaceState(null, '', '#' + id); }
                });
            });
        }
    }

    /* ── Réglages : jours et heures d'ouverture ── */
    var hours = document.querySelector('[data-bq-hours]');
    if (hours) {
        var dayRows = Array.prototype.slice.call(hours.querySelectorAll('[data-bq-day]'));
        var copy = hours.querySelector('[data-bq-hours-copy]');
        var isOn = function (row) { return row.querySelector('input[type="checkbox"]').checked; };
        var refreshHours = function () {
            dayRows.forEach(function (row) { row.classList.toggle('is-closed', !isOn(row)); });
            if (copy) { copy.hidden = dayRows.filter(isOn).length < 2; }
        };
        dayRows.forEach(function (row) { row.querySelector('input[type="checkbox"]').addEventListener('change', refreshHours); });
        if (copy) {
            /* Reprend les heures du premier jour coché sur tous les autres jours cochés */
            copy.addEventListener('click', function () {
                var open = dayRows.filter(isOn);
                var times = open[0].querySelectorAll('input[type="time"]');
                open.slice(1).forEach(function (row) {
                    var t = row.querySelectorAll('input[type="time"]');
                    t[0].value = times[0].value; t[1].value = times[1].value;
                });
            });
        }
        refreshHours();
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
    /* ── Fiche d'un article : liste au choix, une ligne de plus à chaque clic ── */
    var choices = document.querySelector('[data-bq-choices]');
    if (choices) {
        var addChoice = choices.querySelector('[data-bq-choice-add]');
        var spare = function () { return choices.querySelectorAll('[data-bq-choice-new][hidden]'); };
        addChoice.addEventListener('click', function () {
            var next = spare()[0];
            if (next) { next.hidden = false; next.querySelector('input[type="text"]').focus(); }
            addChoice.hidden = spare().length === 0;
        });
        addChoice.hidden = spare().length === 0;
        /* Une ligne déjà remplie (retour après une erreur) reste visible */
        choices.querySelectorAll('[data-bq-choice-new]').forEach(function (row) {
            if (row.querySelector('input[type="text"]').value) { row.hidden = false; }
        });
    }

    /* ── Fiche publique d'un article : une vignette touchée devient la grande photo ── */
    var thumbs = document.querySelector('[data-bq-thumbs]');
    var bigPhoto = document.querySelector('[data-bq-photo]');
    if (thumbs && bigPhoto) {
        thumbs.addEventListener('click', function (event) {
            var link = event.target.closest('.bq-thumb');
            if (!link) { return; }
            event.preventDefault();
            bigPhoto.src = link.getAttribute('href');
            thumbs.querySelectorAll('.bq-thumb').forEach(function (t) { t.classList.toggle('is-on', t === link); });
        });
    }

    /* ── Avis : « Répondre » ouvre le champ de réponse de la boutique ── */
    document.querySelectorAll('[data-bq-reply-open]').forEach(function (button) {
        button.addEventListener('click', function () {
            var form = button.parentNode.querySelector('[data-bq-reply-form]');
            form.hidden = false; button.hidden = true;
            form.querySelector('textarea').focus();
        });
    });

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
