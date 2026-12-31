/* Conversation de groupe : messages en temps réel et appel vocal à plusieurs.
   Page : chat/templates/chat/group_room.html — serveur : chat/group_consumer.py.

   L'appel est « en maille » : chaque appareil ouvre une connexion WebRTC directe avec chacun
   des autres participants (jusqu'à 10). Celui qui ARRIVE propose la connexion à ceux qui sont
   déjà là ; le serveur ne fait que passer les messages de mise en relation. */
(function () {
    'use strict';

    var cfg = JSON.parse(document.getElementById('gc-config').textContent);
    var T = cfg.t;
    var ME = cfg.userId;
    var $ = function (id) { return document.getElementById(id); };
    var log = $('id_chat_log');
    var input = $('id_chat_message_input');
    var sendBtn = $('id_chat_message_submit');
    var wsDot = $('ws-status-dot');

    function el(tag, cls, text) {
        var e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    }
    function icon(name) { var s = el('span', 'material-icons', name); s.setAttribute('aria-hidden', 'true'); return s; }
    function toast(msg, type) { if (window.vzToast) window.vzToast(msg, type || 'info'); }
    function pad(n) { return (n < 10 ? '0' : '') + n; }
    function csrf() {
        var f = document.querySelector('input[name=csrfmiddlewaretoken]');
        return f ? f.value : '';
    }

    /* ══ Affichage des messages ══════════════════════════════════════════════
       #id_chat_log est en « column-reverse » : le premier enfant est le message le plus récent. */
    var known = {};          // identifiants déjà affichés
    var oldestId = null;
    var hasMore = false;
    var loading = false;

    function dayKey(ts) { var d = new Date(ts); return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()); }
    function dayLabel(ts) {
        var d = new Date(ts), now = new Date();
        var a = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
        var b = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
        var diff = Math.round((b - a) / 86400000);
        if (diff === 0) return T.today;
        if (diff === 1) return T.yesterday;
        return pad(d.getDate()) + '/' + pad(d.getMonth() + 1) + '/' + d.getFullYear();
    }
    function hm(ts) { var d = new Date(ts); return pad(d.getHours()) + ':' + pad(d.getMinutes()); }

    function setText(target, text) {
        try { target.innerHTML = window.validateText(text); }
        catch (e) { target.textContent = text; target.classList.add('msg-plain'); }
    }

    function footer(m) {
        var f = el('div', 'bubble-footer');
        if (m.edited) f.appendChild(el('span', 'bubble-edited', T.edited));
        f.appendChild(el('span', 'bubble-time', hm(m.ts)));
        return f;
    }

    function systemText(m) {
        var p = (m.content || '').split('|');
        var tpl = T.sys[p[0]];
        if (!tpl) return '';
        return tpl.replace('{a}', p[1] || '').replace('{t}', p[2] || '').replace('{x}', p.slice(3).join('|'));
    }

    function fileNode(m) {
        var box = el('div', 'msg-file-bubble msg-file-bubble--' + m.file_type);
        if (m.file_type === 'image') {
            var img = el('img', 'chat-img');
            img.src = m.file_url; img.alt = m.file_name || ''; img.loading = 'lazy';
            img.addEventListener('click', function () { openLightbox(m.file_url); });
            box.appendChild(img);
        } else if (m.file_type === 'video') {
            var v = el('video');
            v.src = m.file_url; v.controls = true; v.preload = 'metadata'; v.playsInline = true;
            box.appendChild(v);
        } else if (m.file_type === 'voice') {
            var a = el('audio', 'gc-audio');
            a.src = m.file_url; a.controls = true; a.preload = 'metadata';
            box.appendChild(a);
        } else {
            var link = el('a', 'msg-file-doc');
            link.href = m.file_url; link.target = '_blank'; link.rel = 'noopener';
            var ic = el('div', 'file-icon'); ic.appendChild(icon('description'));
            var info = el('div', 'file-info');
            info.appendChild(el('div', 'file-name', m.file_name || T.file));
            info.appendChild(el('div', 'file-dl', T.download));
            link.appendChild(ic); link.appendChild(info);
            box.appendChild(link);
        }
        var ff = el('div', 'file-footer');
        ff.appendChild(el('span', 'bubble-time', hm(m.ts)));
        box.appendChild(ff);
        return box;
    }

    function deletedBubble(m) {
        var b = el('div', 'msg-p msg-deleted');
        var body = el('div', 'msg-deleted-body');
        var ic = icon('block'); ic.classList.add('msg-deleted-icon');
        body.appendChild(ic);
        body.appendChild(el('span', null, T.deleted));
        b.appendChild(body);
        b.appendChild(footer(m));
        return b;
    }

    function previewOf(m) {
        if (m.file_url) return m.file_type === 'voice' ? T.voice : (m.file_name || T.file);
        return (m.content || '').trim().substring(0, 100);
    }

    function buildRow(m) {
        if (m.kind === 'system') {
            var sys = el('div', 'gc-system');
            sys.appendChild(el('span', null, systemText(m)));
            sys.setAttribute('data-msg-id', m.id);
            sys.setAttribute('data-day', dayKey(m.ts));
            sys.setAttribute('data-label', dayLabel(m.ts));
            return sys;
        }
        var own = String(m.user_id) === String(ME);
        var row = el('div', 'message-container ' + (own ? 'own-msg' : 'friend-msg'));
        row.setAttribute('data-msg-id', m.id);
        row._msg = m;
        row.setAttribute('data-uid', m.user_id == null ? '' : m.user_id);
        row.setAttribute('data-day', dayKey(m.ts));
        row.setAttribute('data-label', dayLabel(m.ts));

        var avatar = el('img', 'profile-image rounded-circle');
        avatar.alt = ''; avatar.src = m.image || cfg.defaultAvatar;
        avatar.onerror = function () { avatar.onerror = null; avatar.src = cfg.defaultAvatar; };
        row.appendChild(avatar);

        var wrap = el('div', 'msg-content-wrap');
        if (!own) {
            var meta = el('div', 'msg-meta');
            meta.appendChild(el('span', 'username-span', m.username || ''));
            wrap.appendChild(meta);
        }
        var bw = el('div', 'msg-bubble-wrap');
        if (m.deleted) {
            row.classList.add('is-deleted');
            bw.appendChild(deletedBubble(m));
            wrap.appendChild(bw); row.appendChild(wrap);
            return row;
        }
        if (m.file_url) {
            bw.appendChild(fileNode(m));
        } else {
            var bubble = el('div', 'msg-p');
            if (m.reply) {
                var q = el('div', 'msg-quote');
                q.appendChild(el('span', 'msg-quote-author', m.reply.username || ''));
                q.appendChild(el('div', 'msg-quote-body', m.reply.deleted ? T.deleted : (m.reply.content || '')));
                q.addEventListener('click', function () { flash(m.reply.id); });
                bubble.appendChild(q);
            }
            var text = el('span', 'msg-text');
            setText(text, m.content || '');
            bubble.appendChild(text);
            bubble.appendChild(footer(m));
            bw.appendChild(bubble);
        }
        wrap.appendChild(bw);
        row.appendChild(wrap);

        /* Actions du message : bouton ⋯ (ordinateur) ou appui long (téléphone), comme dans le
           chat à deux. */
        function openMenu(anchor) {
            if (row.classList.contains('is-deleted')) return;
            var items = [{ icon: 'reply', label: T.reply,
                           onClick: function () { startReply(m.id, m.username, previewOf(m)); } }];
            if (!m.file_url && m.content) {
                items.push({ icon: 'content_copy', label: T.copy,
                             onClick: function () { window.vzCopy(m.content, T.copied); } });
            }
            if (own && !m.file_url && m.content && Date.now() - m.ts < 24 * 3600 * 1000) {
                items.push({ icon: 'edit', label: T.edit, onClick: function () { startEdit(m); } });
            }
            if (own) {
                items.push('sep', { icon: 'delete_outline', label: T.del, danger: true, onClick: function () {
                    window.vzConfirm({ text: T.delQ, danger: true }).then(function (yes) {
                        if (yes) wsSend({ command: 'delete', id: m.id });
                    });
                } });
            }
            window.vzMenu(anchor, items);
        }
        var more = el('button', 'vz-tap msg-more-btn');
        more.type = 'button'; more.title = T.more; more.setAttribute('aria-label', T.more);
        more.appendChild(icon('more_horiz'));
        more.addEventListener('click', function (e) { e.stopPropagation(); openMenu(more); });
        row.appendChild(more);
        var press = null;
        bw.addEventListener('touchstart', function () {
            clearTimeout(press);
            press = setTimeout(function () { if (window.vzHaptic) window.vzHaptic('light'); openMenu(bw); }, 480);
        }, { passive: true });
        ['touchend', 'touchmove', 'touchcancel'].forEach(function (ev) {
            bw.addEventListener(ev, function () { clearTimeout(press); }, { passive: true });
        });
        bw.addEventListener('contextmenu', function (e) { e.preventDefault(); openMenu(bw); });
        return row;
    }

    function flash(id) {
        var row = log.querySelector('[data-msg-id="' + id + '"]');
        if (!row) return;
        row.scrollIntoView({ block: 'center', behavior: 'smooth' });
        row.classList.add('gc-flash');
        setTimeout(function () { row.classList.remove('gc-flash'); }, 1400);
    }

    /* Étiquettes de date et regroupement des messages d'une même personne (photo et nom une
       seule fois par série) : recalculés après chaque ajout. */
    function regroup() {
        var i, seps = log.querySelectorAll('.date-separator');
        for (i = 0; i < seps.length; i++) seps[i].remove();
        var rows = Array.prototype.slice.call(log.querySelectorAll('[data-msg-id]'));   // du plus récent au plus ancien
        for (i = 0; i < rows.length; i++) {
            var row = rows[i], newer = rows[i - 1], older = rows[i + 1];
            var uid = row.getAttribute('data-uid'), day = row.getAttribute('data-day');
            if (row.classList.contains('message-container')) {
                var sameNewer = newer && newer.classList.contains('message-container') &&
                                newer.getAttribute('data-uid') === uid && newer.getAttribute('data-day') === day;
                var sameOlder = older && older.classList.contains('message-container') &&
                                older.getAttribute('data-uid') === uid && older.getAttribute('data-day') === day;
                row.classList.toggle('gc-no-avatar', !!sameNewer);
                row.classList.toggle('gc-no-name', !!sameOlder);
                row.classList.toggle('gc-run-end', !sameNewer);
            }
            if (!older || older.getAttribute('data-day') !== day) {
                var sep = el('div', 'date-separator');
                sep.appendChild(el('span', 'date-sep-inner', row.getAttribute('data-label')));
                log.insertBefore(sep, row.nextSibling);
            }
        }
        var empty = log.querySelector('.gc-empty');
        if (!rows.length && !empty) log.appendChild(el('div', 'gc-empty', T.empty));
        else if (rows.length && empty) empty.remove();
    }

    function addNewest(m) {
        if (known[m.id]) return false;
        known[m.id] = true;
        log.insertBefore(buildRow(m), log.firstChild);
        if (oldestId === null || m.id < oldestId) oldestId = m.id;
        return true;
    }
    function addOlder(m) {
        if (known[m.id]) return false;
        known[m.id] = true;
        log.appendChild(buildRow(m));
        if (oldestId === null || m.id < oldestId) oldestId = m.id;
        return true;
    }

    function loadPage(first) {
        if (loading) return;
        loading = true;
        var url = cfg.messagesUrl + (!first && oldestId ? '?before=' + oldestId : '');
        fetch(url, { credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest' } })
            .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
            .then(function (data) {
                if (first) {
                    // (première page, ou rattrapage après une coupure : seuls les nouveaux s'ajoutent)
                    var fresh = data.messages.filter(function (m) { return !known[m.id]; });
                    var catchUp = Object.keys(known).length > 0;
                    if (catchUp) fresh.reverse().forEach(addNewest);
                    else { fresh.forEach(addOlder); hasMore = data.more; }
                } else {
                    data.messages.forEach(addOlder);
                    hasMore = data.more;
                }
                regroup();
                if (first) log.scrollTop = 0;
            })
            .catch(function () {})
            .then(function () { loading = false; });
    }

    log.addEventListener('scroll', function () {
        if (!hasMore || loading) return;
        // (liste inversée : scrollTop part de 0 en bas et devient négatif en remontant)
        if (log.scrollHeight - log.clientHeight + log.scrollTop < 120) loadPage(false);
    }, { passive: true });

    function nearBottom() { return Math.abs(log.scrollTop) < 160; }

    function onMessage(m) {
        var stick = nearBottom() || String(m.user_id) === String(ME);
        if (!addNewest(m)) return;
        regroup();
        if (stick) log.scrollTop = 0;
        if (m.kind !== 'system') hideTyping(m.user_id);
    }

    function onDeleted(id) {
        var row = log.querySelector('.message-container[data-msg-id="' + id + '"]');
        if (!row) return;
        var wrap = row.querySelector('.msg-bubble-wrap');
        var time = row.querySelector('.bubble-time');
        var fake = { ts: Date.now() };
        var bubble = deletedBubble(fake);
        if (time) bubble.querySelector('.bubble-time').textContent = time.textContent;
        wrap.innerHTML = '';
        wrap.appendChild(bubble);
        row.classList.add('is-deleted');
        row.querySelectorAll('.msg-more-btn').forEach(function (b) { b.remove(); });
    }

    /* ══ Lightbox ════════════════════════════════════════════════════════════ */
    var lightbox = $('chat-lightbox');
    function openLightbox(src) { $('chat-lightbox-img').src = src; lightbox.hidden = false; }
    lightbox.addEventListener('click', function () { lightbox.hidden = true; $('chat-lightbox-img').src = ''; });

    /* ══ Connexion temps réel ════════════════════════════════════════════════ */
    var ws = null, wsDelay = 1000, wsTimer = null, everOpen = false, gone = false;

    function wsSend(obj) {
        if (ws && ws.readyState === WebSocket.OPEN) { ws.send(JSON.stringify(obj)); return true; }
        return false;
    }
    function setOffline(off) {
        if (!wsDot) return;
        wsDot.hidden = !off;
        wsDot.title = off ? T.offline : '';
        wsDot.classList.toggle('is-off', off);
    }

    function connect() {
        if (gone) return;
        var scheme = location.protocol === 'https:' ? 'wss://' : 'ws://';
        ws = new WebSocket(scheme + location.host + '/chat-groupe/' + cfg.groupId + '/');
        ws.onopen = function () {
            wsDelay = 1000;
            setOffline(false);
            if (everOpen) loadPage(true);          // rattrapage après une coupure
            everOpen = true;
            if (Call.active) Call.rejoin();
        };
        ws.onmessage = function (e) {
            var d;
            try { d = JSON.parse(e.data); } catch (err) { return; }
            switch (d.event) {
                case 'hello':         Call.onState(d.call || []); break;
                case 'message':       onMessage(d.message); break;
                case 'deleted':       onDeleted(d.id); break;
                case 'edited':        onEdited(d); break;
                case 'typing':        showTyping(d.user_id, d.username); break;
                case 'members':       onMembersChanged(); break;
                case 'removed':       if (String(d.user_id) === String(ME)) kickedOut(); else Call.onLeft(d.user_id); break;
                case 'call_state':    Call.onState(d.participants || []); break;
                case 'call_joined':   Call.onJoined(d.peers || []); break;
                case 'call_left':     Call.onLeft(d.user_id); break;
                case 'call_signal':   Call.onSignal(d.from, d.data); break;
                case 'call_mute':     Call.onMute(d.user_id, d.muted); break;
                case 'call_replaced': Call.end(true); toast(T.callReplaced); break;
                case 'call_refused':  Call.end(true); toast(T.callFull, 'warning'); break;
            }
        };
        ws.onclose = function () {
            if (gone) return;
            setOffline(true);
            clearTimeout(wsTimer);
            wsTimer = setTimeout(connect, wsDelay);
            wsDelay = Math.min(wsDelay * 2, 15000);
        };
        ws.onerror = function () { try { ws.close(); } catch (e) {} };
    }

    document.addEventListener('visibilitychange', function () {
        if (!document.hidden && !gone && (!ws || ws.readyState === WebSocket.CLOSED)) {
            clearTimeout(wsTimer); wsDelay = 1000; connect();
        }
    });

    function kickedOut() {
        gone = true;
        Call.end(true);
        try { ws.close(); } catch (e) {}
        toast(T.removed, 'warning');
        setTimeout(function () { location.href = cfg.listUrl; }, 1600);
    }

    var membersStale = false;
    function onMembersChanged() {
        /* La liste des membres est écrite par le serveur dans la page : on la recharge, sauf si
           cela ferait perdre un message en cours d'écriture ou couperait l'appel. */
        if (Call.active || input.value.trim() || !$('gc-info').hidden) { membersStale = true; return; }
        location.reload();
    }

    /* ══ « X écrit… » ════════════════════════════════════════════════════════ */
    var typing = {}, typingEl = $('chat-typing-indicator'), typingText = $('chat-typing-text');
    function renderTyping() {
        var names = Object.keys(typing).map(function (k) { return typing[k].name; });
        typingEl.classList.toggle('visible', names.length > 0);
        if (names.length) typingText.textContent = names.slice(0, 2).join(', ') + ' ' + T.typing;
    }
    function showTyping(uid, name) {
        if (typing[uid]) clearTimeout(typing[uid].timer);
        typing[uid] = { name: name, timer: setTimeout(function () { hideTyping(uid); }, 3500) };
        renderTyping();
    }
    function hideTyping(uid) {
        if (!typing[uid]) return;
        clearTimeout(typing[uid].timer);
        delete typing[uid];
        renderTyping();
    }
    var lastTypingSent = 0;
    function announceTyping() {
        var now = Date.now();
        if (now - lastTypingSent < 2500) return;
        lastTypingSent = now;
        wsSend({ command: 'typing' });
    }

    /* ══ Réponse (citation) ══════════════════════════════════════════════════ */
    var replyTo = null;
    function startReply(id, name, text) {
        replyTo = id;
        $('reply-preview-author').textContent = name || '';
        $('reply-preview-body').textContent = (text || '').substring(0, 80);
        $('reply-preview').classList.add('active');
        input.focus();
    }
    function cancelReply() {
        replyTo = null; $('reply-preview').classList.remove('active');
        if (editing) { editing = null; input.value = ''; if (typeof autoGrow === 'function') autoGrow(); }
    }
    /* Corriger son message : le texte revient dans le champ, « Envoyer » enregistre */
    var editing = null;
    function startEdit(m) {
        cancelReply();
        editing = m;
        $('reply-preview-author').textContent = T.editing;
        $('reply-preview-body').textContent = (m.content || '').substring(0, 80);
        $('reply-preview').classList.add('active');
        input.value = m.content || '';
        if (typeof autoGrow === 'function') autoGrow();
        input.focus();
    }
    function onEdited(d) {
        var row = log.querySelector('.message-container[data-msg-id="' + d.id + '"]');
        if (!row) return;
        var text = row.querySelector('.msg-text');
        if (text) setText(text, d.content || '');
        if (row._msg) { row._msg.content = d.content; row._msg.edited = true; }
        var foot = row.querySelector('.bubble-footer');
        if (foot && !foot.querySelector('.bubble-edited')) foot.insertBefore(el('span', 'bubble-edited', T.edited), foot.firstChild);
    }
    $('reply-cancel-btn').addEventListener('click', cancelReply);

    /* ══ Fichier joint ═══════════════════════════════════════════════════════ */
    var fileInput = $('chat-file-input'), pendingFile = null;
    var filePreview = $('file-preview-container'), progress = $('chat-upload-progress');
    $('chat-attach-btn').addEventListener('click', function () { fileInput.click(); });
    fileInput.addEventListener('change', function () {
        pendingFile = fileInput.files[0] || null;
        if (pendingFile && pendingFile.size > 25 * 1024 * 1024) {
            toast('25 Mo max.', 'warning'); pendingFile = null; fileInput.value = '';
        }
        $('file-preview-name').textContent = pendingFile ? pendingFile.name : '';
        filePreview.style.display = pendingFile ? 'flex' : 'none';
        if (pendingFile) input.focus();
    });
    function clearFile() { pendingFile = null; fileInput.value = ''; filePreview.style.display = 'none'; }
    $('gc-file-clear').addEventListener('click', clearFile);

    function upload(file) {
        return new Promise(function (resolve, reject) {
            var fd = new FormData();
            fd.append('file', file);
            var xhr = new XMLHttpRequest();
            xhr.open('POST', cfg.uploadUrl);
            xhr.setRequestHeader('X-CSRFToken', csrf());
            xhr.upload.onprogress = function (e) {
                if (!e.lengthComputable) return;
                var pct = Math.round(e.loaded * 100 / e.total);
                $('chat-upload-bar').style.width = pct + '%';
                $('upload-progress-pct').textContent = pct + '%';
            };
            xhr.onload = function () {
                var data = {};
                try { data = JSON.parse(xhr.responseText); } catch (e) {}
                if (xhr.status >= 200 && xhr.status < 300 && data.ok) resolve(data);
                else reject(data.error || T.sendFail);
            };
            xhr.onerror = function () { reject(T.sendFail); };
            progress.style.display = 'flex';
            $('chat-upload-bar').style.width = '0%';
            xhr.send(fd);
        });
    }

    /* ══ Envoi ═══════════════════════════════════════════════════════════════ */
    var sending = false;
    function autoGrow() {
        input.style.height = 'auto';
        input.style.height = Math.min(input.scrollHeight, 120) + 'px';
    }
    function sendText() {
        var text = input.value.replace(/\s+$/, '');
        if (!text.trim()) return true;
        if (editing) {
            if (!wsSend({ command: 'edit', id: editing.id, message: text })) { toast(T.sendFail, 'warning'); return false; }
            cancelReply();
            return true;
        }
        if (!wsSend({ command: 'send', message: text, reply_to: replyTo })) { toast(T.sendFail, 'warning'); return false; }
        input.value = '';
        autoGrow();
        cancelReply();
        return true;
    }
    function send() {
        if (sending) return;
        if (pendingFile) {
            sending = true;
            var f = pendingFile;
            upload(f).then(function () { clearFile(); sendText(); })
                .catch(function (err) { toast(String(err), 'warning'); })
                .then(function () { sending = false; progress.style.display = 'none'; });
            return;
        }
        sendText();
        if (window.matchMedia('(hover: hover) and (pointer: fine)').matches) input.focus();
    }
    sendBtn.addEventListener('click', send);
    var touchKeyboard = !!(window.matchMedia && window.matchMedia('(pointer: coarse)').matches);
    if (!touchKeyboard) input.setAttribute('enterkeyhint', 'send');
    input.addEventListener('keydown', function (e) {
        // Ordinateur : Entrée envoie, Maj+Entrée va à la ligne. Téléphone : Entrée va à la ligne.
        if (e.key === 'Enter' && !e.shiftKey && !touchKeyboard && !e.isComposing) { e.preventDefault(); send(); }
    });
    input.addEventListener('input', function () { autoGrow(); if (input.value.trim()) announceTyping(); });

    /* ══ Clavier virtuel (mobile) : même mécanique que le chat à deux ═════════ */
    document.body.classList.add('chat-convo-open');
    (function () {
        var vv = window.visualViewport, root = document.documentElement;
        if (!vv) return;
        var full = vv.height, raf = 0;
        function apply() {
            raf = 0;
            if (window.innerWidth > 768) {
                root.style.removeProperty('--vvh'); root.style.removeProperty('--vv-top');
                document.body.classList.remove('vz-kb-open');
                return;
            }
            var h = vv.height;
            if (h > full) full = h;
            var kb = (full - h) > 120, was = document.body.classList.contains('vz-kb-open'), near = nearBottom();
            root.style.setProperty('--vvh', Math.round(h) + 'px');
            root.style.setProperty('--vv-top', Math.round(vv.offsetTop) + 'px');
            document.body.classList.toggle('vz-kb-open', kb);
            if (near || (kb && !was)) log.scrollTop = 0;
        }
        function schedule() { if (!raf) raf = requestAnimationFrame(apply); }
        vv.addEventListener('resize', schedule, { passive: true });
        vv.addEventListener('scroll', schedule, { passive: true });
        window.addEventListener('orientationchange', function () { full = 0; setTimeout(apply, 350); });
        input.addEventListener('focus', function () { setTimeout(apply, 60); setTimeout(apply, 350); });
        input.addEventListener('blur', function () { setTimeout(apply, 120); });
        apply();
    })();

    /* ══ Infos du groupe ═════════════════════════════════════════════════════ */
    var info = $('gc-info');
    function openInfo() { info.hidden = false; }
    function closeInfo() {
        info.hidden = true;
        if (membersStale && !Call.active && !input.value.trim()) location.reload();
    }
    $('gc-info-btn').addEventListener('click', openInfo);
    $('gc-info-open').addEventListener('click', openInfo);
    $('gc-info-close').addEventListener('click', closeInfo);
    info.addEventListener('click', function (e) { if (e.target === info) closeInfo(); });
    document.addEventListener('keydown', function (e) {
        if (e.key !== 'Escape') return;
        if (!lightbox.hidden) lightbox.hidden = true;
        else if (!info.hidden) closeInfo();
    });
    if (cfg.openInfo) {
        openInfo();
        try { history.replaceState(null, '', location.pathname); } catch (e) {}
    }

    /* ══ Appel vocal de groupe ═══════════════════════════════════════════════ */
    var Call = (function () {
        var overlay = $('gc-call'), grid = $('gc-call-grid'), audioBox = $('gc-call-audio');
        var banner = $('gc-call-banner'), bannerText = $('gc-call-banner-text'), mini = $('gc-call-mini');
        var statusEl = $('gc-call-status'), timeEl = $('gc-call-time'), miniTime = $('gc-call-mini-time');
        var micBtn = $('gc-call-mic'), callBtn = $('gc-call-btn');

        var api = { active: false };
        var joining = false;       // micro demandé, en attente de la réponse du serveur
        var stream = null, iceServers = null, muted = false;
        var peers = {};            // uid → { pc, audio, queue, tries }
        var people = {};           // uid → { user_id, username, image } (participants annoncés)
        var roster = [];           // dernière liste des participants reçue
        var startedAt = 0, clock = null, repairTimer = null, wakeLock = null;

        function send(to, data) { wsSend({ command: 'call_signal', to: to, data: data }); }

        function loadIce() {
            if (iceServers) return Promise.resolve(iceServers);
            return fetch(cfg.iceUrl, { credentials: 'same-origin' })
                .then(function (r) { return r.json(); })
                .then(function (d) { iceServers = d.iceServers || []; return iceServers; })
                .catch(function () {
                    iceServers = [{ urls: ['stun:stun.l.google.com:19302', 'stun:stun.cloudflare.com:3478'] }];
                    return iceServers;
                });
        }

        /* ── Vignettes ── */
        function tile(uid) { return grid.querySelector('.gc-tile[data-uid="' + uid + '"]'); }
        function ensureTile(p, self) {
            var t = tile(p.user_id);
            if (t) return t;
            t = el('div', 'gc-tile' + (self ? ' is-self is-on' : ''));
            t.setAttribute('data-uid', p.user_id);
            var img = el('img', 'gc-tile-img');
            img.alt = ''; img.src = p.image || cfg.defaultAvatar;
            img.onerror = function () { img.onerror = null; img.src = cfg.defaultAvatar; };
            var ring = el('div', 'gc-tile-ring'); ring.appendChild(img);
            var mic = icon('mic_off'); mic.classList.add('gc-tile-mic'); mic.setAttribute('title', T.callMuted);
            ring.appendChild(mic);
            t.appendChild(ring);
            t.appendChild(el('div', 'gc-tile-name', self ? T.you : (p.username || '')));
            t.appendChild(el('div', 'gc-tile-state', self ? '' : T.callConnecting));
            grid.appendChild(t);
            layout();
            return t;
        }
        function dropTile(uid) { var t = tile(uid); if (t) t.remove(); layout(); }
        function layout() { grid.setAttribute('data-count', grid.children.length); }
        function tileState(uid, state) {
            var t = tile(uid);
            if (!t) return;
            t.classList.toggle('is-on', state === 'on');
            t.classList.toggle('is-bad', state === 'bad');
            var s = t.querySelector('.gc-tile-state');
            if (s) s.textContent = state === 'on' ? '' : (state === 'bad' ? T.callBad : T.callConnecting);
        }

        function refreshStatus() {
            var n = Object.keys(peers).length;
            var on = Object.keys(peers).filter(function (k) {
                var s = peers[k].pc.connectionState || peers[k].pc.iceConnectionState;
                return s === 'connected' || s === 'completed';
            }).length;
            statusEl.textContent = n === 0 ? T.callWaiting : (on > 0 ? T.callConnected : T.callConnecting);
        }

        /* ── Connexions ── */
        function closePeer(uid) {
            var p = peers[uid];
            if (!p) return;
            delete peers[uid];
            try { p.pc.ontrack = p.pc.onicecandidate = p.pc.onconnectionstatechange = null; p.pc.close(); } catch (e) {}
            if (p.audio) { try { p.audio.srcObject = null; } catch (e) {} p.audio.remove(); }
        }

        function makePeer(uid, tries) {
            closePeer(uid);
            var pc = new RTCPeerConnection({ iceServers: iceServers || [] });
            var audio = el('audio');
            audio.autoplay = true; audio.setAttribute('playsinline', '');
            audioBox.appendChild(audio);
            var p = peers[uid] = { pc: pc, audio: audio, queue: [], tries: tries || 0 };
            stream.getTracks().forEach(function (tr) { pc.addTrack(tr, stream); });
            pc.onicecandidate = function (e) { if (e.candidate) send(uid, { type: 'candidate', candidate: e.candidate }); };
            pc.ontrack = function (e) {
                audio.srcObject = e.streams[0] || new MediaStream([e.track]);
                var pr = audio.play();
                if (pr && pr.catch) pr.catch(function () {});
            };
            pc.onconnectionstatechange = function () {
                if (peers[uid] !== p) return;
                var s = pc.connectionState;
                if (s === 'connected') { p.tries = 0; tileState(uid, 'on'); }
                else if (s === 'failed') { tileState(uid, 'bad'); retry(uid); }
                else if (s === 'disconnected') { tileState(uid, 'bad'); }
                else if (s === 'connecting' || s === 'new') { tileState(uid, 'wait'); }
                refreshStatus();
            };
            if (people[uid]) ensureTile(people[uid]);
            refreshStatus();
            return p;
        }

        function offer(uid, tries) {
            var p = makePeer(uid, tries);
            p.pc.createOffer({ offerToReceiveAudio: true })
                .then(function (o) { return p.pc.setLocalDescription(o); })
                .then(function () { if (peers[uid] === p) send(uid, { type: 'offer', sdp: p.pc.localDescription }); })
                .catch(function () {});
        }

        /* Connexion tombée : le plus petit identifiant la refait, l'autre le lui demande. */
        function retry(uid) {
            var p = peers[uid];
            var tries = p ? p.tries + 1 : 1;
            if (tries > 3 || !api.active) return;
            setTimeout(function () {
                if (!api.active || !people[uid]) return;
                if (ME < Number(uid)) offer(uid, tries);
                else { if (peers[uid]) peers[uid].tries = tries; send(uid, { type: 'retry' }); }
            }, 800 * tries);
        }

        function flush(p) {
            var q = p.queue; p.queue = [];
            q.forEach(function (c) { p.pc.addIceCandidate(c).catch(function () {}); });
        }

        api.onSignal = function (from, data) {
            if (!api.active || !stream || !data) return;
            var p;
            if (data.type === 'offer') {
                p = makePeer(from, peers[from] ? peers[from].tries : 0);
                p.pc.setRemoteDescription(data.sdp)
                    .then(function () { flush(p); return p.pc.createAnswer(); })
                    .then(function (a) { return p.pc.setLocalDescription(a); })
                    .then(function () { if (peers[from] === p) send(from, { type: 'answer', sdp: p.pc.localDescription }); })
                    .catch(function () {});
            } else if (data.type === 'answer') {
                p = peers[from];
                if (p && p.pc.signalingState === 'have-local-offer') {
                    p.pc.setRemoteDescription(data.sdp).then(function () { flush(p); }).catch(function () {});
                }
            } else if (data.type === 'candidate') {
                p = peers[from];
                if (!p || !data.candidate) return;
                if (p.pc.remoteDescription && p.pc.remoteDescription.type) p.pc.addIceCandidate(data.candidate).catch(function () {});
                else p.queue.push(data.candidate);
            } else if (data.type === 'retry') {
                offer(from, peers[from] ? peers[from].tries : 0);
            }
        };

        /* Deux personnes arrivées au même instant peuvent ne pas s'être vues : au bout de quelques
           secondes, le plus petit identifiant propose la connexion manquante. */
        function scheduleRepair() {
            clearTimeout(repairTimer);
            repairTimer = setTimeout(function () {
                if (!api.active || !stream) return;
                roster.forEach(function (p) {
                    if (p.user_id !== ME && !peers[p.user_id] && ME < p.user_id) offer(p.user_id, 0);
                });
            }, 4000);
        }

        /* ── État de l'appel du groupe (reçu par tous ceux qui ont la page ouverte) ── */
        api.onState = function (list) {
            roster = list;
            people = {};
            list.forEach(function (p) { people[p.user_id] = p; });
            var others = list.filter(function (p) { return p.user_id !== ME; });
            var inList = list.length !== others.length;
            banner.hidden = api.active || joining || list.length === 0;
            if (!banner.hidden) {
                bannerText.textContent = T.callOn + ' · ' + T.callCount.replace('{n}', list.length);
            }
            callBtn.classList.toggle('is-live', list.length > 0);
            if (!api.active) return;
            if (!inList && !joining) return;
            others.forEach(function (p) { ensureTile(p); });
            Array.prototype.slice.call(grid.children).forEach(function (t) {
                var uid = t.getAttribute('data-uid');
                if (String(uid) !== String(ME) && !people[uid]) { closePeer(uid); t.remove(); }
            });
            layout();
            refreshStatus();
            scheduleRepair();
        };

        api.onJoined = function (list) {
            joining = false;
            banner.hidden = true;
            list.forEach(function (p) { people[p.user_id] = p; ensureTile(p); offer(p.user_id, 0); });
            refreshStatus();
        };

        api.onLeft = function (uid) {
            if (!api.active) return;
            closePeer(uid);
            dropTile(uid);
            refreshStatus();
        };

        api.onMute = function (uid, isMuted) {
            var t = tile(uid);
            if (t) t.classList.toggle('is-muted', !!isMuted);
        };

        /* ── Entrer, sortir ── */
        function tick() {
            var s = Math.floor((Date.now() - startedAt) / 1000);
            var txt = pad(Math.floor(s / 60)) + ':' + pad(s % 60);
            timeEl.textContent = txt; miniTime.textContent = txt;
        }
        function show() { overlay.hidden = false; mini.hidden = true; }
        function minimize() { overlay.hidden = true; mini.hidden = !api.active; }

        api.start = function () {
            if (api.active) { show(); return; }
            if (joining) return;
            if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.RTCPeerConnection) {
                toast(T.callNoMic, 'warning'); return;
            }
            joining = true;
            Promise.all([
                navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }, video: false }),
                loadIce()
            ]).then(function (res) {
                stream = res[0];
                api.active = true;
                muted = false;
                micBtn.classList.remove('active'); micBtn.setAttribute('aria-pressed', 'false');
                micBtn.querySelector('.material-icons').textContent = 'mic';
                grid.innerHTML = '';
                ensureTile({ user_id: ME, username: cfg.username, image: cfg.userImage }, true);
                startedAt = Date.now(); tick();
                clock = setInterval(tick, 1000);
                statusEl.textContent = T.callConnecting;
                banner.hidden = true;
                show();
                if (navigator.wakeLock && navigator.wakeLock.request) {
                    navigator.wakeLock.request('screen').then(function (l) { wakeLock = l; }).catch(function () {});
                }
                if (!wsSend({ command: 'call_join' })) { /* (socket coupé : rejoin() le fera à la reconnexion) */ }
            }).catch(function () {
                joining = false;
                toast(T.callNoMic, 'warning');
                api.onState(roster);
            });
        };

        /* Reconnexion du socket pendant l'appel : le serveur nous a sortis, on rentre à nouveau. */
        api.rejoin = function () {
            Object.keys(peers).forEach(closePeer);
            Array.prototype.slice.call(grid.children).forEach(function (t) {
                if (!t.classList.contains('is-self')) t.remove();
            });
            layout();
            joining = true;
            wsSend({ command: 'call_join' });
        };

        api.end = function (silent) {
            if (!api.active && !joining) return;
            if (!silent) wsSend({ command: 'call_leave' });
            api.active = false; joining = false;
            clearInterval(clock); clearTimeout(repairTimer);
            Object.keys(peers).forEach(closePeer);
            if (stream) { stream.getTracks().forEach(function (t) { t.stop(); }); stream = null; }
            if (wakeLock) { try { wakeLock.release(); } catch (e) {} wakeLock = null; }
            grid.innerHTML = '';
            overlay.hidden = true; mini.hidden = true;
            // (l'état de l'appel arrive du serveur : le bandeau « Rejoindre » se remet tout seul)
            var rest = roster.filter(function (p) { return p.user_id !== ME; });
            api.onState(silent ? rest : rest);
            if (membersStale && !input.value.trim() && $('gc-info').hidden) location.reload();
        };

        micBtn.addEventListener('click', function () {
            if (!stream) return;
            muted = !muted;
            stream.getAudioTracks().forEach(function (t) { t.enabled = !muted; });
            micBtn.classList.toggle('active', muted);
            micBtn.setAttribute('aria-pressed', muted ? 'true' : 'false');
            micBtn.querySelector('.material-icons').textContent = muted ? 'mic_off' : 'mic';
            var t = tile(ME); if (t) t.classList.toggle('is-muted', muted);
            wsSend({ command: 'call_mute', muted: muted });
        });
        $('gc-call-hangup').addEventListener('click', function () { api.end(false); });
        $('gc-call-min').addEventListener('click', minimize);
        mini.addEventListener('click', show);
        callBtn.addEventListener('click', api.start);
        $('gc-call-join').addEventListener('click', api.start);
        window.addEventListener('pagehide', function () { if (api.active) wsSend({ command: 'call_leave' }); });

        return api;
    })();

    /* ══ Démarrage ═══════════════════════════════════════════════════════════ */
    loadPage(true);
    connect();
    if (cfg.autoCall) {
        try { history.replaceState(null, '', location.pathname); } catch (e) {}
        // (le micro demande un geste sur certains navigateurs : le bandeau « Rejoindre » reste
        //  visible si la demande automatique est refusée)
        setTimeout(function () { Call.start(); }, 600);
    }
})();
