"""Conversations de groupe : pages et actions (HTTP). Le temps réel est dans group_consumer.py."""
import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Max
from django.http import FileResponse, Http404, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from account.models import Account
from chat import group_service as service
from chat.group_models import (GroupChat, GroupChatMember, GroupChatMessage, MAX_MEMBERS, NAME_MAX,
                               mark_group_read)

PAGE = 30
MAX_FILE = 25 * 1024 * 1024
_IMAGE_EXT = {'.jpg', '.jpeg', '.png', '.gif', '.webp'}


def _membership_or_404(request, group_id):
    m = (GroupChatMember.objects.select_related('group')
         .filter(group_id=group_id, user=request.user).first())
    if m is None:
        raise Http404()
    return m


def _clean_name(raw):
    return ' '.join((raw or '').split())[:NAME_MAX]


def _valid_image(f):
    if not f:
        return None
    ext = os.path.splitext(f.name)[1].lower()
    if ext not in _IMAGE_EXT or not (f.content_type or '').startswith('image/') or f.size > 8 * 1024 * 1024:
        return False
    return f


def group_rows(user):
    """Les conversations de groupe de `user` pour la liste « Messages » (voir chat.views)."""
    memberships = list(GroupChatMember.objects.filter(user=user).select_related('group')
                       .annotate(last_ts=Max('group__messages__timestamp')))
    if not memberships:
        return []
    last = {}
    ids = [m.group_id for m in memberships]
    # (dernier message « parlant » de chaque groupe : les lignes d'information n'ont pas d'aperçu)
    for msg in (GroupChatMessage.objects.filter(group_id__in=ids, kind=GroupChatMessage.TEXT)
                .select_related('user').order_by('group_id', '-timestamp', '-pk')):
        last.setdefault(msg.group_id, msg)
    rows = []
    for m in memberships:
        msg = last.get(m.group_id)
        preview = ''
        if msg is not None:
            who = _('Vous') if msg.user_id == user.pk else (msg.user.username if msg.user else '')
            preview = f'{who} : {msg.preview}' if who else msg.preview
        rows.append({'group': m.group, 'message': preview, 'unread': m.unread,
                     '_ts': m.last_ts or m.group.created_at})
    return rows


@login_required(login_url='login')
def group_new(request):
    friends = service.friends_of(request.user)
    if request.method == 'POST':
        name = _clean_name(request.POST.get('name'))
        ids = {int(x) for x in request.POST.getlist('members') if x.isdigit()}
        chosen = [f for f in friends if f.pk in ids]
        image = _valid_image(request.FILES.get('image'))
        error = None
        if not name:
            error = _('Donnez un nom au groupe.')
        elif not chosen:
            error = _('Choisissez au moins une personne.')
        elif len(chosen) > MAX_MEMBERS - 1:
            error = _('Un groupe compte au plus %(n)s personnes, vous compris.') % {'n': MAX_MEMBERS}
        elif image is False:
            error = _('Photo refusée : une image JPG, PNG, GIF ou WebP de 8 Mo au plus.')
        if error is None:
            group = service.create_group(request.user, name, chosen, image)
            service.refresh_badges([])
            return redirect(group.get_absolute_url())
        messages.error(request, error)
    return render(request, 'chat/group_new.html', {
        'friends': friends, 'max_members': MAX_MEMBERS, 'max_others': MAX_MEMBERS - 1,
        'name_max': NAME_MAX, 'posted_name': request.POST.get('name', ''),
        'posted_members': {int(x) for x in request.POST.getlist('members') if x.isdigit()},
    })


@login_required(login_url='login')
def group_room(request, group_id):
    me = _membership_or_404(request, group_id)
    group = me.group
    if mark_group_read(group, request.user):
        service.refresh_badges([request.user.pk])
    members = list(group.memberships.select_related('user').order_by('-is_admin', 'user__username'))
    member_ids = {m.user_id for m in members}
    from chat.views import conversation_rows
    return render(request, 'chat/group_room.html', {
        'group': group, 'me': me, 'members': members,
        'can_add': len(members) < MAX_MEMBERS, 'places': MAX_MEMBERS - len(members),
        'addable': [f for f in service.friends_of(request.user) if f.pk not in member_ids],
        'max_members': MAX_MEMBERS, 'name_max': NAME_MAX,
        'conversations': conversation_rows(request.user),
        'auto_call': request.GET.get('appel') == '1',
    })


@login_required(login_url='login')
def group_messages(request, group_id):
    """Une page de l'historique, du plus récent au plus ancien (`before` : identifiant du plus
    ancien message déjà affiché)."""
    me = _membership_or_404(request, group_id)
    qs = (GroupChatMessage.objects.filter(group_id=me.group_id)
          .select_related('user', 'reply_to', 'reply_to__user').order_by('-pk'))
    before = request.GET.get('before', '')
    if before.isdigit():
        qs = qs.filter(pk__lt=int(before))
    page = list(qs[:PAGE + 1])
    return JsonResponse({'messages': [m.as_dict() for m in page[:PAGE]], 'more': len(page) > PAGE})


@login_required(login_url='login')
@require_POST
def group_upload(request, group_id):
    from chat.views import _AUDIO_TYPES, _BLOCKED_EXTENSIONS, _IMAGE_TYPES, _VIDEO_TYPES
    me = _membership_or_404(request, group_id)
    f = request.FILES.get('file')
    if not f:
        return JsonResponse({'error': _('Aucun fichier reçu.')}, status=400)
    mime = (f.content_type or '').split(';')[0].strip().lower()
    ext = os.path.splitext(f.name)[1].lower()
    if ext in _BLOCKED_EXTENSIONS or mime in ('text/html', 'image/svg+xml', 'application/xhtml+xml'):
        return JsonResponse({'error': _('Type de fichier non autorisé.')}, status=400)
    if f.size > MAX_FILE:
        return JsonResponse({'error': _('Fichier trop volumineux (max 25 Mo).')}, status=400)
    if mime in _IMAGE_TYPES:
        file_type = 'image'
    elif mime in _VIDEO_TYPES:
        file_type = 'video'
    elif mime in _AUDIO_TYPES or mime.startswith('audio/'):
        file_type = 'voice'
    else:
        file_type = 'document'
    msg = GroupChatMessage.objects.create(
        group=me.group, user=request.user, file=f, file_type=file_type,
        file_name=os.path.basename(f.name)[:200])
    service.announce(me.group, msg)
    return JsonResponse({'ok': True, 'id': msg.pk})


@login_required(login_url='login')
def group_file(request, msg_id):
    """Un fichier d'une conversation de groupe : seulement pour ses membres."""
    from ZOOT.storage import is_private_storage
    msg = GroupChatMessage.objects.filter(pk=msg_id).first()
    if (not msg or not msg.file
            or not GroupChatMember.objects.filter(group_id=msg.group_id, user=request.user).exists()):
        raise Http404()
    storage = msg.file.storage
    from chat.views import _on_disk
    if is_private_storage(storage) or not _on_disk(storage):
        response = HttpResponseRedirect(storage.url(msg.file.name))
    else:
        try:
            handle = msg.file.open('rb')
        except (FileNotFoundError, OSError):
            raise Http404()
        inline = msg.file_type in ('image', 'video', 'voice')
        response = FileResponse(handle, as_attachment=not inline,
                                filename=msg.file_name or os.path.basename(msg.file.name))
        response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'private, no-store'
    response['Referrer-Policy'] = 'no-referrer'
    return response


# ── Réglages du groupe ────────────────────────────────────────────────────────
def _back(group):
    return redirect(group.get_absolute_url() + '?infos=1')


@login_required(login_url='login')
@require_POST
def group_update(request, group_id):
    me = _membership_or_404(request, group_id)
    group = me.group
    if not me.is_admin:
        messages.error(request, _('Seuls les administrateurs du groupe peuvent le modifier.'))
        return _back(group)
    name = _clean_name(request.POST.get('name'))
    image = _valid_image(request.FILES.get('image'))
    if image is False:
        messages.error(request, _('Photo refusée : une image JPG, PNG, GIF ou WebP de 8 Mo au plus.'))
        return _back(group)
    fields = []
    renamed = bool(name) and name != group.name
    if renamed:
        group.name = name
        fields.append('name')
    if image:
        group.image = image
        fields.append('image')
    if fields:
        group.save(update_fields=fields)
        if renamed:
            service.system(group, 'renamed', request.user, extra=name)
        service.members_changed(group)
    return _back(group)


@login_required(login_url='login')
@require_POST
def group_add_members(request, group_id):
    me = _membership_or_404(request, group_id)
    group = me.group
    ids = {int(x) for x in request.POST.getlist('members') if x.isdigit()}
    already = set(group.member_ids())
    chosen = [f for f in service.friends_of(request.user) if f.pk in ids and f.pk not in already]
    room = MAX_MEMBERS - len(already)
    if len(chosen) > room:
        messages.error(request, _('Un groupe compte au plus %(n)s personnes, vous compris.') % {'n': MAX_MEMBERS})
        return _back(group)
    for friend in chosen:
        GroupChatMember.objects.get_or_create(group=group, user=friend)
        service.system(group, 'added', request.user, friend)
    if chosen:
        service.members_changed(group)
    return _back(group)


@login_required(login_url='login')
@require_POST
def group_remove_member(request, group_id, user_id):
    me = _membership_or_404(request, group_id)
    group = me.group
    target = get_object_or_404(GroupChatMember.objects.select_related('user'), group=group, user_id=user_id)
    if not me.is_admin or target.user_id == request.user.pk:
        messages.error(request, _('Seuls les administrateurs du groupe peuvent retirer quelqu\'un.'))
        return _back(group)
    service.system(group, 'removed', request.user, target.user)
    service.remove_member(group, target.user)
    service.broadcast(group, {'event': 'removed', 'user_id': target.user_id})
    service.refresh_badges([target.user_id])
    service.members_changed(group)
    return _back(group)


@login_required(login_url='login')
@require_POST
def group_toggle_admin(request, group_id, user_id):
    me = _membership_or_404(request, group_id)
    group = me.group
    target = get_object_or_404(GroupChatMember, group=group, user_id=user_id)
    if not me.is_admin or target.user_id == request.user.pk:
        messages.error(request, _('Seuls les administrateurs du groupe peuvent le modifier.'))
        return _back(group)
    target.is_admin = not target.is_admin
    target.save(update_fields=['is_admin'])
    service.members_changed(group)
    return _back(group)


@login_required(login_url='login')
@require_POST
def group_leave(request, group_id):
    me = _membership_or_404(request, group_id)
    group = me.group
    service.system(group, 'left', request.user)
    alive = service.remove_member(group, request.user)
    if alive:
        service.broadcast(group, {'event': 'removed', 'user_id': request.user.pk})
        service.members_changed(group)
    return redirect('chat:private-chat-room')
