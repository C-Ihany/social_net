/* ════════════════════════════════════════════════════════════════════════
   vz-core.js — socle commun d'interface Vazimba
   • vzToast(msg, opts)      : notification brève (remplace les toasts maison)
   • vzAlert(msg)            : remplace alert()  (toast d'avertissement, 5 s)
   • vzConfirm(opts)         : remplace confirm() → Promise<boolean>, en feuille
   • vzLayers                : pile des calques ouverts (feuilles, modales) pour
                               le bouton Retour Android et la touche Échap
   • vzLock / vzUnlock       : verrou de défilement unique, à compteur
   • garde anti double-soumission sur tous les formulaires POST
   • data-vz-confirm="…"     : confirmation avant soumission d'un formulaire
   • messages Django (#vz-flash) rendus en toasts
   • vzTimeAgo(date)         : « à l'instant · 5 min · 3 h · 2 j · 8 nov. » ; les
                               <time data-vz-since> sont rafraîchis chaque minute
   • vzCopy(text)            : presse-papiers + toast « Lien copié »
   • vzShare({title,url})    : partage natif, repli sur vzCopy
   • vzMenu(anchor, items)   : menu d'actions contextuel (feuille sur mobile,
                               popover sur bureau), items = [{icon,label,onClick,danger,href}]
   Libellés traduits fournis par base.html dans window.VZ_I18N.
   ════════════════════════════════════════════════════════════════════════ */
(function () {
    'use strict';
    var I18N = window.VZ_I18N || {};
    function t(key, fallback) { return I18N[key] || fallback; }

    /* ── Verrou de défilement à compteur ──────────────────────────────── */
    var _locks = 0;
    window.vzLock = function () {
        _locks++;
        document.body.classList.add('vz-lock');
    };
    window.vzUnlock = function (force) {
        _locks = force ? 0 : Math.max(0, _locks - 1);
        if (_locks === 0) document.body.classList.remove('vz-lock');
    };

    /* ── Pile des calques ouverts ─────────────────────────────────────── */
    var _layers = [];
    window.vzLayers = {
        push: function (closeFn) { _layers.push(closeFn); return closeFn; },
        remove: function (closeFn) {
            var i = _layers.lastIndexOf(closeFn);
            if (i >= 0) _layers.splice(i, 1);
        },
        closeTop: function () {
            var fn = _layers.pop();
            if (!fn) return false;
            try { fn(); } catch (e) {}
            return true;
        },
        count: function () { return _layers.length; }
    };
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && _layers.length) {
            e.preventDefault();
            window.vzLayers.closeTop();
        }
    });

    /* ── Toasts ──────────────────────────────────────────────────────── */
    var ICONS = { success: 'check_circle', error: 'error', warning: 'warning', info: 'info' };
    function _container() {
        var c = document.getElementById('vz-toasts');
        if (!c) {
            c = document.createElement('div');
            c.id = 'vz-toasts';
            c.setAttribute('role', 'status');
            c.setAttribute('aria-live', 'polite');
            (document.body || document.documentElement).appendChild(c);
        }
        return c;
    }
    function _el(tag, cls, text) {
        var el = document.createElement(tag);
        if (cls) el.className = cls;
        if (text != null) el.textContent = text;
        return el;
    }
    window.vzToast = function (msg, opts) {
        if (typeof opts === 'string') opts = { type: opts };
        if (typeof opts === 'number') opts = { duration: opts };
        opts = opts || {};
        var type = ICONS[opts.type] ? opts.type : 'info';
        var duration = (opts.duration != null) ? opts.duration : (type === 'error' ? 5000 : 3200);
        var box = _container();
        var item = _el('div', 'vz-toast vz-toast--' + type);
        item.appendChild(_el('span', 'material-icons', opts.icon || ICONS[type]));
        item.appendChild(_el('span', 'vz-toast-msg', String(msg == null ? '' : msg)));
        var timer = null;
        function close() {
            clearTimeout(timer);
            if (!item.parentNode) return;
            item.classList.add('vz-toast-out');
            setTimeout(function () { if (item.parentNode) item.parentNode.removeChild(item); }, 220);
        }
        if (opts.action && opts.action.label) {
            var a = _el('button', 'vz-toast-action', opts.action.label);
            a.type = 'button';
            a.onclick = function () { close(); try { opts.action.onClick && opts.action.onClick(); } catch (e) {} };
            item.appendChild(a);
        }
        if (!duration || opts.closable) {
            var x = _el('button', 'vz-toast-close');
            x.type = 'button';
            x.setAttribute('aria-label', t('close', 'Fermer'));
            x.appendChild(_el('span', 'material-icons', 'close'));
            x.onclick = close;
            item.appendChild(x);
        }
        /* 3 toasts visibles au plus */
        while (box.children.length >= 3) box.removeChild(box.firstChild);
        box.appendChild(item);
        if (duration) timer = setTimeout(close, duration);
        item.close = close;
        return item;
    };
    window.vzAlert = function (msg) {
        return window.vzToast(msg, { type: 'warning', duration: 5000, closable: true });
    };

    /* ── Confirmation en feuille ──────────────────────────────────────── */
    window.vzConfirm = function (opts) {
        if (typeof opts === 'string') opts = { text: opts };
        opts = opts || {};
        return new Promise(function (resolve) {
            var overlay = _el('div', 'vz-overlay');
            var dlg = _el('div', 'vz-dialog' + (opts.danger ? ' vz-dialog--danger' : ''));
            dlg.setAttribute('role', 'alertdialog');
            dlg.setAttribute('aria-modal', 'true');
            dlg.appendChild(_el('div', 'vz-dialog-handle'));
            var head = _el('div', 'vz-dialog-head');
            head.appendChild(_el('span', 'material-icons', opts.icon || (opts.danger ? 'delete_outline' : 'help_outline')));
            var title = _el('h3', 'vz-dialog-title', opts.title || t('confirmTitle', 'Confirmer'));
            title.id = 'vz-dlg-title-' + Date.now();
            dlg.setAttribute('aria-labelledby', title.id);
            head.appendChild(title);
            dlg.appendChild(head);
            if (opts.text) dlg.appendChild(_el('p', 'vz-dialog-text', opts.text));
            var actions = _el('div', 'vz-dialog-actions');
            var cancel = _el('button', 'vz-btn vz-btn--secondary', opts.cancelText || t('cancel', 'Annuler'));
            cancel.type = 'button';
            var ok = _el('button', 'vz-btn ' + (opts.danger ? 'vz-btn--danger' : 'vz-btn--primary'),
                         opts.confirmText || t('confirm', 'Confirmer'));
            ok.type = 'button';
            actions.appendChild(cancel); actions.appendChild(ok);
            dlg.appendChild(actions);
            overlay.appendChild(dlg);

            var done = false, previous = document.activeElement;
            function finish(value) {
                if (done) return; done = true;
                window.vzLayers.remove(closeFromLayer);
                overlay.classList.remove('open');
                window.vzUnlock();
                setTimeout(function () { if (overlay.parentNode) overlay.parentNode.removeChild(overlay); }, 200);
                try { previous && previous.focus && previous.focus(); } catch (e) {}
                resolve(value);
            }
            function closeFromLayer() { finish(false); }
            cancel.onclick = function () { finish(false); };
            ok.onclick = function () { finish(true); };
            overlay.addEventListener('click', function (e) { if (e.target === overlay) finish(false); });
            /* piège de focus minimal : Tab reste dans la boîte */
            dlg.addEventListener('keydown', function (e) {
                if (e.key !== 'Tab') return;
                var f = [cancel, ok];
                if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[1].focus(); }
                else if (!e.shiftKey && document.activeElement === f[1]) { e.preventDefault(); f[0].focus(); }
            });
            document.body.appendChild(overlay);
            window.vzLock();
            window.vzLayers.push(closeFromLayer);
            overlay.getBoundingClientRect();
            overlay.classList.add('open');
            setTimeout(function () { (opts.danger ? cancel : ok).focus(); }, 30);
        });
    };

    /* ── Formulaires : confirmation déclarative + garde anti double clic ── */
    function _submitButtons(form) {
        return Array.prototype.slice.call(
            form.querySelectorAll('button[type="submit"], input[type="submit"], button:not([type])')
        );
    }
    function _release(form) {
        if (form.dataset.vzSubmitting !== '1') return;
        delete form.dataset.vzSubmitting;
        _submitButtons(form).forEach(function (b) {
            b.classList.remove('is-loading');
            b.removeAttribute('aria-busy');
            if (b.dataset.vzWasDisabled !== '1') b.disabled = false;
            delete b.dataset.vzWasDisabled;
        });
    }
    window.vzReleaseForm = _release;

    /* Liens et boutons simples porteurs de data-vz-confirm */
    document.addEventListener('click', function (e) {
        var el = e.target.closest && e.target.closest('a[data-vz-confirm], button[type="button"][data-vz-confirm]');
        if (!el || el.dataset.vzConfirmed === '1') return;
        e.preventDefault();
        e.stopImmediatePropagation();
        window.vzConfirm({ text: el.dataset.vzConfirm, danger: el.hasAttribute('data-vz-danger'),
                           confirmText: el.dataset.vzConfirmLabel })
        .then(function (yes) {
            if (!yes) return;
            if (el.tagName === 'A' && el.getAttribute('href')) { window.location.href = el.href; return; }
            el.dataset.vzConfirmed = '1';
            el.click();
            setTimeout(function () { delete el.dataset.vzConfirmed; }, 0);
        });
    }, true);

    /* Phase de capture : intercepter avant les gestionnaires de la page */
    document.addEventListener('submit', function (e) {
        var form = e.target;
        if (!(form instanceof HTMLFormElement)) return;
        var submitter = e.submitter || null;
        var msg = (submitter && submitter.dataset.vzConfirm) || form.dataset.vzConfirm;
        if (!msg || form.dataset.vzConfirmed === '1') return;
        e.preventDefault();
        e.stopImmediatePropagation();
        var danger = (submitter && submitter.hasAttribute('data-vz-danger')) || form.hasAttribute('data-vz-danger');
        window.vzConfirm({ text: msg, danger: danger,
                           confirmText: (submitter && submitter.dataset.vzConfirmLabel) || form.dataset.vzConfirmLabel })
        .then(function (yes) {
            if (!yes) return;
            form.dataset.vzConfirmed = '1';
            if (form.requestSubmit) {
                try { submitter ? form.requestSubmit(submitter) : form.requestSubmit(); }
                catch (err) { form.submit(); }
            } else {
                form.submit();
            }
            setTimeout(function () { delete form.dataset.vzConfirmed; }, 0);
        });
    }, true);

    /* Phase de bouillonnement : s'exécute après les gestionnaires de la
       page ; si l'un d'eux a annulé l'envoi (fetch maison, validation), on
       ne touche à rien. */
    document.addEventListener('submit', function (e) {
        var form = e.target;
        if (!(form instanceof HTMLFormElement)) return;
        if (e.defaultPrevented || form.hasAttribute('data-no-guard')) return;
        if ((form.getAttribute('method') || 'get').toLowerCase() !== 'post') return;
        if (form.dataset.vzSubmitting === '1') { e.preventDefault(); return; }
        form.dataset.vzSubmitting = '1';
        var btns = _submitButtons(form);
        /* désactiver après la constitution des données du formulaire */
        setTimeout(function () {
            btns.forEach(function (b) {
                b.dataset.vzWasDisabled = b.disabled ? '1' : '0';
                b.classList.add('is-loading');
                b.setAttribute('aria-busy', 'true');
                b.disabled = true;
            });
        }, 0);
        setTimeout(function () { _release(form); }, 12000);
    }, false);
    window.addEventListener('pageshow', function () {
        document.querySelectorAll('form[data-vz-submitting="1"]').forEach(_release);
    });


    /* ── Dates relatives ──────────────────────────────────────────────── */
    var MONTHS = {
        fr: ['janv.', 'févr.', 'mars', 'avr.', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.'],
        en: ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'],
        mg: ['Jan', 'Feb', 'Mar', 'Apr', 'Mey', 'Jon', 'Jol', 'Aog', 'Sep', 'Okt', 'Nov', 'Des']
    };
    var UNITS = {
        fr: { m: ' min', h: ' h', d: ' j' },
        en: { m: ' min', h: ' h', d: ' d' },
        mg: { m: ' min', h: ' ora', d: ' andro' }
    };
    function _lang() { return (I18N.lang || document.documentElement.lang || 'fr').slice(0, 2); }
    window.vzTimeAgo = function (value, now) {
        var d = (value instanceof Date) ? value : new Date(value);
        if (isNaN(d.getTime())) return '';
        now = now || new Date();
        var lang = _lang(), u = UNITS[lang] || UNITS.fr, mo = MONTHS[lang] || MONTHS.fr;
        var s = Math.round((now - d) / 1000);
        if (s < 45) return t('justNow', "à l'instant");
        var m = Math.floor(s / 60);
        if (m < 60) return Math.max(m, 1) + u.m;
        var h = Math.floor(m / 60);
        if (h < 24) return h + u.h;
        var days = Math.floor(h / 24);
        if (days < 7) return days + u.d;
        var label = d.getDate() + ' ' + mo[d.getMonth()];
        return d.getFullYear() === now.getFullYear() ? label : label + ' ' + d.getFullYear();
    };
    function _refreshTimes() {
        var now = new Date();
        var nodes = document.querySelectorAll('time[data-vz-since]');
        for (var i = 0; i < nodes.length; i++) {
            var iso = nodes[i].getAttribute('datetime');
            if (!iso) continue;
            var label = window.vzTimeAgo(iso, now);
            if (label && nodes[i].textContent !== label) nodes[i].textContent = label;
        }
    }
    setInterval(_refreshTimes, 60000);
    document.addEventListener('visibilitychange', function () { if (!document.hidden) _refreshTimes(); });

    /* ── Application installée : modules natifs (Capacitor) ─────────── */
    function _plugin(name) {
        var cap = window.Capacitor;
        if (!cap || typeof cap.isNativePlatform !== 'function' || !cap.isNativePlatform()) return null;
        if (typeof cap.isPluginAvailable === 'function' && !cap.isPluginAvailable(name)) return null;
        return (cap.Plugins && cap.Plugins[name]) || null;
    }
    /* Petit retour tactile : 'light' (appui), 'medium' (menu, appui long), 'success'.
       Dans l'application : moteur haptique du téléphone ; ailleurs : vibration si elle existe. */
    window.vzHaptic = function (kind) {
        try {
            var h = _plugin('Haptics');
            if (h) {
                if (kind === 'success') h.notification({ type: 'SUCCESS' });
                else h.impact({ style: kind === 'medium' ? 'MEDIUM' : 'LIGHT' });
                return;
            }
            if (navigator.vibrate) navigator.vibrate(kind === 'medium' ? 14 : 8);
        } catch (e) {}
    };

    /* ── Presse-papiers et partage ───────────────────────────────────── */
    window.vzCopy = function (text, msg) {
        function ok() { window.vzToast(msg || t('copied', 'Lien copié'), 'success'); return true; }
        function legacy() {
            try {
                var ta = document.createElement('textarea');
                ta.value = text; ta.setAttribute('readonly', '');
                ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
                document.body.appendChild(ta); ta.select();
                var done = document.execCommand('copy');
                document.body.removeChild(ta);
                return done ? ok() : false;
            } catch (e) { return false; }
        }
        if (navigator.clipboard && navigator.clipboard.writeText) {
            return navigator.clipboard.writeText(text).then(ok, legacy);
        }
        return Promise.resolve(legacy());
    };
    window.vzShare = function (data) {
        data = data || {};
        var url = data.url || location.href;
        try { url = new URL(url, location.href).href; } catch (e) {}
        /* Application Android : la WebView n'a pas navigator.share → feuille de partage du système */
        var nativeShare = _plugin('Share');
        if (!navigator.share && nativeShare) {
            return nativeShare.share({ title: data.title || document.title, text: data.text || '', url: url })
                .then(function () { return true; })
                .catch(function (err) {
                    if (err && /cancel/i.test(String(err.message || err))) return false;
                    return window.vzCopy(url);
                });
        }
        if (navigator.share) {
            return navigator.share({ title: data.title || document.title, text: data.text || '', url: url })
                .then(function () { return true; })
                .catch(function (err) {
                    if (err && err.name === 'AbortError') return false;
                    return window.vzCopy(url);
                });
        }
        if (window.ZootShare && window.ZootShare.open) { window.ZootShare.open(url, data.title || ''); return Promise.resolve(true); }
        return window.vzCopy(url);
    };

    /* ── Enregistrer une photo ou une vidéo sur l'appareil ──────────────
       Navigateur : téléchargement classique. Application Android : gestionnaire de
       téléchargements du téléphone (module VzbFiles). Application iPhone : feuille
       du système (« Enregistrer l'image »), à défaut partage du lien. */
    window.vzSaveMedia = function (url, name) {
        try { url = new URL(url, location.href).href; } catch (e) {}
        name = name || 'vazimba';
        var files = _plugin('VzbFiles');
        if (files) {
            return files.download({ url: url, name: name })
                .then(function () { window.vzToast(t('saving', 'Enregistrement en cours…'), 'success'); return true; })
                .catch(function () { return window.vzShare({ url: url }); });
        }
        if (window.vzInApp && /VazimbaApp/i.test(navigator.userAgent || '') && navigator.share && window.File) {
            return fetch(url, { mode: 'cors' })
                .then(function (r) { if (!r.ok) throw new Error('http'); return r.blob(); })
                .then(function (blob) {
                    var ext = (blob.type.split('/')[1] || 'jpg').split(';')[0].replace('jpeg', 'jpg').replace('quicktime', 'mov');
                    var file = new File([blob], name + '.' + ext, { type: blob.type });
                    if (!navigator.canShare || !navigator.canShare({ files: [file] })) throw new Error('files');
                    return navigator.share({ files: [file] }).then(function () { return true; });
                })
                .catch(function (err) {
                    if (err && err.name === 'AbortError') return false;
                    return window.vzShare({ url: url });
                });
        }
        var a = document.createElement('a');
        a.href = url; a.download = name; a.target = '_blank'; a.rel = 'noopener';
        document.body.appendChild(a); a.click(); a.remove();
        return Promise.resolve(true);
    };

    /* ── Menu d'actions contextuel ───────────────────────────────────── */
    var _menuOpen = null;
    function _closeMenu() {
        var m = _menuOpen; if (!m) return;
        _menuOpen = null;
        window.vzLayers.remove(_closeMenu);
        m.overlay.classList.remove('open');
        if (m.sheet) window.vzUnlock();
        document.removeEventListener('click', m.onDoc, true);
        window.removeEventListener('resize', _closeMenu);
        window.removeEventListener('scroll', m.onScroll, true);
        setTimeout(function () { if (m.overlay.parentNode) m.overlay.parentNode.removeChild(m.overlay); }, 180);
        try { m.anchor && m.anchor.setAttribute('aria-expanded', 'false'); } catch (e) {}
        try { m.anchor && m.anchor.focus && m.anchor.focus(); } catch (e) {}
    }
    window.vzMenu = function (anchor, items, opts) {
        opts = opts || {};
        if (_menuOpen) { var same = _menuOpen.anchor === anchor; _closeMenu(); if (same) return; }
        items = (items || []).filter(Boolean);
        if (!items.length) return;
        var sheet = window.matchMedia('(max-width: 639px)').matches;
        var overlay = _el('div', 'vz-menu-overlay' + (sheet ? ' vz-menu-overlay--sheet' : ''));
        var menu = _el('div', 'vz-menu' + (sheet ? ' vz-menu--sheet' : ''));
        menu.setAttribute('role', 'menu');
        if (sheet) {
            menu.appendChild(_el('div', 'vz-dialog-handle'));
            if (opts.title) menu.appendChild(_el('div', 'vz-menu-title', opts.title));
        }
        items.forEach(function (it) {
            if (it === 'sep' || it.sep) { menu.appendChild(_el('div', 'vz-menu-sep')); return; }
            var row = _el(it.href ? 'a' : 'button', 'vz-menu-item' + (it.danger ? ' vz-menu-item--danger' : ''));
            if (it.href) row.href = it.href; else row.type = 'button';
            row.setAttribute('role', 'menuitem');
            if (it.icon) row.appendChild(_el('span', 'material-icons', it.icon));
            var txt = _el('span', 'vz-menu-label', it.label);
            row.appendChild(txt);
            if (it.hint) row.appendChild(_el('span', 'vz-menu-hint', it.hint));
            row.addEventListener('click', function (e) {
                if (!it.href) e.preventDefault();
                _closeMenu();
                try { it.onClick && it.onClick(e); } catch (err) { console.error(err); }
            });
            menu.appendChild(row);
        });
        if (sheet) {
            var cancel = _el('button', 'vz-menu-item vz-menu-cancel', t('cancel', 'Annuler'));
            cancel.type = 'button'; cancel.onclick = _closeMenu;
            menu.appendChild(cancel);
        }
        overlay.appendChild(menu);
        document.body.appendChild(overlay);

        if (!sheet && anchor && anchor.getBoundingClientRect) {
            var r = anchor.getBoundingClientRect();
            menu.style.position = 'fixed';
            menu.style.visibility = 'hidden';
            menu.style.display = 'block';
            var mw = menu.offsetWidth, mh = menu.offsetHeight;
            var left = Math.min(Math.max(8, r.right - mw), window.innerWidth - mw - 8);
            var top = r.bottom + 6;
            if (top + mh > window.innerHeight - 8) top = Math.max(8, r.top - mh - 6);
            menu.style.left = left + 'px'; menu.style.top = top + 'px';
            menu.style.visibility = '';
        }
        var state = {
            overlay: overlay, anchor: anchor, sheet: sheet,
            onDoc: function (e) { if (!menu.contains(e.target)) { e.preventDefault(); e.stopPropagation(); _closeMenu(); } },
            onScroll: function () { if (!sheet) _closeMenu(); }
        };
        _menuOpen = state;
        if (sheet) window.vzLock();
        window.vzLayers.push(_closeMenu);
        setTimeout(function () {
            document.addEventListener('click', state.onDoc, true);
            window.addEventListener('resize', _closeMenu);
            window.addEventListener('scroll', state.onScroll, true);
        }, 0);
        try { anchor && anchor.setAttribute('aria-expanded', 'true'); } catch (e) {}
        overlay.getBoundingClientRect();
        overlay.classList.add('open');
        menu.addEventListener('keydown', function (e) {
            var focusables = menu.querySelectorAll('.vz-menu-item');
            var idx = Array.prototype.indexOf.call(focusables, document.activeElement);
            if (e.key === 'ArrowDown') { e.preventDefault(); (focusables[idx + 1] || focusables[0]).focus(); }
            if (e.key === 'ArrowUp') { e.preventDefault(); (focusables[idx - 1] || focusables[focusables.length - 1]).focus(); }
        });
        setTimeout(function () { var f = menu.querySelector('.vz-menu-item'); f && f.focus(); }, 30);
        return _closeMenu;
    };
    /* Déclencheur déclaratif : <button data-vz-menu="id-du-template"> où le
       template contient des <a>/<button data-icon data-danger>. */
    document.addEventListener('click', function (e) {
        var btn = e.target.closest && e.target.closest('[data-vz-menu]');
        if (!btn) return;
        var tpl = document.getElementById(btn.getAttribute('data-vz-menu'));
        if (!tpl) return;
        e.preventDefault();
        var items = [];
        Array.prototype.forEach.call(tpl.content ? tpl.content.children : tpl.children, function (node) {
            if (node.tagName === 'HR') { items.push('sep'); return; }
            var clone = node;
            items.push({
                icon: node.getAttribute('data-icon'),
                label: node.textContent.trim(),
                danger: node.hasAttribute('data-danger'),
                href: node.tagName === 'A' ? node.getAttribute('href') : null,
                onClick: function () { if (node.tagName !== 'A') { var fn = node.getAttribute('data-onclick'); if (fn) { try { (new Function(fn)).call(btn); } catch (err) { console.error(err); } } } }
            });
        });
        window.vzMenu(btn, items, { title: btn.getAttribute('data-vz-menu-title') || '' });
    });

    /* ── Afficher / masquer le mot de passe ──────────────────────────── */
    function _pwToggles() {
        document.querySelectorAll('.auth-input-wrap > input[type="password"], .vz-field input[type="password"], .edit-input-wrap > input[type="password"]').forEach(function (inp) {
            if (inp.dataset.vzPw === '1') return;
            inp.dataset.vzPw = '1';
            var b = _el('button', 'vz-pw-toggle');
            b.type = 'button';
            b.setAttribute('aria-label', t('showPassword', 'Afficher le mot de passe'));
            b.setAttribute('aria-pressed', 'false');
            b.appendChild(_el('span', 'material-icons', 'visibility'));
            b.addEventListener('click', function () {
                var show = inp.type === 'password';
                inp.type = show ? 'text' : 'password';
                b.firstChild.textContent = show ? 'visibility_off' : 'visibility';
                b.setAttribute('aria-pressed', show ? 'true' : 'false');
                b.setAttribute('aria-label', show ? t('hidePassword', 'Masquer le mot de passe') : t('showPassword', 'Afficher le mot de passe'));
                inp.focus();
            });
            inp.parentNode.insertBefore(b, inp.nextSibling);
        });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', _pwToggles); else _pwToggles();

    /* ── Messages Django → toasts ─────────────────────────────────────── */
    function _flash() {
        var node = document.getElementById('vz-flash');
        if (!node) return;
        var list = [];
        try { list = JSON.parse(node.textContent || '[]'); } catch (e) {}
        node.parentNode && node.parentNode.removeChild(node);
        list.forEach(function (m, i) {
            var tags = String(m.t || '');
            var type = /error|danger/.test(tags) ? 'error' : /success/.test(tags) ? 'success'
                     : /warning/.test(tags) ? 'warning' : 'info';
            setTimeout(function () { window.vzToast(m.m, { type: type, duration: type === 'error' ? 6000 : 4000 }); }, 150 * i);
        });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', _flash);
    else _flash();
})();

/* ── Application installée : repères + « tirer pour rafraîchir » ─────────────
   Dans l'application (Android / iOS) et dans la PWA installée, il n'y a pas de
   bouton « recharger » : on tire la page vers le bas, comme partout ailleurs.
   Dans un navigateur, le geste natif existe déjà : on ne le double pas. */
(function () {
    'use strict';
    var root = document.documentElement, ua = navigator.userAgent || '';
    var inApp = /VazimbaApp/i.test(ua);
    var standalone = (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) || navigator.standalone === true;
    if (inApp) root.classList.add('vz-app');
    if (inApp && /iOS/i.test(ua)) root.classList.add('vz-app-ios');
    if (inApp && /Android/i.test(ua)) root.classList.add('vz-app-android');
    if (standalone) root.classList.add('vz-standalone');
    window.vzInApp = inApp || standalone;
    if (!window.vzInApp || !('ontouchstart' in window)) return;
    root.classList.add('vz-ptr-on');

    var THRESHOLD = 72, MAX = 120;
    var startY = 0, pulling = false, dist = 0, busy = false, typed = false, el = null;

    // Un texte en cours de saisie serait perdu par le rechargement
    document.addEventListener('input', function (e) {
        var t = e.target;
        if (t && (t.tagName === 'TEXTAREA' || (t.tagName === 'INPUT' && !/search/i.test(t.type || '')))) typed = !!t.value;
    }, true);

    function blocked(target) {
        if (busy || typed) return true;
        if ((window.scrollY || root.scrollTop || 0) > 0) return true;
        if (document.body.classList.contains('modal-open') || document.body.hasAttribute('data-vz-no-ptr')) return true;
        if (document.querySelector('.vz-overlay.open, .vz-overlay.is-open, .create-sheet-overlay.open, .vz-lightbox.open, [data-vz-no-ptr], .zs-viewer.open, .leaflet-container')) return true;
        // Départ dans une zone qui défile elle-même (carrousel, liste, conversation) ou dans un champ
        for (var n = target; n && n !== document.body && n.nodeType === 1; n = n.parentNode) {
            if (/^(INPUT|TEXTAREA|SELECT|CANVAS|VIDEO)$/.test(n.tagName) || n.isContentEditable) return true;
            var cs = getComputedStyle(n);
            if (/(auto|scroll)/.test(cs.overflowY) && n.scrollHeight > n.clientHeight + 1 && n.scrollTop > 0) return true;
            if (cs.position === 'fixed') return true;
        }
        return false;
    }

    function indicator() {
        if (el) return el;
        el = document.createElement('div');
        el.className = 'vz-ptr';
        el.setAttribute('aria-hidden', 'true');
        el.innerHTML = '<span class="material-icons">refresh</span>';
        document.body.appendChild(el);
        return el;
    }
    function render() {
        var i = indicator(), d = Math.min(dist, MAX);
        i.style.transform = 'translate(-50%,' + (d - 48) + 'px)';
        i.style.opacity = String(Math.min(1, d / THRESHOLD));
        i.firstChild.style.transform = 'rotate(' + Math.round(d * 3) + 'deg)';
        i.classList.toggle('is-ready', dist >= THRESHOLD);
    }
    function reset() {
        if (!el) return;
        el.classList.remove('is-ready');
        el.style.transition = 'transform .2s, opacity .2s';
        el.style.transform = 'translate(-50%,-48px)'; el.style.opacity = '0';
        setTimeout(function () { if (el) el.style.transition = ''; }, 220);
    }

    document.addEventListener('touchstart', function (e) {
        pulling = false; dist = 0;
        if (e.touches.length !== 1 || blocked(e.target)) return;
        startY = e.touches[0].clientY; pulling = true;
    }, { passive: true });
    document.addEventListener('touchmove', function (e) {
        if (!pulling) return;
        var dy = e.touches[0].clientY - startY;
        if (dy <= 0 || (window.scrollY || 0) > 0) { if (dist) { dist = 0; reset(); } if (dy < -10) pulling = false; return; }
        dist = dy * 0.5;                       // résistance
        render();
    }, { passive: true });
    function end() {
        if (!pulling) return;
        pulling = false;
        if (dist >= THRESHOLD) {
            busy = true;
            window.vzHaptic('light');
            var i = indicator();
            i.classList.add('is-loading');
            i.style.transition = 'transform .15s'; i.style.transform = 'translate(-50%,' + (THRESHOLD - 48) + 'px)'; i.style.opacity = '1';
            // Une page peut fournir son propre rafraîchissement (renvoie une promesse) ; sinon on recharge
            var done = function () { busy = false; i.classList.remove('is-loading'); reset(); };
            try {
                var r = typeof window.vzOnPullRefresh === 'function' ? window.vzOnPullRefresh() : null;
                if (r && typeof r.then === 'function') { r.then(done, done); return; }
            } catch (err) {}
            window.location.reload();
        } else if (dist) { reset(); }
        dist = 0;
    }
    document.addEventListener('touchend', end, { passive: true });
    document.addEventListener('touchcancel', function () { pulling = false; dist = 0; reset(); }, { passive: true });
})();


/* ── Bouton « Partager » générique : <button data-vz-share data-url data-title
      data-feed="adresse POST du partage dans le fil" data-kind data-id>.
      Ouvre un menu : mon fil Vazimba, Facebook, WhatsApp, copier le lien, autres applications. ── */
(function () {
    'use strict';
    function csrf() {
        var m = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
        if (m) return decodeURIComponent(m[1]);
        var i = document.querySelector('input[name="csrfmiddlewaretoken"]');
        return i ? i.value : '';
    }
    function label(key, fallback) {
        var t = (window.VZ_I18N && window.VZ_I18N[key]) || '';
        return t || fallback;
    }
    function toFeed(btn) {
        var fd = new FormData();
        fd.append('kind', btn.dataset.kind || '');
        fd.append('id', btn.dataset.id || '');
        fd.append('csrfmiddlewaretoken', csrf());
        fetch(btn.dataset.feed, { method: 'POST', body: fd, credentials: 'same-origin',
                                  headers: { 'X-Requested-With': 'XMLHttpRequest' } })
            .then(function (r) { return r.json().catch(function () { return {}; }); })
            .then(function (d) {
                if (window.vzToast) window.vzToast(d.message || d.error || label('shareError', 'Le partage a échoué.'), d.ok ? 'success' : 'error');
            })
            .catch(function () { if (window.vzToast) window.vzToast(label('shareError', 'Le partage a échoué.'), 'error'); });
    }
    document.addEventListener('click', function (event) {
        var btn = event.target.closest && event.target.closest('[data-vz-share]');
        if (!btn) return;
        event.preventDefault();
        var url = btn.dataset.url || location.href;
        try { url = new URL(url, location.href).href; } catch (e) {}
        var title = btn.dataset.title || document.title;
        var items = [];
        if (btn.dataset.feed) {
            items.push({ icon: 'dynamic_feed', label: label('shareFeed', 'Dans mon fil Vazimba'), onClick: function () {
                var go = function () { toFeed(btn); };
                if (window.vzConfirm) {
                    window.vzConfirm({ text: label('shareFeedConfirm', 'Publier ce partage dans votre fil ?'), confirmText: label('shareVerb', 'Partager') })
                        .then(function (yes) { if (yes) go(); });
                } else { go(); }
            } });
            items.push('sep');
        }
        items.push({ icon: 'facebook', label: 'Facebook', onClick: function () {
            window.open('https://www.facebook.com/sharer/sharer.php?u=' + encodeURIComponent(url), '_blank', 'noopener');
        } });
        items.push({ icon: 'chat', label: 'WhatsApp', onClick: function () {
            window.open('https://wa.me/?text=' + encodeURIComponent(title + ' ' + url), '_blank', 'noopener');
        } });
        items.push({ icon: 'link', label: label('copyLink', 'Copier le lien'), onClick: function () { window.vzCopy(url); } });
        if (navigator.share || (window.Capacitor && window.Capacitor.Plugins && window.Capacitor.Plugins.Share)) {
            items.push({ icon: 'ios_share', label: label('shareOther', 'Autres applications…'), onClick: function () { window.vzShare({ title: title, url: url }); } });
        }
        window.vzMenu(btn, items, { title: label('shareVerb', 'Partager') });
    });
})();


/* ── Sourdine d'une conversation : entrée de menu (chat à deux et de groupe) ──
   window.VZ_MUTED = ['room:3', …] est posé par la page ; vzMuteItem('room:3') rend l'entrée
   « Mettre en sourdine » / « Réactiver les notifications » pour vzMenu. */
(function () {
    'use strict';
    function csrf() {
        var m = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
        return window.VZ_CSRF || (m ? decodeURIComponent(m[1]) : '');
    }
    window.vzMuteItem = function (thread) {
        var list = window.VZ_MUTED = window.VZ_MUTED || [];
        var t = window.VZ_I18N || {};
        var muted = list.indexOf(thread) !== -1;
        return {
            icon: muted ? 'notifications' : 'notifications_off',
            label: muted ? (t.unmute || 'Réactiver les notifications') : (t.mute || 'Mettre en sourdine'),
            onClick: function () {
                var fd = new FormData();
                fd.append('thread', thread);
                fd.append('on', muted ? '0' : '1');
                fd.append('csrfmiddlewaretoken', csrf());
                fetch('/notif/sourdine/', { method: 'POST', body: fd, credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest' } })
                    .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
                    .then(function (d) {
                        var i = list.indexOf(thread);
                        if (d.muted && i === -1) list.push(thread);
                        if (!d.muted && i !== -1) list.splice(i, 1);
                        if (window.vzToast) window.vzToast(d.muted ? (t.muted || 'Conversation en sourdine') : (t.unmuted || 'Notifications réactivées'));
                    })
                    .catch(function () { if (window.vzToast) window.vzToast(t.shareError || 'Une erreur est survenue', 'error'); });
            }
        };
    };
})();
