from django.db.models import Q, Max
from django.shortcuts import render, redirect
from django.urls import reverse
from urllib.parse import urlencode
from django.http import FileResponse, Http404, HttpResponse, HttpResponseRedirect, JsonResponse
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import csrf_exempt
from django.utils import timezone
from itertools import chain

import json
import os
import datetime

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

from account.models import Account
from chat.models import PrivateChatRoom, RoomChatMessage, UnreadChatRoomMessages
from chat.utils import find_or_create_private_chat
from chat.constants import MSG_TYPE_CALL_REJECT, MSG_TYPE_UNREAD_NOTIF

import logging
logger = logging.getLogger(__name__)

DEBUG = False

# ── MIME → file_type mapping ──────────────────────────────────────────────────
_IMAGE_TYPES = {'image/jpeg', 'image/jpg', 'image/png', 'image/gif',
                'image/webp', 'image/bmp', 'image/tiff', 'image/heic', 'image/heif'}
_VIDEO_TYPES = {'video/mp4', 'video/webm', 'video/ogg', 'video/quicktime',
                'video/x-msvideo', 'video/x-matroska'}
_AUDIO_TYPES = {'audio/webm', 'audio/ogg', 'audio/mp4', 'audio/mpeg',
                'audio/wav', 'audio/aac', 'audio/x-m4a', 'audio/3gpp',
                'audio/3gpp2', 'audio/amr'}

def _list_preview(msg):
	"""L'aperçu d'une conversation dans la liste : le dernier message, ou « Message supprimé »
	(dans la langue de la personne) si son auteur l'a supprimé."""
	if msg is None:
		return ''
	if msg.deleted_at:
		from django.utils.translation import gettext
		return gettext(msg.preview)
	return (msg.preview or '')[:30]


def _list_time(ts):
	"""L'heure affichée à droite d'une conversation : l'heure si c'est aujourd'hui,
	le jour de la semaine cette semaine, sinon la date courte."""
	if not ts:
		return ''
	from django.utils import timezone
	from django.utils.formats import date_format
	local, now = timezone.localtime(ts), timezone.localtime()
	days = (now.date() - local.date()).days
	if days <= 0:
		return local.strftime('%H:%M')
	if days < 7:
		return date_format(local, 'D')
	return local.strftime('%d/%m/%y') if local.year != now.year else local.strftime('%d/%m')

def _private_rows(user):
	"""Les conversations à deux de `user` pour la liste « Messages » (non triées)."""
	# 1. Toutes les conversations de l'utilisateur, avec les deux participants
	#    (select_related évite une requête par conversation pour l'avatar/nom)
	rooms = list(
		PrivateChatRoom.objects
		.filter(Q(user1=user) | Q(user2=user), is_active=True)
		.select_related('user1', 'user2')
		.annotate(last_ts=Max('roomchatmessage__timestamp'))
	)

	"""
	m_and_f:
		[{"message": "hey", "friend": "Mitch"}, {"message": "You there?", "friend": "Blake"},]
	Where message = The most recent message
	"""
	# 2. Dernier message de chaque conversation et compteurs de non-lus :
	#    deux requêtes en tout, quel que soit le nombre de conversations
	#    (auparavant ~3 requêtes par conversation).
	last_msgs = {}
	with_msgs = [r for r in rooms if r.last_ts is not None]
	if with_msgs:
		pairs = Q()
		for r in with_msgs:
			pairs |= Q(room_id=r.pk, timestamp=r.last_ts)
		for m in RoomChatMessage.objects.filter(pairs).order_by('-id'):
			last_msgs.setdefault(m.room_id, m)
	unread_by_room = dict(
		UnreadChatRoomMessages.objects.filter(user=user, room__in=rooms).values_list('room_id', 'count')
	)

	m_and_f_raw = []
	for room in rooms:
		friend = room.user2 if room.user1_id == user.id else room.user1
		last_msg_obj = last_msgs.get(room.pk)
		m_and_f_raw.append({
			'message': _list_preview(last_msg_obj),
			'friend':  friend,
			'unread':  unread_by_room.get(room.pk, 0),
			# Rooms sans message → en dernier, mais type cohérent (datetime) pour le tri
			'_ts':     room.last_ts or datetime.datetime.min.replace(tzinfo=datetime.timezone.utc),
			'time':    _list_time(room.last_ts),
			'room_id': room.pk,
		})

	return m_and_f_raw


def conversation_rows(user):
	"""Toutes les conversations de `user` (à deux et de groupe), la plus récente d'abord, sous une
	forme commune pour la liste de la page d'un groupe : des liens."""
	from chat.group_views import group_rows
	rows = []
	for r in _private_rows(user):
		friend = r['friend']
		try:
			image = friend.profile_image.url if friend.profile_image else ''
		except ValueError:
			image = ''
		rows.append({'url': reverse('chat:private-chat-room') + f"?room_id={r['room_id']}", 'name': friend.username,
		             'image': image, 'message': r['message'], 'unread': r['unread'], '_ts': r['_ts'],
		             'time': r['time'], 'group_id': None})
	for g in group_rows(user):
		rows.append({'url': g['group'].get_absolute_url(), 'name': g['group'].name, 'image': g['group'].image_url,
		             'message': g['message'], 'unread': g['unread'], '_ts': g['_ts'],
		             'time': _list_time(g['_ts']), 'group_id': g['group'].pk})
	rows.sort(key=lambda x: x['_ts'], reverse=True)
	return rows




def private_chat_room_view(request, *args, **kwargs):
	user = request.user

	# Redirect them if not authenticated
	if not user.is_authenticated:
		next_url = request.get_full_path()
		return redirect(f"/login/?next={next_url}")

	room_id    = request.GET.get("room_id")
	user_id    = request.GET.get("user_id")     # ouvrir directement avec cet utilisateur
	annonce_pk = request.GET.get("annonce")     # référence annonce bazar (optionnel)

	context = {}

	if room_id:
		try:
			# Seuls les deux participants peuvent ouvrir la conversation.
			room = PrivateChatRoom.objects.get(Q(user1=user) | Q(user2=user), pk=room_id)
			context["room"] = room
		except (PrivateChatRoom.DoesNotExist, ValueError):
			pass
	elif user_id:
		# Ouvrir (ou créer) la conversation avec l'utilisateur demandé
		try:
			other_user = Account.objects.get(pk=user_id)
			from account.models import UserBlock
			# (compte « Pola seulement » : pas de nouvelle conversation sans son numéro ;
			#  personne bloquée ou qui a bloqué : pas de conversation non plus)
			if other_user != user and other_user.visible_to(user) \
					and not UserBlock.is_blocked_between(user, other_user):
				room = find_or_create_private_chat(user, other_user)
				context["room"] = room
		except (Account.DoesNotExist, ValueError):
			pass

	# La conversation ouverte est lue : sidebar, cloche et badge repartent de zéro
	# dès le rendu, sans dépendre du WebSocket.
	if context.get("room") is not None:
		from chat.models import reset_unread
		try:
			reset_unread(context["room"], user)
		except Exception:
			pass

	# Passer la référence annonce au template (pour pré-remplir le message)
	if annonce_pk:
		try:
			from bazar.models import Annonce
			annonce = Annonce.objects.select_related('seller').prefetch_related('images').get(pk=annonce_pk)
			context["bazar_annonce"] = annonce
		except Exception:
			pass

	# Pré-remplissage depuis une réponse de story
	story_reply_msg = request.GET.get('story_reply', '').strip()[:500]
	if story_reply_msg:
		context['story_reply_msg'] = story_reply_msg

	m_and_f_raw = _private_rows(user)
	# Conversations de groupe : dans la même liste, classées avec les autres par date
	from chat.group_views import group_rows
	for g in group_rows(user):
		m_and_f_raw.append({'group': g['group'], 'message': g['message'], 'unread': g['unread'],
		                    '_ts': g['_ts'], 'time': _list_time(g['_ts'])})

	# Tri : conversation la plus récente en premier
	m_and_f_raw.sort(key=lambda x: x['_ts'], reverse=True)
	# Bouton « Messages » de l'en-tête (?direct=1) : une seule conversation non lue → on l'ouvre
	# tout de suite, sans passer par la liste. Sinon la liste, les non lues bien visibles.
	if request.GET.get('direct') and not room_id and not user_id:
		waiting = [r for r in m_and_f_raw if r.get('unread')]
		if len(waiting) == 1:
			only = waiting[0]
			if only.get('group') is not None:
				return redirect('chat:group-room', group_id=only['group'].pk)
			if only.get('room_id'):
				return redirect(f"{reverse('chat:private-chat-room')}?room_id={only['room_id']}")
	# La conversation ouverte n'a pas encore de message (elle n'est donc pas « active ») : on la
	# montre quand même en tête de liste, sinon on écrit à quelqu'un qui n'apparaît nulle part.
	opened = context.get("room")
	if opened is not None and all(r.get('room_id') != opened.pk for r in m_and_f_raw):
		m_and_f_raw.insert(0, {
			'message': '', 'unread': 0, '_ts': None, 'time': '',
			'friend': opened.user2 if opened.user1_id == user.id else opened.user1,
		})
	context['m_and_f'] = m_and_f_raw
	context['first_friend_id'] = next((r['friend'].id for r in m_and_f_raw if r.get('friend')), None)

	context['debug'] = DEBUG
	context['debug_mode'] = settings.DEBUG
	return render(request, "chat/room.html", context)



_BLOCKED_EXTENSIONS = {
    '.html', '.htm', '.xhtml', '.svg', '.js', '.mjs', '.exe', '.msi', '.bat',
    '.cmd', '.com', '.scr', '.ps1', '.sh', '.jar', '.apk', '.php', '.py',
}


# ── Fichier du chat privé ─────────────────────────────────────────────────────
def _on_disk(storage):
    """Vrai si ce stockage est le disque du serveur (développement)."""
    from django.core.files.storage import FileSystemStorage
    return isinstance(storage, FileSystemStorage)


@login_required(login_url="login")
def chat_file(request, msg_id):
    """Donne un fichier du chat privé, seulement à l'une des deux personnes de la conversation.

    Avant, les messages portaient l'adresse publique du fichier sur R2 : n'importe qui ayant le
    lien pouvait l'ouvrir, sans compte, pour toujours. Maintenant le lien passe par ici :
    - en production (seau privé) : redirection vers un lien signé, valable 5 minutes ;
    - en développement (disque) : le fichier est envoyé directement.
    Un fichier envoyé avant ce changement (encore dans le seau public) reste donné par son
    ancienne adresse tant qu'il n'a pas été déplacé (commande chat_fichiers_prives).
    """
    from ZOOT.storage import is_private_storage
    msg = RoomChatMessage.objects.select_related('room').filter(pk=msg_id).first()
    # (même réponse si le message n'existe pas ou n'est pas à vous : rien à deviner)
    if not msg or not msg.file or request.user.pk not in (msg.room.user1_id, msg.room.user2_id):
        raise Http404()
    storage = msg.file.storage
    if msg.encrypted:
        # Fichier chiffré : le navigateur le télécharge lui-même pour le déchiffrer. On le donne
        # d'ici (même domaine) plutôt que par un lien R2 : sinon il faudrait ouvrir R2 aux
        # demandes d'un autre domaine (CORS). Ce n'est que du charabia, 25 Mo au plus.
        try:
            handle = msg.file.open('rb')
        except (FileNotFoundError, OSError):
            raise Http404()
        response = FileResponse(handle, as_attachment=True, filename='chiffre.bin',
                                content_type='application/octet-stream')
        response['X-Content-Type-Options'] = 'nosniff'
    elif is_private_storage(storage):
        if not storage.exists(msg.file.name):
            # Ancien fichier, pas encore déplacé dans le seau privé : on le cherche là où il était.
            from django.core.files.storage import default_storage
            if not default_storage.exists(msg.file.name):
                raise Http404()
            response = HttpResponseRedirect(default_storage.url(msg.file.name))
        else:
            response = HttpResponseRedirect(storage.url(msg.file.name))
    elif not _on_disk(storage):
        # Seau privé pas encore réglé (R2_PRIVATE_BUCKET_NAME) : le fichier est dans le seau public,
        # on y renvoie comme avant. (Le faire passer par le serveur chargerait daphne, et sans
        # « Range » les vidéos ne se liraient plus sur iPhone.)
        response = HttpResponseRedirect(storage.url(msg.file.name))
    else:
        try:
            handle = msg.file.open('rb')
        except (FileNotFoundError, OSError):
            raise Http404()
        # (un fichier chiffré n'est que du charabia : toujours en téléchargement brut)
        inline = msg.file_type in ('image', 'video', 'voice') and not msg.encrypted
        response = FileResponse(handle, as_attachment=not inline, filename=os.path.basename(msg.file.name))
        response['X-Content-Type-Options'] = 'nosniff'
    # (ni le navigateur ni un proxy ne doivent garder ce fichier ou ce lien)
    response['Cache-Control'] = 'private, no-store'
    response['Referrer-Policy'] = 'no-referrer'
    return response


# ── File upload endpoint ──────────────────────────────────────────────────────
@login_required(login_url="login")
@require_POST
def upload_chat_file(request):
    """
    Upload a file for the chat.
    Saves the file to RoomChatMessage and returns its URL + metadata.
    The client then broadcasts it through the WebSocket (send_file command).
    """
    room_id = request.POST.get('room_id')
    f = request.FILES.get('file')
    # Conversation secrète : le navigateur envoie le fichier DÉJÀ chiffré (« chiffre.bin »), et dans
    # `content` le message chiffré qui porte son vrai nom, son type et sa clé.
    encrypted = request.POST.get('encrypted') == '1'

    if not f:
        return JsonResponse({'error': 'Aucun fichier reçu.'}, status=400)
    if not room_id:
        return JsonResponse({'error': 'room_id manquant.'}, status=400)

    # Permission check
    try:
        room = PrivateChatRoom.objects.get(pk=room_id)
    except (PrivateChatRoom.DoesNotExist, ValueError):
        return JsonResponse({'error': 'Salon introuvable.'}, status=404)

    if request.user != room.user1 and request.user != room.user2:
        return JsonResponse({'error': 'Non autorisé.'}, status=403)
    from account.models import UserBlock
    if UserBlock.is_blocked_between(room.user1, room.user2):
        return JsonResponse({'error': "Cette conversation n'est pas disponible."}, status=403)

    if room.encrypted != encrypted:
        return JsonResponse({'error': ('Conversation secrète : ce fichier n\'était pas chiffré, il n\'est pas parti.'
                                       if room.encrypted else 'Fichier chiffré refusé ici.')}, status=400)
    if encrypted:
        from chat.e2ee_check import is_ciphertext
        content = request.POST.get('content', '')
        if not is_ciphertext(content):
            return JsonResponse({'error': 'Message chiffré invalide.'}, status=400)
        if f.size > 25 * 1024 * 1024 + 64:
            return JsonResponse({'error': 'Fichier trop volumineux (max 25 Mo).'}, status=400)
        declared = request.POST.get('file_type', '')
        f.name = 'chiffre.bin'          # (le serveur ne connaît ni le nom ni le contenu)
        msg = RoomChatMessage.objects.create(
            user=request.user, room=room, content=content, encrypted=True, file=f,
            file_type=declared if declared in ('image', 'video', 'voice', 'document') else 'document',
        )
        return _broadcast_file(request, room, msg, '')

    # Determine file category
    mime = (f.content_type or '').split(';')[0].strip().lower()
    if mime in _IMAGE_TYPES:
        file_type = 'image'
    elif mime in _VIDEO_TYPES:
        file_type = 'video'
    elif mime in _AUDIO_TYPES or mime.startswith('audio/'):
        file_type = 'voice'
    else:
        file_type = 'document'

    # Refuser les fichiers exécutables ou interprétés par le navigateur
    # (une page .html/.svg servie depuis le stockage pourrait exécuter du script).
    ext = os.path.splitext(f.name)[1].lower()
    if ext in _BLOCKED_EXTENSIONS or mime in ('text/html', 'image/svg+xml', 'application/xhtml+xml'):
        return JsonResponse({'error': 'Type de fichier non autorisé.'}, status=400)

    # Enforce 25 MB max
    MAX_SIZE = 25 * 1024 * 1024
    if f.size > MAX_SIZE:
        return JsonResponse({'error': 'Fichier trop volumineux (max 25 Mo).'}, status=400)

    msg = RoomChatMessage.objects.create(
        user=request.user,
        room=room,
        content='',
        file=f,
        file_type=file_type,
    )
    return _broadcast_file(request, room, msg, os.path.basename(f.name))


def _broadcast_file(request, room, msg, file_name):
    """Annonce un fichier du chat aux deux personnes (et le compte comme non lu)."""
    from chat.constants import SECRET_FILE_PREVIEW, file_preview
    from chat.e2ee_check import ms
    file_type = msg.file_type
    file_url  = msg.file_link        # (jamais l'adresse directe du stockage : voir chat_file)

    # ── Broadcast immédiat via channel layer ──────────────────────────────────
    # Évite le 2ème aller-retour client → WS consumer : le destinataire voit
    # le message dès que l'upload est terminé côté serveur, sans délai WS.
    broadcast_done = False
    try:
        channel_layer = get_channel_layer()
        preview = SECRET_FILE_PREVIEW if msg.encrypted else file_preview(file_type, file_name)

        # Incrémenter non-lus pour l'autre utilisateur s'il n'est pas dans la room
        other = room.user2 if request.user == room.user1 else room.user1
        connected_ids = set(room.connected_users.values_list('id', flat=True))
        unread_count = None
        if other.id not in connected_ids:
            unread_obj, _ = UnreadChatRoomMessages.objects.get_or_create(
                room=room, user=other
            )
            unread_obj.count += 1
            unread_obj.most_recent_message = preview
            unread_obj.save(update_fields=['count', 'most_recent_message'])
            unread_count = unread_obj.count

        # Broadcast du fichier à tous les membres de la room
        async_to_sync(channel_layer.group_send)(
            room.group_name,
            {
                "type":          "chat.file",
                "profile_image": request.user.profile_image.url,
                "username":      request.user.username,
                "user_id":       request.user.id,
                "msg_id":        msg.id,
                "file_url":      file_url,
                "file_name":     file_name,
                "file_type":     file_type,
                "encrypted":     msg.encrypted,
                "content":       msg.content if msg.encrypted else '',
                "ts":            ms(msg.timestamp),
            }
        )

        # Notifier le badge non-lu si l'autre user n'est pas connecté
        if unread_count is not None:
            async_to_sync(channel_layer.group_send)(
                f"user_{other.id}",
                {
                    "type":         "chat.unread_notif",
                    "msg_type":     MSG_TYPE_UNREAD_NOTIF,
                    "from_user_id": request.user.id,
                    "count":        unread_count,
                    "from_username": request.user.username,
                    "from_image":    request.user.profile_image.url if request.user.profile_image else "",
                    "preview":       preview[:60],
                }
            )

        broadcast_done = True
    except Exception:
        # Fallback : le client enverra la commande WS manuellement
        logger.exception('upload_chat_file : diffusion')

    return JsonResponse({
        'ok':        True,
        'file_url':  file_url,
        'file_name': file_name,
        'file_type': file_type,
        'msg_id':    msg.id,
        'broadcast': broadcast_done,  # True = client n'a PAS besoin d'envoyer via WS
    })


def post_text(user, room, text):
    """Écrit un message texte (en clair) de `user` dans `room` et l'annonce aux deux
    personnes : bulle en direct si la conversation est ouverte, compteur de non-lus sinon."""
    from chat.e2ee_check import ms
    other = room.user2 if room.user1_id == user.id else room.user1
    msg = RoomChatMessage.objects.create(user=user, room=room, content=text)
    if not room.is_active:
        room.is_active = True
        room.save(update_fields=['is_active'])
    try:
        layer = get_channel_layer()
        image = user.profile_image.url if user.profile_image else ""
        if not room.connected_users.filter(pk=other.pk).exists():
            unread, _ = UnreadChatRoomMessages.objects.get_or_create(room=room, user=other)
            unread.count += 1
            unread.most_recent_message = text[:500]
            unread.save(update_fields=['count', 'most_recent_message'])
            async_to_sync(layer.group_send)(f"user_{other.id}", {
                "type": "chat.unread_notif", "msg_type": MSG_TYPE_UNREAD_NOTIF,
                "from_user_id": user.id, "count": unread.count, "from_username": user.username,
                "from_image": image, "preview": text[:60],
            })
        async_to_sync(layer.group_send)(room.group_name, {
            "type": "chat.message", "profile_image": image,
            "username": user.username, "user_id": user.id,
            "message": text, "msg_id": msg.id, "encrypted": False, "ts": ms(msg.timestamp),
        })
    except Exception:
        logger.exception('post_text : diffusion')
    return msg


# ── Transférer un message vers une autre conversation ───────────────────────
@login_required(login_url="login")
@require_POST
def forward_message(request):
    """POST /chat/forward/  (msg_id, to = identifiant de la personne)
    Recopie un message (texte et/ou fichier) dans la conversation avec `to`.
    Les messages chiffrés et les conversations secrètes sont refusés : le serveur
    ne sait ni les lire ni y écrire."""
    import os
    from django.core.files.base import ContentFile
    from account.models import UserBlock
    from chat.e2ee_check import ms
    user = request.user
    try:
        msg_id = int(request.POST.get('msg_id', 0))
        to_id  = int(request.POST.get('to', 0))
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Invalid params'}, status=400)

    src = (RoomChatMessage.objects
           .filter(Q(room__user1=user) | Q(room__user2=user), pk=msg_id, deleted_at__isnull=True)
           .first())
    if src is None:
        return JsonResponse({'ok': False, 'error': 'Message not found'}, status=404)
    if src.encrypted:
        return JsonResponse({'ok': False, 'code': 'SECRET'}, status=409)

    try:
        other = Account.objects.get(pk=to_id)
    except Account.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'User not found'}, status=404)
    if other == user or not other.visible_to(user) or UserBlock.is_blocked_between(user, other):
        return JsonResponse({'ok': False, 'error': 'User not found'}, status=404)

    room = find_or_create_private_chat(user, other)
    if room.encrypted:
        return JsonResponse({'ok': False, 'code': 'SECRET_ROOM'}, status=409)
    if not room.is_active:
        room.is_active = True
        room.save(update_fields=['is_active'])

    if src.file:
        file_name = os.path.basename(src.file.name)
        try:
            with src.file.open('rb') as fh:
                data = fh.read()
        except Exception:
            logger.exception('forward_message : lecture du fichier')
            return JsonResponse({'ok': False, 'error': 'File unavailable'}, status=410)
        msg = RoomChatMessage(user=user, room=room, content=src.content, file_type=src.file_type)
        msg.file.save(file_name, ContentFile(data), save=True)
        resp = _broadcast_file(request, room, msg, file_name)
        return JsonResponse({'ok': True, 'chatroom_id': room.id, 'msg_id': msg.id}) if resp.status_code == 200 else resp

    msg = post_text(user, room, src.content)
    return JsonResponse({'ok': True, 'chatroom_id': room.id, 'msg_id': msg.id})


# ── Conversation secrète : activer / couper ─────────────────────────────────
@login_required(login_url="login")
@require_POST
def set_secret(request):
    """POST room_id, on=1|0 : l'une des deux personnes active ou coupe la conversation secrète.
    Les deux voient aussitôt le changement (et qui l'a fait)."""
    try:
        room = PrivateChatRoom.objects.filter(pk=request.POST.get('room_id') or 0).first()
    except ValueError:
        room = None
    if room is None or request.user.pk not in (room.user1_id, room.user2_id):
        return JsonResponse({'error': 'Salon introuvable.'}, status=404)
    room.encrypted = request.POST.get('on') == '1'
    # (gardé : l'autre personne verra qui a changé le réglage, même si elle n'était pas là)
    room.secret_changed_by, room.secret_changed_at = request.user, timezone.now()
    room.save(update_fields=['encrypted', 'secret_changed_by', 'secret_changed_at'])
    try:
        async_to_sync(get_channel_layer().group_send)(room.group_name, {
            'type': 'chat.secret', 'encrypted': room.encrypted,
            'username': request.user.username, 'user_id': request.user.id,
        })
    except Exception:
        logger.exception('set_secret : diffusion')
    return JsonResponse({'ok': True, 'encrypted': room.encrypted})


# ── Ajax call to return a private chatroom or create one if does not exist ────
def create_or_return_private_chat(request, *args, **kwargs):
	user1 = request.user
	payload = {}
	if user1.is_authenticated:
		if request.method == "POST":
			user2_id = request.POST.get("user2_id")
			try:
				user2 = Account.objects.get(pk=user2_id)
				from account.models import UserBlock
				if UserBlock.is_blocked_between(user1, user2) or not user2.visible_to(user1):
					# (bloqué, ou compte « Pola seulement » qu'on n'a pas trouvé par son numéro)
					payload['ok'] = False
					payload['response'] = "Cette conversation n'est pas disponible."
					return HttpResponse(json.dumps(payload), content_type="application/json", status=403)
				chat = find_or_create_private_chat(user1, user2)
				# `ok` est ce que lisent les pages ; la phrase anglaise reste pour une page
				# gardée en cache qui la comparait encore.
				payload['ok'] = True
				payload['response'] = "Successfully got the chat."
				payload['chatroom_id'] = chat.id
			except (Account.DoesNotExist, ValueError):
				payload['ok'] = False
				payload['response'] = "Cette conversation n'est pas disponible."
	else:
		payload['ok'] = False
		payload['response'] = "Connectez-vous pour écrire à quelqu'un."
	return HttpResponse(json.dumps(payload), content_type="application/json")


@login_required(login_url="login")
def send_story_reply(request):
    """
    POST /chat/story-reply/
    Params: story_author_id, message
    Crée ou récupère la room privée, insère le message, met à jour les non-lus.
    Retourne JSON {ok: true, chatroom_id: id}.
    """
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'POST required'}, status=405)

    from django.contrib.auth import get_user_model
    import django.utils.timezone as tz

    User = get_user_model()
    try:
        author_id = int(request.POST.get('story_author_id', 0))
        message   = request.POST.get('message', '').strip()[:500]
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Invalid params'}, status=400)

    if not message:
        return JsonResponse({'ok': False, 'error': 'Empty message'}, status=400)
    if author_id == request.user.id:
        return JsonResponse({'ok': False, 'error': 'Cannot reply to own story'}, status=400)

    try:
        author = User.objects.get(pk=author_id)
    except User.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'User not found'}, status=404)
    from account.models import UserBlock
    if not author.visible_to(request.user) or UserBlock.is_blocked_between(request.user, author):
        return JsonResponse({'ok': False, 'error': 'User not found'}, status=404)

    # Trouver ou créer la room (bidirectionnel)
    room = PrivateChatRoom.objects.filter(
        user1=request.user, user2=author
    ).first() or PrivateChatRoom.objects.filter(
        user1=author, user2=request.user
    ).first()

    if not room:
        room = PrivateChatRoom.objects.create(
            user1=request.user,
            user2=author,
            is_active=True,   # visible dans la sidebar des deux côtés
        )
    elif not room.is_active:
        room.is_active = True
        room.save(update_fields=['is_active'])

    # Conversation secrète : le serveur n'y écrit jamais de texte en clair (la réponse à une story
    # part d'ici, sans chiffrement). La personne répond depuis la messagerie, où c'est chiffré.
    if room.encrypted:
        return JsonResponse({'ok': False, 'code': 'SECRET_ROOM', 'chatroom_id': room.id,
                             'error': 'Vous avez une conversation secrète avec cette personne : '
                                      'répondez depuis la messagerie.'}, status=409)

    # Créer le message
    msg = RoomChatMessage.objects.create(
        user=request.user,
        room=room,
        content=message,
    )

    # Mettre à jour les non-lus pour le destinataire (auteur)
    try:
        unread, _ = UnreadChatRoomMessages.objects.get_or_create(
            room=room, user=author
        )
        unread.count += 1
        unread.most_recent_message = message[:500]
        unread.reset_timestamp = tz.now()
        unread.save(update_fields=['count', 'most_recent_message', 'reset_timestamp'])
    except Exception:
        pass  # non-bloquant

    # La conversation, si elle est ouverte chez l'un ou l'autre, montre la réponse tout de suite.
    try:
        from chat.e2ee_check import ms
        async_to_sync(get_channel_layer().group_send)(room.group_name, {
            "type": "chat.message",
            "profile_image": request.user.profile_image.url if request.user.profile_image else "",
            "username": request.user.username, "user_id": request.user.id,
            "message": message, "msg_id": msg.id, "encrypted": False, "ts": ms(msg.timestamp),
        })
    except Exception:
        logger.exception('send_story_reply : diffusion')

    # Notification push + WebSocket au destinataire
    try:
        from notification.models import PushSubscription, Notification
        from django.contrib.contenttypes.models import ContentType
        from channels.layers import get_channel_layer
        from asgiref.sync import async_to_sync
        from django.contrib.humanize.templatetags.humanize import naturaltime
        from django.urls import reverse

        chat_url = request.build_absolute_uri(
            reverse('chat:private-chat-room') + f'?room_id={room.id}'
        )
        PushSubscription.send_notification(
            user=author,
            title='VAZIMBA — Story',
            body=f"{request.user.username} a répondu à votre story : {message[:60]}",
            url=chat_url,
        )
        notif = Notification.objects.create(
            target=author,
            from_user=request.user,
            redirect_url=chat_url,
            verb=f"{request.user.username} a répondu à votre story",
            read=False,
        )
        # Diffusion temps réel : signal post_save de Notification (notification/signals.py)
    except Exception:
        pass

    return JsonResponse({'ok': True, 'chatroom_id': room.id, 'msg_id': msg.id})









@login_required(login_url="login")
def get_ice_servers(request):
    """
    Retourne les serveurs ICE (STUN + TURN) pour WebRTC.
    Si METERED_API_KEY + METERED_APP_ID sont définis en variable d'env,
    retourne des credentials temporaires Metered.ca (TURN mondial fiable, 50 GB/mois gratuit).
    Sinon, fallback vers l'open relay communautaire (moins fiable sur mobile 4G/CGNAT).

    Pour activer Metered.ca gratuit :
    1. Créer un compte sur https://app.metered.ca
    2. Créer une app, récupérer l'App ID et l'API Key
    3. Sur Railway : ajouter METERED_API_KEY=<clé> et METERED_APP_ID=<id_app>
    """
    import requests as _r

    stun_urls = [
        "stun:stun.l.google.com:19302",
        "stun:stun1.l.google.com:19302",
        "stun:stun.cloudflare.com:3478",
        "stun:stun.relay.metered.ca:80",
    ]
    servers = [{"urls": stun_urls}]

    api_key = os.environ.get('METERED_API_KEY', '')
    app_id  = os.environ.get('METERED_APP_ID', '')

    if api_key and app_id:
        try:
            resp = _r.get(
                f"https://{app_id}.metered.ca/api/v1/turn/credentials",
                params={"apiKey": api_key},
                timeout=3
            )
            if resp.ok:
                turn_list = resp.json()
                if isinstance(turn_list, list) and turn_list:
                    servers.extend(turn_list)
                    return JsonResponse({"iceServers": servers, "source": "metered"})
        except Exception:
            pass  # fall through to open relay

    # Fallback : plusieurs TURN publics communautaires (ordre de fiabilité décroissant)
    # freestun.net = serveur européen, souvent plus accessible sur les réseaux mobiles
    # openrelay.metered.ca = communauté US, souvent surchargé/bloqué
    servers.extend([
        {
            "urls": ["turn:freestun.net:3479", "turns:freestun.net:5350"],
            "username": "free",
            "credential": "free"
        },
        {
            "urls": [
                "turn:openrelay.metered.ca:443",
                "turns:openrelay.metered.ca:443?transport=tcp"
            ],
            "username": "openrelayproject",
            "credential": "openrelayproject"
        }
    ])
    return JsonResponse({"iceServers": servers, "source": "community-fallback"})


@csrf_exempt          # (appelé par le service worker, qui n'a pas de jeton CSRF ; la session suffit :
@require_POST         #  son cookie est « SameSite=Lax », un autre site ne peut pas l'envoyer en POST)
@login_required(login_url="login")
def call_reject_push(request):
    """
    Appelé par le Service Worker quand l'utilisateur clique "Refuser" sur
    la push notification d'appel entrant (écran éteint ou app en arrière-plan).
    Envoie MSG_TYPE_CALL_REJECT au caller via le channel layer.
    """
    room_id = request.GET.get('room_id') or request.POST.get('room_id')
    if not room_id:
        return JsonResponse({'ok': False, 'error': 'room_id manquant'}, status=400)

    try:
        room = PrivateChatRoom.objects.get(pk=room_id)
    except (PrivateChatRoom.DoesNotExist, ValueError):
        room = None
    # Seule l'une des deux personnes de la conversation peut refuser l'appel (avant, n'importe
    # quel membre connecté pouvait couper l'appel d'un autre).
    if room is None or request.user.pk not in (room.user1_id, room.user2_id):
        return JsonResponse({'ok': False, 'error': 'Room introuvable'}, status=404)

    # Identifier le caller (l'autre participant)
    caller = room.user1 if room.user2 == request.user else room.user2

    # Envoyer MSG_TYPE_CALL_REJECT au groupe personnel du caller
    try:
        channel_layer = get_channel_layer()
        async_to_sync(channel_layer.group_send)(
            f"user_{caller.id}",
            {
                "type":     "chat.call",
                "msg_type": MSG_TYPE_CALL_REJECT,
                "user_id":  request.user.id,
            }
        )
    except Exception:
        logger.exception('call_reject_push')
        return JsonResponse({'ok': False, 'error': 'Erreur interne.'}, status=500)

    return JsonResponse({'ok': True})
