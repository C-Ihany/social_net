"""
Rediffusion d'un live.

Pendant le live, les fragments vidéo envoyés par l'hôte sont écrits au fur et à mesure
sur le disque (jamais gardés en mémoire). L'hôte redémarre son enregistreur à chaque
arrivée d'un spectateur ou changement de caméra : chaque redémarrage ouvre un nouveau
segment. À la fin du live, les segments sont recollés en un seul fichier (ffmpeg, sans
réencodage), rangés dans le stockage des médias, et la rediffusion attend la décision de
l'hôte : la publier ou la supprimer. Elle s'efface d'elle-même après KEEP_DAYS jours.
"""
import base64
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from datetime import timedelta

logger = logging.getLogger(__name__)

ROOT = os.path.join(tempfile.gettempdir(), 'vazimba-live')
MAX_SECONDS = 2 * 3600            # au-delà, le live continue mais n'est plus enregistré
MAX_BYTES = 3 * 1024 ** 3
KEEP_DAYS = 30
MIN_SEGMENT_BYTES = 20 * 1024     # un segment plus petit n'a pas d'image exploitable
MIN_SECONDS = 5                   # un live de quelques secondes ne laisse pas de rediffusion
FFMPEG_TIMEOUT = 900

_recordings = {}                  # room_id (str) → état de l'enregistrement en cours


def _dir(room_id):
    return os.path.join(ROOT, str(room_id))


def write(room_id, data_b64, is_init, mime):
    """Ajoute un fragment au segment en cours ; `is_init` ouvre un nouveau segment."""
    rid = str(room_id)
    state = _recordings.get(rid)
    try:
        if state is None:
            if not is_init:
                return                      # on attend un début de flux
            shutil.rmtree(_dir(rid), ignore_errors=True)
            os.makedirs(_dir(rid), exist_ok=True)
            state = _recordings[rid] = {'n': 0, 'file': None, 'bytes': 0, 'full': False,
                                        'started': time.monotonic(),
                                        'ext': 'mp4' if 'mp4' in (mime or '') else 'webm'}
        if state['full'] or not data_b64:
            return
        raw = base64.b64decode(data_b64)
        if (state['bytes'] + len(raw) > MAX_BYTES
                or time.monotonic() - state['started'] > MAX_SECONDS):
            state['full'] = True
            if state['file']:
                state['file'].close()
                state['file'] = None
            return
        if is_init or state['file'] is None:
            if state['file']:
                state['file'].close()
            state['n'] += 1
            state['file'] = open(os.path.join(_dir(rid), f"seg_{state['n']:04d}.{state['ext']}"), 'wb')
        state['file'].write(raw)
        state['bytes'] += len(raw)
    except Exception:
        logger.exception('rediffusion : écriture du live %s', rid)


def finish(room_id):
    """Fin du live : ferme l'enregistrement et prépare la rediffusion en arrière-plan.
    Sans effet si rien n'a été enregistré ou si c'est déjà fait."""
    rid = str(room_id)
    state = _recordings.pop(rid, None)
    if state is None:
        return
    try:
        if state['file']:
            state['file'].close()
    except Exception:
        pass
    threading.Thread(target=_finalize, args=(rid, _dir(rid), state['ext']), daemon=True).start()


def _run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, timeout=FFMPEG_TIMEOUT)
    except Exception as exc:
        logger.warning('rediffusion : %s a échoué : %s', cmd[0], exc)
        return None


def assemble(folder, ext):
    """Recolle les segments du dossier en un fichier lisible, avec durée et repères pour
    avancer dans la vidéo. Renvoie (chemin, durée en secondes ou None) ; (None, None) s'il
    n'y a rien d'exploitable."""
    segments = sorted(
        os.path.join(folder, name) for name in os.listdir(folder)
        if name.startswith('seg_') and os.path.getsize(os.path.join(folder, name)) >= MIN_SEGMENT_BYTES)
    if not segments:
        return None, None
    out = os.path.join(folder, f'replay.{ext}')
    done = False
    if shutil.which('ffmpeg'):
        # MP4 : l'index en tête de fichier, pour que la lecture démarre sans tout télécharger
        tail = ['-c', 'copy'] + (['-movflags', '+faststart'] if ext == 'mp4' else []) + [out]
        if len(segments) == 1:
            cmd = ['ffmpeg', '-y', '-fflags', '+genpts', '-i', segments[0]] + tail
        else:
            listing = os.path.join(folder, 'segments.txt')
            with open(listing, 'w') as handle:
                handle.writelines(f"file '{path}'\n" for path in segments)
            cmd = ['ffmpeg', '-y', '-fflags', '+genpts', '-f', 'concat', '-safe', '0', '-i', listing] + tail
        result = _run(cmd)
        done = bool(result and result.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0)
        if not done and result is not None:
            logger.warning('rediffusion : ffmpeg : %s', result.stderr.decode('utf-8', 'replace')[-400:])
    if not done:
        out = max(segments, key=os.path.getsize)      # à défaut : le plus long passage d'un seul tenant
    duration = None
    if shutil.which('ffprobe'):
        probe = _run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                      '-of', 'default=noprint_wrappers=1:nokey=1', out])
        try:
            duration = int(float(probe.stdout.decode().strip()))
        except Exception:
            duration = None
    return out, duration


def _finalize(room_id, folder, ext):
    from django.core.files import File
    from django.db import close_old_connections
    from django.utils import timezone
    from .models import LiveRoom
    close_old_connections()
    try:
        room = LiveRoom.objects.filter(pk=room_id).select_related('host').first()
        if room is None:
            return
        LiveRoom.objects.filter(pk=room.pk).update(replay_status=LiveRoom.REPLAY_PROCESSING)
        path, duration = assemble(folder, ext)
        if path is None or (duration is not None and duration < MIN_SECONDS):
            LiveRoom.objects.filter(pk=room.pk).update(replay_status='')
            return
        with open(path, 'rb') as handle:
            room.replay_file.save(f'{uuid.uuid4().hex}.{ext}', File(handle), save=False)
        room.replay_status = LiveRoom.REPLAY_DRAFT
        room.replay_duration = duration
        room.replay_expires_at = timezone.now() + timedelta(days=KEEP_DAYS)
        room.save(update_fields=['replay_file', 'replay_status', 'replay_duration', 'replay_expires_at'])
        _tell_host(room)
    except Exception:
        logger.exception('rediffusion : préparation du live %s', room_id)
        LiveRoom.objects.filter(pk=room_id, replay_status=LiveRoom.REPLAY_PROCESSING).update(replay_status='')
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        close_old_connections()


def _tell_host(room):
    """Prévient l'hôte que sa rediffusion l'attend (cloche + push)."""
    try:
        from django.contrib.contenttypes.models import ContentType
        from django.urls import reverse
        from django.utils.translation import gettext as _
        from notification.models import Notification, PushSubscription
        url = reverse('video:replay', args=[room.pk])
        Notification.objects.create(
            target=room.host, from_user=room.host, redirect_url=url,
            verb=f'The replay of {room.title} is ready.',
            content_type=ContentType.objects.get_for_model(room), object_id=str(room.pk))
        PushSubscription.send_notification(
            room.host, 'Vazimba', _('La rediffusion de « %(name)s » est prête') % {'name': room.title}, url)
    except Exception:
        logger.exception('rediffusion : notification')


def remove(room):
    """Supprime la rediffusion d'un live (fichier compris)."""
    from .models import LiveRoom
    try:
        if room.replay_file:
            room.replay_file.delete(save=False)
    except Exception:
        logger.exception('rediffusion : suppression du fichier du live %s', room.pk)
    LiveRoom.objects.filter(pk=room.pk).update(
        replay_file='', replay_status='', replay_available=False, replay_duration=None, replay_expires_at=None)


def purge():
    """Tâche quotidienne : efface les rediffusions arrivées à échéance et les dossiers
    d'enregistrement abandonnés (serveur redémarré en plein live). Renvoie le nombre effacé."""
    from django.utils import timezone
    from .models import LiveRoom
    count = 0
    for room in LiveRoom.objects.exclude(replay_file='').filter(replay_expires_at__lt=timezone.now()):
        remove(room)
        count += 1
    # Une préparation interrompue par un redémarrage ne finira jamais
    LiveRoom.objects.filter(replay_status=LiveRoom.REPLAY_PROCESSING,
                            ended_at__lt=timezone.now() - timedelta(hours=6)).update(replay_status='')
    if os.path.isdir(ROOT):
        for name in os.listdir(ROOT):
            path = os.path.join(ROOT, name)
            if name not in _recordings and time.time() - os.path.getmtime(path) > 86400:
                shutil.rmtree(path, ignore_errors=True)
    return count
