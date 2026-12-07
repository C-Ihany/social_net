import io
import logging

import requests as http_requests

from django.conf import settings
from django.core.cache import cache
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import InMemoryUploadedFile
from django.http import JsonResponse
from django.shortcuts import render, get_object_or_404
from django.views.decorators.http import require_POST, require_GET
from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone
from django.utils.translation import gettext as _

from stories.models import Story, StoryView, StoryReaction, StoryReply

_logger = logging.getLogger(__name__)


def _json_body(request):
    """Corps JSON de la requête, ou {} s'il est absent/invalide.

    json.loads() sur un corps malformé levait une JSONDecodeError non
    interceptée : erreur 500 déclenchable par n'importe quel client.
    """
    import json
    try:
        return json.loads(request.body or '{}') or {}
    except (ValueError, UnicodeDecodeError):
        return {}


# ── MIME helpers ──────────────────────────────────────────────────────────────
_IMAGE_MIME = {
    'image/jpeg', 'image/jpg', 'image/png', 'image/gif',
    'image/webp', 'image/bmp', 'image/heic', 'image/heif',
}
_VIDEO_MIME = {
    'video/mp4', 'video/webm', 'video/ogg', 'video/quicktime',
    'video/x-msvideo',
}
_AUDIO_MIME = {
    'audio/mpeg', 'audio/mp3', 'audio/ogg', 'audio/wav',
    'audio/webm', 'audio/aac', 'audio/x-m4a', 'audio/m4a',
    'audio/x-wav',
}


def _is_verified_seller(user):
    """Retourne True si l'utilisateur est un commerçant avec vérification approuvée."""
    try:
        return user.seller_verification.is_approved
    except Exception:
        return False


def _can_post_story(user):
    """Tous les utilisateurs connectés peuvent poster une story."""
    return user.is_authenticated


def _media_url(story):
    """Retourne l'URL du média."""
    if not story.media or not story.media.name:
        return None
    try:
        return story.media.url
    except Exception:
        return None


def _audio_url(story):
    """Retourne l'URL du fichier audio, ou None."""
    if not story.audio or not story.audio.name:
        return None
    try:
        return story.audio.url
    except Exception:
        return None


# ── Téléchargement audio depuis URL externe ───────────────────────────────────
_AUDIO_MAX_BYTES = 8 * 1024 * 1024  # 8 Mo

# Hôtes autorisés pour le téléchargement d'un extrait audio.
# La fonctionnalité ne sert qu'à récupérer les pistes proposées par la
# recherche Jamendo : toute autre destination est refusée.
_AUDIO_URL_ALLOWED_HOSTS = (
    'dzcdn.net',             # extraits Deezer (cdnt-preview.dzcdn.net, cdns-preview-*.dzcdn.net)
    'jamendo.com',
    'api.jamendo.com',
    'storage-new.newjamendo.com',
    'prod-1.storage.jamendo.com',
    'mp3l.jamendo.com',
    'mp3d.jamendo.com',
)


def _check_audio_url(url):
    """Valide l'URL avant téléchargement (protection SSRF).

    Sans ce contrôle, un utilisateur authentifié pouvait faire émettre au
    serveur une requête HTTP arbitraire — services internes, endpoint de
    métadonnées du cloud (169.254.169.254), scan de ports — le message
    d'erreur renvoyé servant d'oracle sur ce qui répond.
    """
    from urllib.parse import urlparse

    parsed = urlparse(url or '')
    if parsed.scheme not in ('http', 'https'):
        raise ValueError("URL audio invalide.")

    host = (parsed.hostname or '').lower()
    if not any(host == h or host.endswith('.' + h) for h in _AUDIO_URL_ALLOWED_HOSTS):
        raise ValueError("Source audio non autorisée (utilisez la recherche musique).")
    return url


def _download_audio_from_url(url):
    """
    Télécharge un fichier audio depuis une URL externe autorisée.
    Retourne (InMemoryUploadedFile, mime_type) ou lève ValueError.
    """
    _check_audio_url(url)
    try:
        r = http_requests.get(url, timeout=15, stream=True,
                              allow_redirects=False,   # pas de rebond hors allowlist
                              headers={'User-Agent': 'Vazimba/1.0'})
        r.raise_for_status()
    except Exception as exc:
        _logger.warning("Téléchargement audio échoué (%s) : %s", url, exc)
        raise ValueError("Impossible de télécharger l'audio depuis cette adresse.")

    content_type = r.headers.get('Content-Type', '').split(';')[0].strip().lower()
    # Certains serveurs renvoient application/octet-stream pour les MP3
    if content_type not in _AUDIO_MIME and not content_type.startswith('audio/'):
        raise ValueError(f"Type MIME non audio : {content_type}")

    data = b''
    for chunk in r.iter_content(chunk_size=32768):
        data += chunk
        if len(data) > _AUDIO_MAX_BYTES:
            raise ValueError("Fichier audio trop volumineux (max 8 Mo).")

    if not data:
        raise ValueError("Fichier audio vide.")

    # Deviner l'extension
    ext_map = {
        'audio/mpeg': 'mp3', 'audio/mp3': 'mp3',
        'audio/ogg': 'ogg', 'audio/wav': 'wav', 'audio/x-wav': 'wav',
        'audio/webm': 'webm', 'audio/aac': 'aac',
        'audio/x-m4a': 'm4a', 'audio/m4a': 'm4a',
    }
    ext = ext_map.get(content_type, 'mp3')
    filename = f'audio_from_url.{ext}'

    buf = io.BytesIO(data)
    file_obj = InMemoryUploadedFile(
        file=buf,
        field_name='audio',
        name=filename,
        content_type=content_type,
        size=len(data),
        charset=None,
    )
    return file_obj, content_type


def _clean_story_link(link):
    """Lien d'une story : http(s) ou chemin interne uniquement.

    Le champ finissait tel quel dans un href : un lien « javascript:… »
    s'exécutait au clic chez celui qui regardait la story.
    """
    from urllib.parse import urlparse
    link = (link or '').strip()[:500]
    if not link:
        return ''
    if link.startswith('/') and not link.startswith('//'):
        return link
    parsed = urlparse(link)
    if parsed.scheme in ('http', 'https') and parsed.netloc:
        return link
    return ''


def _visible_stories(viewer, stories):
    """Écarte les stories des comptes bloqués (dans un sens ou dans l'autre)
    et des comptes « Pola seulement » que `viewer` ne peut pas voir."""
    from account.models import UserBlock
    hidden = UserBlock.hidden_user_ids(viewer)
    verdict = {}
    out = []
    for story in stories:
        uid = story.user_id
        if uid in hidden:
            continue
        if uid not in verdict:
            verdict[uid] = story.user.visible_to(viewer)
        if verdict[uid]:
            out.append(story)
    return out


def _story_for_interaction(viewer, story_id):
    """Story encore active que `viewer` a le droit de voir, ou None."""
    story = Story.objects.select_related('user').filter(pk=story_id).first()
    if story is None or not story.is_active:
        return None
    return story if _visible_stories(viewer, [story]) else None


def _seen_story_ids(viewer, stories):
    """Ids des stories déjà vues par `viewer`, en une seule requête."""
    if not (viewer and viewer.is_authenticated):
        return set()
    ids = [s.id for s in stories]
    if not ids:
        return set()
    return set(StoryView.objects.filter(viewer=viewer, story_id__in=ids)
               .values_list('story_id', flat=True))


def _with_view_counts(qs):
    """Annote le nombre de vues pour éviter un COUNT par story."""
    return qs.annotate(
        n_views=Count('views', distinct=True),
        n_reactions=Count('reactions', distinct=True),
        n_replies=Count('replies', distinct=True),
    )


def _attach_my_reactions(viewer, stories):
    """Pose sur chaque story `_my_reaction` (l'emoji du visiteur, ou '') en une requête."""
    mine = {}
    if viewer and viewer.is_authenticated and stories:
        mine = dict(StoryReaction.objects.filter(user=viewer, story_id__in=[s.id for s in stories])
                    .values_list('story_id', 'emoji'))
    for s in stories:
        s._my_reaction = mine.get(s.id, '')


def _story_to_dict(story, viewer, seen_ids=None):
    """Sérialise une Story en dict JSON-compatible.

    `seen_ids` (ensemble pré-calculé par _seen_story_ids) et l'annotation
    `n_views` évitent les deux requêtes par story que faisait l'ancienne
    version : la barre des stories en coûtait 2 × N à chaque ouverture du fil.
    """
    seen = False
    if viewer and viewer.is_authenticated:
        if seen_ids is not None:
            seen = story.id in seen_ids
        else:
            seen = StoryView.objects.filter(story=story, viewer=viewer).exists()

    try:
        avatar = story.user.profile_image.url
    except Exception:
        avatar = '/static/images/default_profile_image.png'

    is_mine = bool(viewer and viewer.is_authenticated and story.user_id == viewer.id)
    n_reactions = getattr(story, 'n_reactions', None)
    n_replies = getattr(story, 'n_replies', None)
    my_reaction = getattr(story, '_my_reaction', None)
    if my_reaction is None:
        my_reaction = ''
        if viewer and viewer.is_authenticated:
            my_reaction = (StoryReaction.objects.filter(story=story, user=viewer)
                           .values_list('emoji', flat=True).first() or '')

    return {
        'id':          story.id,
        'user_id':     story.user.id,
        'username':    story.user.username,
        'avatar':      avatar,
        'story_type':  story.story_type,
        'media_url':   _media_url(story),
        'media_type':  story.media_type,
        'audio_url':        _audio_url(story),
        'audio_type':       story.audio_type,
        'audio_trim_start': story.audio_trim_start,
        'caption':     story.caption,
        'bg_gradient': story.bg_gradient,
        'text_align':  story.text_align,
        'text_x':      story.text_x,
        'text_y':      story.text_y,
        'text_color':  story.text_color or '#ffffff',
        'text_size':   story.text_size or 0,
        'text_bg':     story.text_bg or 'none',
        'media_fit':   story.media_fit or 'contain',
        'link':        _clean_story_link(story.link),
        'link_label':  story.link_label or _("Voir l'offre"),
        'created_at':  story.created_at.isoformat(),
        'expires_at':  story.expires_at.isoformat(),
        'time_left':   story.time_left_seconds,
        'view_count':  getattr(story, 'n_views', None) if getattr(story, 'n_views', None) is not None else story.view_count,
        'seen':        seen,
        'is_mine':     is_mine,
        # Rail d'actions de la visionneuse : « J'aime » visible de tous ; le nombre de
        # réponses est privé (les réponses sont des messages adressés à l'auteur).
        'reaction_count': n_reactions if n_reactions is not None else story.reactions.count(),
        'reply_count':    (n_replies if n_replies is not None else story.replies.count()) if is_mine else None,
        'my_reaction':    my_reaction,
    }


# ── CONTEXT helper ────────────────────────────────────────────────────────────
def _seller_context(user):
    """Dict de contexte indiquant si l'utilisateur peut publier des stories."""
    return {'can_post_story': _can_post_story(user)}


# ── PAGE DÉDIÉE ───────────────────────────────────────────────────────────────
def stories_page(request):
    """
    Page /stories/ — les stories actives visibles par le visiteur (hors
    comptes bloqués et comptes « Pola seulement »). Lisible sans connexion.
    """
    now = timezone.now()

    # Stories actives de tous les utilisateurs, groupées par auteur
    stories_qs = (
        Story.objects
        .filter(expires_at__gt=now)
        .select_related('user')
        .order_by('user', 'created_at')   # chronologique : premier story = plus ancien
    )

    # Grouper par utilisateur
    grouped = {}
    for story in _visible_stories(request.user, stories_qs):
        story.link = _clean_story_link(story.link)   # anciennes stories : lien assaini à l'affichage
        uid = story.user_id
        if uid not in grouped:
            try:
                avatar = story.user.profile_image.url
            except Exception:
                avatar = '/static/images/default_profile_image.png'
            grouped[uid] = {
                'user':    story.user,
                'avatar':  avatar,
                'stories': [],
            }
        grouped[uid]['stories'].append(story)

    all_groups = list(grouped.values())

    # Séparer le groupe de l'utilisateur courant des autres
    my_group    = None
    other_groups = []
    for g in all_groups:
        if request.user.is_authenticated and g['user'].id == request.user.id:
            my_group = g
        else:
            other_groups.append(g)

    ctx = {
        'seller_groups':  other_groups,   # autres utilisateurs
        'my_group':       my_group,        # groupe de l'utilisateur connecté
        'now':            now,
    }
    ctx.update(_seller_context(request.user))
    return render(request, 'stories/story_list.html', ctx)


# ── UPLOAD PRÉALABLE ─────────────────────────────────────────────────────────
_TMP_TTL = 3600   # un média envoyé mais jamais publié expire au bout d'une heure


def _tmp_key(token):
    return f'story:tmp:{token}'


@login_required(login_url='login')
@require_POST
def upload_story_media(request):
    """POST /stories/upload/ — envoie la photo/vidéo dès sa sélection.

    Pourquoi : dans la WebView Android de l'application, la page ne peut pas
    lire le fichier choisi (ni canvas, ni FileReader) alors que l'envoi, lui,
    fonctionne. Le serveur renvoie donc une URL https qui sert d'aperçu, et
    un jeton que la publication réutilise : la story part ensuite sans
    renvoyer le média.
    """
    import uuid
    media_file = request.FILES.get('media')
    if not media_file:
        return JsonResponse({'error': 'Aucun fichier.'}, status=400)
    if media_file.size > 50 * 1024 * 1024:
        return JsonResponse({'error': 'Fichier trop volumineux (max 50 Mo).'}, status=400)
    mime = (media_file.content_type or '').split(';')[0].strip().lower()
    if mime in _IMAGE_MIME:
        media_type = 'image'
        from post.media_utils import compress_image
        media_file = compress_image(media_file)
    elif mime in _VIDEO_MIME:
        media_type = 'video'
    else:
        return JsonResponse({'error': 'Format de fichier non supporté.'}, status=400)
    token = uuid.uuid4().hex
    orig = getattr(media_file, 'name', '') or ''
    ext = ('.' + orig.rsplit('.', 1)[-1].lower()) if '.' in orig else ('.webp' if media_type == 'image' else '.mp4')
    name = default_storage.save(f'stories/{request.user.id}/tmp_{token}{ext[:6]}', media_file)
    cache.set(_tmp_key(token), {'name': name, 'media_type': media_type, 'user': request.user.id}, _TMP_TTL)
    return JsonResponse({'ok': True, 'token': token, 'url': default_storage.url(name), 'media_type': media_type})


@login_required(login_url='login')
@require_POST
def discard_story_media(request):
    """POST /stories/upload/discard/ — le créateur a été fermé sans publier."""
    token = request.POST.get('token', '')
    info = cache.get(_tmp_key(token)) if token else None
    if info and info.get('user') == request.user.id:
        cache.delete(_tmp_key(token))
        try:
            default_storage.delete(info['name'])
        except Exception:
            pass
    return JsonResponse({'ok': True})


# ── CREATE ────────────────────────────────────────────────────────────────────
@login_required(login_url='login')
@require_POST
def create_story(request):
    story_type  = request.POST.get('story_type', 'image')
    if story_type not in ('image', 'video', 'image_text', 'text'):
        story_type = 'image'
    caption     = request.POST.get('caption', '').strip()[:200]
    bg_gradient = request.POST.get('bg_gradient', 'grad_cyan')
    text_align  = request.POST.get('text_align', 'center')
    text_color  = request.POST.get('text_color', '#ffffff').strip()[:20]
    text_bg     = request.POST.get('text_bg', 'none')
    if text_bg not in ('none', 'soft', 'solid'):
        text_bg = 'none'
    media_fit   = request.POST.get('media_fit', 'contain')
    if media_fit not in ('contain', 'cover'):
        media_fit = 'contain'
    try:
        text_size = max(0.0, min(20.0, float(request.POST.get('text_size', 0) or 0)))
    except (ValueError, TypeError):
        text_size = 0.0
    if text_align not in ('left', 'center', 'right'):
        text_align = 'center'
    link        = _clean_story_link(request.POST.get('link', ''))
    link_label  = request.POST.get('link_label', '').strip()[:60]
    media_file  = request.FILES.get('media')
    audio_file  = request.FILES.get('audio')
    # Média déjà envoyé via /stories/upload/ : on reprend le fichier stocké
    media_token = request.POST.get('media_token', '').strip()
    tmp_info = None
    if media_token and not media_file:
        tmp_info = cache.get(_tmp_key(media_token))
        if not tmp_info or tmp_info.get('user') != request.user.id:
            return JsonResponse({'error': 'Média expiré, choisissez-le à nouveau.'}, status=400)
    audio_url_input = request.POST.get('audio_url', '').strip()  # URL externe
    try:
        audio_trim_start = max(0.0, float(request.POST.get('audio_trim_start', 0)))
    except (ValueError, TypeError):
        audio_trim_start = 0.0
    # Position du texte (0–100 %) — clampée côté serveur
    try:
        text_x = max(5.0, min(95.0, float(request.POST.get('text_x', 50))))
        text_y = max(5.0, min(95.0, float(request.POST.get('text_y', 50))))
    except (ValueError, TypeError):
        text_x, text_y = 50.0, 50.0

    # Validation
    if story_type in ('image', 'video', 'image_text') and not media_file and not tmp_info:
        return JsonResponse({'error': 'Média requis pour ce type de story.'}, status=400)
    if story_type == 'text' and not caption:
        return JsonResponse({'error': 'Le texte ne peut pas être vide.'}, status=400)

    # Taille max : 50 Mo pour le média, 8 Mo pour l'audio
    if media_file and media_file.size > 50 * 1024 * 1024:
        return JsonResponse({'error': 'Fichier trop volumineux (max 50 Mo).'}, status=400)
    if audio_file and audio_file.size > _AUDIO_MAX_BYTES:
        return JsonResponse({'error': 'Fichier audio trop volumineux (max 8 Mo).'}, status=400)

    # Si l'utilisateur a fourni une URL externe, télécharger le fichier
    if audio_url_input and not audio_file:
        try:
            audio_file, _mime = _download_audio_from_url(audio_url_input)
        except ValueError as exc:
            return JsonResponse({'error': str(exc)}, status=400)

    # Valider le MIME audio
    audio_type = ''
    if audio_file:
        audio_mime = (audio_file.content_type or '').split(';')[0].strip().lower()
        if audio_mime not in _AUDIO_MIME and not audio_mime.startswith('audio/'):
            return JsonResponse({'error': 'Format audio non supporté (MP3, OGG, WAV, AAC, M4A).'}, status=400)
        audio_type = audio_mime

    # Détecter le type média
    media_type = ''
    if tmp_info:
        media_type = tmp_info['media_type']
        media_file = tmp_info['name']          # nom déjà présent dans le stockage
    elif media_file:
        mime = (media_file.content_type or '').split(';')[0].strip().lower()
        if mime in _IMAGE_MIME:
            media_type = 'image'
        elif mime in _VIDEO_MIME:
            media_type = 'video'
        else:
            return JsonResponse({'error': 'Format de fichier non supporté.'}, status=400)

    # Image : redimensionnée et convertie en WebP (comme les posts) ; une
    # story de 8 Mo était servie telle quelle dans la barre du fil.
    if media_file and media_type == 'image' and not tmp_info:
        from post.media_utils import compress_image
        media_file = compress_image(media_file)

    try:
        story = Story.objects.create(
            user        = request.user,
            story_type  = story_type,
            media       = media_file,
            media_type  = media_type,
            caption     = caption,
            bg_gradient = bg_gradient,
            text_align  = text_align,
            text_x      = text_x,
            text_y      = text_y,
            text_color  = text_color,
            text_size   = text_size,
            text_bg     = text_bg,
            media_fit   = media_fit,
            audio            = audio_file,
            audio_type       = audio_type,
            audio_trim_start = audio_trim_start,
            link        = link,
            link_label  = link_label,
        )
        if tmp_info:
            cache.delete(_tmp_key(media_token))
    except Exception as e:
        _logger.exception("create_story FAILED: %s", e)
        return JsonResponse({'error': _('Erreur lors de la publication. Réessayez.')}, status=500)

    return JsonResponse({'ok': True, 'story': _story_to_dict(story, request.user)})


# ── DELETE ────────────────────────────────────────────────────────────────────
@login_required(login_url='login')
@require_POST
def delete_story(request, story_id):
    try:
        story = Story.objects.get(pk=story_id, user=request.user)
    except Story.DoesNotExist:
        return JsonResponse({'error': 'Story introuvable.'}, status=404)
    story.delete()
    return JsonResponse({'ok': True})


# ── MARK VIEWED ───────────────────────────────────────────────────────────────
@login_required(login_url='login')
@require_POST
def mark_viewed(request, story_id):
    story = _story_for_interaction(request.user, story_id)
    if story is not None:
        StoryView.objects.get_or_create(story=story, viewer=request.user)
    return JsonResponse({'ok': True})


# ── FEED : stories de tous les commerçants vérifiés ──────────────────────────
@require_GET
def get_feed_stories(request):
    """
    Retourne les stories actives de TOUS les commerçants vérifiés approuvés.
    Si l'utilisateur est connecté, on indique également ses propres stories
    et les stories déjà vues.
    Accessible aux non-connectés (mode lecture seule, seen=False).
    """
    now = timezone.now()
    viewer = request.user if request.user.is_authenticated else None

    # Stories actives de tous les utilisateurs
    stories_qs = _with_view_counts(Story.objects.filter(
        expires_at__gt=now,
    ).select_related('user')).order_by('user', 'created_at')   # chronologique
    stories_list = _visible_stories(request.user, stories_qs)
    seen_ids = _seen_story_ids(viewer, stories_list)
    _attach_my_reactions(viewer, stories_list)

    # Grouper par utilisateur
    grouped = {}
    for story in stories_list:
        try:
            uid = story.user_id
            if uid not in grouped:
                try:
                    avatar = story.user.profile_image.url
                except Exception:
                    avatar = '/static/images/default_profile_image.png'
                grouped[uid] = {
                    'user_id':    uid,
                    'username':   story.user.username,
                    'avatar':     avatar,
                    'stories':    [],
                    'has_unseen': False,
                    'is_mine':    (viewer and uid == viewer.id),
                }
            s = _story_to_dict(story, viewer, seen_ids)
            grouped[uid]['stories'].append(s)
            if not s['seen']:
                grouped[uid]['has_unseen'] = True
        except Exception as exc:
            _logger.exception('[Stories] Erreur story %s : %s', story.id, exc)
            continue

    # Trier : soi-même en premier, puis non vus d'abord
    result = sorted(
        grouped.values(),
        key=lambda g: (
            0 if (viewer and g['user_id'] == viewer.id) else 1,
            0 if g['has_unseen'] else 1,
        )
    )
    return JsonResponse({'groups': result})


# ── MES STORIES ───────────────────────────────────────────────────────────────
@login_required(login_url='login')
@require_GET
def get_my_stories(request):
    now = timezone.now()
    stories_qs = Story.objects.filter(
        user=request.user, expires_at__gt=now
    ).select_related('user').order_by('-created_at')
    stories_list = list(_with_view_counts(stories_qs))
    seen_ids = _seen_story_ids(request.user, stories_list)
    _attach_my_reactions(request.user, stories_list)
    return JsonResponse({
        'stories': [_story_to_dict(s, request.user, seen_ids) for s in stories_list]
    })


# ── RECHERCHE MUSIQUE (proxy Jamendo) ────────────────────────────────────────
@login_required(login_url='login')
@require_GET
def music_search(request):
    """GET /stories/music-search/ — catalogue de musique pour les stories.

    Paramètres : q (recherche libre), tag (tendances | pop | hiphop | rnb | afro | latino | electro |
    rock | reggae | kpop | gospel | love | chill…), limit (≤ 30).

    Source : l'API publique Deezer (sans clé) — extraits de 30 s avec
    pochette, artiste et durée. À l'ouverture de la feuille on renvoie les tendances
    sans rien saisir, comme Facebook. L'ancien catalogue Jamendo ne renvoyait
    plus aucun titre (clé de démonstration vide) ; il reste un repli si une
    vraie clé JAMENDO_CLIENT_ID est configurée.
    Réservé aux connectés et mis en cache une heure : le quota et la latence
    de l'API externe ne pèsent pas sur chaque ouverture.
    """
    query = request.GET.get('q', '').strip()[:80]
    tag = request.GET.get('tag', '').strip().lower()[:20]
    try:
        limit = min(max(int(request.GET.get('limit', 20)), 1), 30)
    except (TypeError, ValueError):
        limit = 20
    key = 'music:' + (('q:' + query.lower()) if query else ('tag:' + (tag or 'tendances'))) + f':{limit}'
    cached = cache.get(key)
    if cached is not None:
        return JsonResponse({'tracks': cached, 'source': 'deezer', 'cached': True})
    try:
        tracks = _deezer_tracks(query, tag, limit)
    except Exception as exc:
        _logger.warning('[music_search] Deezer indisponible : %s', exc)
        tracks = []
    if not tracks and query:
        tracks = _jamendo_tracks(query, limit)
    cache.set(key, tracks, 3600 if tracks else 120)
    return JsonResponse({'tracks': tracks, 'source': 'deezer'})


# Pastilles de genre → classement éditorial Deezer (id de genre) ou playlist
_MUSIC_GENRE_CHARTS = {'afro': 2, 'hiphop': 116, 'rnb': 165, 'dance': 113, 'rock': 152, 'pop': 132}
_MUSIC_PLAYLISTS = {'gospel': 'gospel', 'love': 'love songs', 'chill': 'chill', 'latino': 'latino hits',
                    'electro': 'electro hits', 'reggae': 'reggae classics', 'kpop': 'k-pop hits',
                    'amapiano': 'amapiano', 'rumba': 'rumba congolaise', 'bongo': 'bongo flava'}


def _deezer_get(path, params):
    r = http_requests.get('https://api.deezer.com/' + path, params=params, timeout=8,
                          headers={'User-Agent': 'Vazimba/1.0'})
    r.raise_for_status()
    data = r.json()
    if isinstance(data, dict) and data.get('error'):
        raise ValueError(data['error'])
    return data.get('data', []) if isinstance(data, dict) else []


def _deezer_norm(items):
    out, seen = [], set()
    for t in items:
        if not t.get('preview') or t.get('id') in seen:
            continue
        seen.add(t.get('id'))
        out.append({
            'id':        t.get('id'),
            'name':      t.get('title_short') or t.get('title', ''),
            'artist':    (t.get('artist') or {}).get('name', ''),
            'duration':  30,                                    # extrait de 30 s
            'full_duration': t.get('duration', 0),
            'audio_url': t.get('preview'),
            'image':     (t.get('album') or {}).get('cover_medium') or (t.get('album') or {}).get('cover') or '',
            'explicit':  bool(t.get('explicit_lyrics')),
        })
    return out


def _deezer_tracks(query, tag, limit):
    if query:
        return _deezer_norm(_deezer_get('search', {'q': query, 'limit': limit, 'order': 'RANKING'}))[:limit]
    if tag in _MUSIC_GENRE_CHARTS:
        r = http_requests.get(f'https://api.deezer.com/editorial/{_MUSIC_GENRE_CHARTS[tag]}/charts',
                              params={'limit': limit}, timeout=8, headers={'User-Agent': 'Vazimba/1.0'})
        r.raise_for_status()
        return _deezer_norm(((r.json() or {}).get('tracks') or {}).get('data', []))[:limit]
    if tag in _MUSIC_PLAYLISTS:
        pls = _deezer_get('search/playlist', {'q': _MUSIC_PLAYLISTS[tag], 'limit': 1})
        if pls:
            return _deezer_norm(_deezer_get(f"playlist/{pls[0]['id']}/tracks", {'limit': limit}))[:limit]
        return _deezer_norm(_deezer_get('search', {'q': _MUSIC_PLAYLISTS[tag], 'limit': limit}))[:limit]
    return _deezer_norm(_deezer_get('chart/0/tracks', {'limit': limit}))[:limit]


def _jamendo_tracks(query, limit):
    client_id = getattr(settings, 'JAMENDO_CLIENT_ID', '')
    if not client_id:
        return []
    try:
        resp = http_requests.get(
            'https://api.jamendo.com/v3.0/tracks/',
            params={'client_id': client_id, 'format': 'json', 'limit': limit, 'search': query,
                    'audioformat': 'mp31', 'include': 'musicinfo', 'groupby': 'artist_id'},
            timeout=10,
        )
        resp.raise_for_status()
        return [{'id': t.get('id'), 'name': t.get('name', ''), 'artist': t.get('artist_name', ''),
                 'duration': t.get('duration', 0), 'full_duration': t.get('duration', 0),
                 'audio_url': t.get('audio', ''), 'image': t.get('image', ''), 'explicit': False}
                for t in resp.json().get('results', [])]
    except Exception as exc:
        _logger.warning('[music_search] Erreur Jamendo : %s', exc)
        return []


# ── STORIES D'UN PROFIL ───────────────────────────────────────────────────────
@require_GET
def get_profile_stories(request, user_id):
    from account.models import Account
    try:
        profile_user = Account.objects.get(pk=user_id)
    except Account.DoesNotExist:
        return JsonResponse({'stories': []})
    from account.models import UserBlock
    if not profile_user.visible_to(request.user) or profile_user.pk in UserBlock.hidden_user_ids(request.user):
        return JsonResponse({'stories': []})
    now = timezone.now()
    stories_qs = Story.objects.filter(
        user=profile_user, expires_at__gt=now
    ).select_related('user').order_by('-created_at')
    viewer = request.user if request.user.is_authenticated else None
    stories_list = list(_with_view_counts(stories_qs))
    seen_ids = _seen_story_ids(viewer, stories_list)
    _attach_my_reactions(viewer, stories_list)
    return JsonResponse({
        'stories': [_story_to_dict(s, viewer, seen_ids) for s in stories_list]
    })


# ── VIEWERS LIST ──────────────────────────────────────────────────────────────
@login_required(login_url='login')
def get_story_viewers(request, story_id):
    """
    GET /stories/<id>/viewers/ — liste des viewers pour le créateur.
    Uniquement accessible par le propriétaire de la story.
    """
    try:
        story = Story.objects.get(pk=story_id)
    except Story.DoesNotExist:
        return JsonResponse({'error': 'Story introuvable.'}, status=404)

    if story.user != request.user:
        return JsonResponse({'error': 'Non autorisé.'}, status=403)

    viewers_qs = (
        StoryView.objects
        .filter(story=story)
        .select_related('viewer')
        .order_by('-viewed_at')
    )

    # Construire un dict par user_id pour fusionner vues + réactions
    rows = {}
    for sv in viewers_qs:
        uid = sv.viewer.id
        try:
            avatar = sv.viewer.profile_image.url
        except Exception:
            avatar = '/static/images/default_profile_image.png'
        rows[uid] = {
            'id':        uid,
            'username':  sv.viewer.username,
            'avatar':    avatar,
            'viewed_at': sv.viewed_at.strftime('%H:%M'),
            'emoji':     '',
        }

    # Ajouter les réactions au même dict (ou créer la ligne si pas encore vue)
    reactions_qs = (
        StoryReaction.objects
        .filter(story=story)
        .select_related('user')
        .order_by('-created_at')
    )
    for sr in reactions_qs:
        uid = sr.user.id
        if uid in rows:
            rows[uid]['emoji'] = sr.emoji
        else:
            try:
                avatar = sr.user.profile_image.url
            except Exception:
                avatar = '/static/images/default_profile_image.png'
            rows[uid] = {
                'id':        uid,
                'username':  sr.user.username,
                'avatar':    avatar,
                'viewed_at': '',
                'emoji':     sr.emoji,
            }

    # Fusionner les réponses texte dans le même dict rows (1 ligne par personne)
    replies_qs = (
        StoryReply.objects
        .filter(story=story)
        .select_related('user')
        .order_by('-created_at')   # plus récent d'abord → on garde le premier par user
    )
    seen_reply_uids = set()
    for sr in replies_qs:
        uid = sr.user.id
        if uid in seen_reply_uids:
            continue   # plusieurs réponses du même user → ne garder que la plus récente
        seen_reply_uids.add(uid)
        if uid in rows:
            rows[uid]['reply_msg'] = sr.message
            rows[uid]['reply_at']  = sr.created_at.strftime('%H:%M')
        else:
            # A répondu sans avoir vu (cas rare)
            try:
                avatar = sr.user.profile_image.url
            except Exception:
                avatar = '/static/images/default_profile_image.png'
            rows[uid] = {
                'id':        uid,
                'username':  sr.user.username,
                'avatar':    avatar,
                'viewed_at': '',
                'emoji':     '',
                'reply_msg': sr.message,
                'reply_at':  sr.created_at.strftime('%H:%M'),
            }

    # Tri : emoji en premier, puis réponses sans emoji, puis vues simples
    merged = (
        [r for r in rows.values() if r.get('emoji')]                                   +
        [r for r in rows.values() if not r.get('emoji') and r.get('reply_msg')]        +
        [r for r in rows.values() if not r.get('emoji') and not r.get('reply_msg')]
    )

    return JsonResponse({'viewers': merged, 'count': len(merged)})


# ── Story Reply ───────────────────────────────────────────────────────────────
@login_required
@require_POST
def story_reply(request, story_id):
    """
    POST /stories/<id>/reply/
    Enregistre une réponse texte à une story + envoie une notification à l'auteur.
    """
    # Story expirée, compte bloqué ou invisible : rien à quoi répondre.
    story = _story_for_interaction(request.user, story_id)
    if story is None:
        return JsonResponse({'ok': False, 'error': _("Cette story n'est plus disponible.")}, status=404)
    if story.user == request.user:
        return JsonResponse({'ok': False, 'error': _('Vous ne pouvez pas répondre à votre propre story.')}, status=400)

    # Accepte un corps JSON ou un POST classique (formulaire).
    data    = _json_body(request) or request.POST
    message = (data.get('message') or '').strip()[:500]

    if not message:
        return JsonResponse({'ok': False, 'error': _('Le message est vide.')}, status=400)

    reply = StoryReply.objects.create(story=story, user=request.user, message=message)

    # Notification push + WebSocket à l'auteur
    try:
        from notification.models import PushSubscription, Notification
        from channels.layers import get_channel_layer
        from asgiref.sync import async_to_sync
        from django.contrib.humanize.templatetags.humanize import naturaltime
        from django.urls import reverse

        stories_url = request.build_absolute_uri(reverse('stories:page'))
        PushSubscription.send_notification(
            user=story.user,
            title='VAZIMBA — Story',
            body=f"{request.user.username} a répondu à votre story : {message[:60]}",
            url=stories_url,
        )
        notif = Notification.objects.create(
            target=story.user,
            from_user=request.user,
            redirect_url=stories_url,
            verb=f"{request.user.username} a répondu à votre story",
            read=False,
            # content_type est obligatoire : sans lui la création échouait en silence
            content_type=ContentType.objects.get_for_model(Story),
            object_id=story.id,
        )
        # Diffusion temps réel : signal post_save de Notification (notification/signals.py)
    except Exception:
        pass

    return JsonResponse({'ok': True, 'reply_id': reply.id})


# ── Story Reaction (toggle emoji) ─────────────────────────────────────────────
@login_required
def story_react(request, story_id):
    """
    POST /stories/<id>/react/
    {emoji: '❤️'} → toggle la réaction. Si l'emoji est différent du précédent,
    remplace. Retourne {ok, emoji|null, count}.
    """
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    story = _story_for_interaction(request.user, story_id)
    if story is None:
        return JsonResponse({'ok': False, 'error': _("Cette story n'est plus disponible.")}, status=404)
    data  = _json_body(request) or request.POST
    emoji = (data.get('emoji') or '').strip()

    valid_emojis = {'❤️', '😂', '😮', '😢', '🔥'}
    if emoji not in valid_emojis:
        return JsonResponse({'ok': False, 'error': _('Réaction inconnue.')}, status=400)

    existing = StoryReaction.objects.filter(story=story, user=request.user).first()
    if existing:
        if existing.emoji == emoji:
            # Toggle off
            existing.delete()
            emoji = None
        else:
            existing.emoji = emoji
            existing.save(update_fields=['emoji'])
    else:
        StoryReaction.objects.create(story=story, user=request.user, emoji=emoji)

    count = StoryReaction.objects.filter(story=story).count()

    # Notifier l'auteur de la story (sauf si c'est lui qui réagit)
    if emoji and story.user != request.user:
        try:
            from notification.models import PushSubscription, Notification
            from channels.layers import get_channel_layer
            from asgiref.sync import async_to_sync
            from django.contrib.humanize.templatetags.humanize import naturaltime
            from django.urls import reverse

            stories_url = request.build_absolute_uri(reverse('stories:page'))
            PushSubscription.send_notification(
                user=story.user,
                title='VAZIMBA — Story',
                body=f"{request.user.username} a réagi {emoji} à votre story",
                url=stories_url,
            )
            notif = Notification.objects.create(
                target=story.user,
                from_user=request.user,
                redirect_url=stories_url,
                verb=f"{request.user.username} a réagi {emoji} à votre story",
                read=False,
                # content_type est obligatoire : sans lui la création échouait en silence
                content_type=ContentType.objects.get_for_model(Story),
                object_id=story.id,
            )
            # Diffusion temps réel : signal post_save de Notification (notification/signals.py)
        except Exception:
            pass

    return JsonResponse({'ok': True, 'emoji': emoji, 'count': count})
