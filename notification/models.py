from django.db import models
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
import json


class Notification(models.Model):

	# Who the notification is sent to
	target 						= models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

	# The user that the creation of the notification was triggered by.
	from_user 					= models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True, related_name="from_user")

	redirect_url				= models.URLField(max_length=500, null=True, unique=False, blank=True, help_text="The URL to be visited when a notification is clicked.")

	# statement describing the notification (ex: "Mitch sent you a friend request")
	verb 						= models.CharField(max_length=255, unique=False, blank=True, null=True)

	# When the notification was created/updated
	timestamp 					= models.DateTimeField(auto_now_add=True)

	# Some notifications can be marked as "read". (I used "read" instead of "active". I think its more appropriate)
	read 						= models.BooleanField(default=False, db_index=True)

	# « Vue » : la personne a ouvert la cloche depuis l'arrivée de la notification. La pastille
	# de la cloche compte les notifications ni lues ni vues ; la carte, elle, reste en
	# surbrillance jusqu'au clic (read). Remise à False quand la notification est réarmée.
	seen 						= models.BooleanField(default=False)

	# A generic type that can refer to a FriendRequest, Unread Message, or any other type of "Notification"
	# See article: https://simpleisbetterthancomplex.com/tutorial/2016/10/13/how-to-use-generic-relations.html
	content_type 				= models.ForeignKey(ContentType, on_delete=models.CASCADE)
	object_id 					= models.CharField(max_length=255)  # CharField pour supporter UUID (LiveRoom) et integer PKs
	content_object 				= GenericForeignKey()

	class Meta:
		verbose_name = 'Notification'
		verbose_name_plural = 'Notifications'
		indexes = [
			models.Index(fields=['target', '-timestamp'], name='notif_target_recent_idx'),
			models.Index(fields=['target', 'read'], name='notif_target_read_idx'),
		]

	def __str__(self):
		return self.verb

	def save(self, *args, **kwargs):
		# Une notification enregistrée non lue est nouvelle ou réarmée (nouveau like, demande
		# annulée…) : elle doit de nouveau compter dans la pastille.
		if not self.read and self.seen:
			self.seen = False
			fields = kwargs.get('update_fields')
			if fields is not None and 'seen' not in fields:
				kwargs['update_fields'] = list(fields) + ['seen']
		super().save(*args, **kwargs)

	def get_content_object_type(self):
		return str(self.content_object.get_cname)


# ─────────────────────────────────────────────────────────────
# Web Push Subscription
# ─────────────────────────────────────────────────────────────
class PushSubscription(models.Model):
    user     = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='push_subscriptions',
    )
    endpoint = models.TextField(unique=True)
    p256dh   = models.TextField()   # public key
    auth     = models.TextField()   # auth secret
    created  = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Push Subscription'

    def __str__(self):
        return f"{self.user} — {self.endpoint[:60]}"

    def as_subscription_info(self):
        return {
            'endpoint': self.endpoint,
            'keys': {
                'p256dh': self.p256dh,
                'auth':   self.auth,
            }
        }

    # ── Envoi ────────────────────────────────────────────────────────────────
    # L'appel HTTP vers le service push (Google, Mozilla, Apple…) prend
    # facilement 200 ms à 2 s par appareil. Il est fait dans un thread de fond
    # pour ne pas faire attendre l'utilisateur qui vient de commenter ou
    # d'envoyer un message. PUSH_ASYNC=False (tests) rend l'envoi synchrone.

    @classmethod
    def _deliver(cls, user_id, payload):
        from django.db import close_old_connections
        close_old_connections()
        try:
            cls._deliver_web(user_id, payload)
            DeviceToken.deliver(user_id, payload)
        finally:
            close_old_connections()

    @classmethod
    def _deliver_web(cls, user_id, payload):
        from django.conf import settings as cfg
        if not cfg.VAPID_PUBLIC_KEY or not cfg.VAPID_PRIVATE_KEY:
            return
        try:
            from pywebpush import webpush
        except ImportError:
            return
        vapid_claims = {'sub': f"mailto:{cfg.VAPID_CLAIMS_EMAIL}"}
        for sub in cls.objects.filter(user_id=user_id):
            try:
                webpush(
                    subscription_info=sub.as_subscription_info(),
                    data=payload,
                    vapid_private_key=cfg.VAPID_PRIVATE_KEY,
                    vapid_claims=vapid_claims,
                    timeout=10,
                )
            except Exception:
                # Abonnement expiré ou invalide → le supprimer
                sub.delete()

    @classmethod
    def _send(cls, user, data):
        import json
        from django.conf import settings as cfg
        from notification import apns, fcm
        if (not (cfg.VAPID_PUBLIC_KEY and cfg.VAPID_PRIVATE_KEY) and not apns.is_configured()
                and not fcm.is_configured()):
            return  # Aucun canal push configuré (ni Web Push, ni application iPhone ou Android)
        user_id = getattr(user, 'pk', user)
        try:
            if not push_allowed(user_id, data):
                return      # catégorie coupée ou conversation en sourdine (préférences du membre)
        except Exception:   # noqa: BLE001 - une préférence illisible ne doit jamais empêcher d'envoyer
            pass
        data = {k: v for k, v in data.items() if k != 'kind'}
        payload = json.dumps(data)
        if getattr(cfg, 'PUSH_ASYNC', True):
            from ZOOT.background import run_in_background
            run_in_background(cls._deliver, user_id, payload)
        else:
            cls._deliver(user_id, payload)

    @classmethod
    def send_notification(cls, user, title, body, url='/', icon='/static/logo/pwa-192.png', kind=None):
        """Envoie une push notification à tous les appareils de l'utilisateur.
        `kind` ('call', 'digest') précise la catégorie quand l'adresse ne suffit pas."""
        data = {'title': title, 'body': body, 'url': url, 'icon': icon}
        if kind:
            data['kind'] = kind
        cls._send(user, data)

    @classmethod
    def send_live_notification(cls, user, host_username, host_image, live_title, room_id):
        """Envoie une push notification 'X est en live' à un utilisateur."""
        cls._send(user, {
            'type':  'live_started',
            'title': f'🔴 {host_username} est en live !',
            'body':  live_title or 'Rejoins maintenant',
            'icon':  host_image or '/static/logo/pwa-192.png',
            'url':   f'/live/{room_id}/',
        })

    @classmethod
    def send_call_notification(cls, callee, caller_name, caller_image, room_id, call_mode='video'):
        """
        Envoie une push notification d'appel entrant.
        Le SW affichera la notification même écran éteint, avec sonnerie système
        et boutons Répondre / Refuser.
        """
        mode_label = 'audio' if call_mode == 'audio' else 'vidéo'
        cls._send(callee, {
            'type':        'incoming_call',
            'title':       f'📞 {caller_name}',
            'body':        f'Appel {mode_label} entrant',
            'icon':        caller_image or '/static/logo/pwa-192.png',
            'url':         f'/chat/?room_id={room_id}&auto_answer=1&call_mode={call_mode}',
            'room_id':     str(room_id),
            'call_mode':   call_mode,
            'caller_name': caller_name,
        })


# ─────────────────────────────────────────────────────────────
# Appareils de l'application (iPhone : jeton APNs)
# ─────────────────────────────────────────────────────────────
class DeviceToken(models.Model):
    """Jeton push d'un appareil où l'application est installée et connectée.

    Créé par la page quand l'application obtient son jeton (static/js/vz-native.js),
    supprimé à la déconnexion ou quand Apple signale qu'il n'est plus valable.
    Les envois passent par PushSubscription._send : le même message part en
    Web Push (navigateurs) et vers ces appareils."""
    IOS = 'ios'
    ANDROID = 'android'
    PLATFORM_CHOICES = [(IOS, 'iPhone'), (ANDROID, 'Android')]

    user     = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='device_tokens')
    token    = models.CharField(max_length=512, unique=True)     # (un jeton Android dépasse 200 caractères)
    platform = models.CharField(max_length=10, choices=PLATFORM_CHOICES, default=IOS)
    sandbox  = models.BooleanField(default=False, help_text="Jeton d'une application lancée depuis Xcode (APNs bac à sable)")
    created  = models.DateTimeField(auto_now_add=True)
    updated  = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Appareil (application)'
        verbose_name_plural = 'Appareils (application)'

    def __str__(self):
        return f"{self.user} — {self.platform} {self.token[:12]}…"

    @classmethod
    def deliver(cls, user_id, payload):
        """Envoie aux appareils de ce membre (iPhone par APNs, Android par FCM) le message
        préparé pour le Web Push (JSON)."""
        import json
        import logging
        from notification import apns, fcm
        if not apns.is_configured() and not fcm.is_configured():
            return 0
        devices = list(cls.objects.filter(user_id=user_id))
        if not devices:
            return 0
        try:
            data = json.loads(payload) if isinstance(payload, (str, bytes)) else dict(payload)
        except ValueError:
            return 0
        sent = 0
        iphones = [d for d in devices if d.platform == cls.IOS]
        androids = [d for d in devices if d.platform == cls.ANDROID]
        if iphones and apns.is_configured():
            try:
                sent += apns.send(iphones, data, badge=cls.badge_for(user_id))
            except Exception:
                logging.getLogger(__name__).exception('[APNs] échec de l\'envoi')
        if androids and fcm.is_configured():
            try:
                sent += fcm.send(androids, data, badge=cls.badge_for(user_id))
            except Exception:
                logging.getLogger(__name__).exception('[FCM] échec de l\'envoi')
        return sent

    @staticmethod
    def badge_for(user_id):
        """Nombre affiché sur l'icône : notifications non lues + conversations non lues."""
        try:
            from django.contrib.auth import get_user_model
            from notification.views import _badge_counts
            counts = _badge_counts(get_user_model()(pk=user_id))
            return int(counts.get('general', 0)) + int(counts.get('chat', 0))
        except Exception:
            return None


# ── Préférences de notification ───────────────────────────────────────────────
class NotificationPrefs(models.Model):
    """Ce que le membre accepte de recevoir sur son téléphone ou son navigateur (notifications
    « push »). Tout est activé par défaut. Les appels et le suivi des commandes, rendez-vous et
    réservations ne se coupent pas : ce sont des messages attendus."""
    CATEGORIES = ('messages', 'activity', 'groups', 'lives', 'digest')
    user     = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                    related_name='notification_prefs')
    messages = models.BooleanField('messages', default=True)
    activity = models.BooleanField('réactions, commentaires, mentions, amis', default=True)
    groups   = models.BooleanField('groupes et pages', default=True)
    lives    = models.BooleanField('directs', default=True)
    digest   = models.BooleanField('résumé du jour', default=True)

    class Meta:
        verbose_name = 'Préférences de notification'
        verbose_name_plural = 'Préférences de notification'

    def __str__(self):
        return f'Préférences de {self.user_id}'


class MutedThread(models.Model):
    """Conversation mise en sourdine : `key` vaut « room:<id> » (à deux) ou « group:<id> »."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='muted_threads')
    key  = models.CharField(max_length=40)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'key'], name='notif_one_mute_per_thread')]
        verbose_name = 'Conversation en sourdine'
        verbose_name_plural = 'Conversations en sourdine'


_THREAD_PATTERNS = None


def push_category(data):
    """(catégorie, conversation) d'une notification push, d'après son type et son adresse.
    Catégorie None : jamais filtrée (appels, commandes, rendez-vous, santé…)."""
    import re
    kind = data.get('kind') or data.get('type')
    if kind in ('call', 'incoming_call'):
        return None, None
    if kind == 'live_started':
        return 'lives', None
    if kind == 'digest':
        return 'digest', None
    url = data.get('url') or ''
    path = re.sub(r'^https?://[^/]+', '', url)
    found = re.search(r'^/chat/groupe/(\d+)/', path)
    if found:
        return 'messages', f'group:{found.group(1)}'
    found = re.search(r'^/chat/.*[?&]room_id=(\d+)', path)
    if found:
        return 'messages', f'room:{found.group(1)}'
    if path.startswith('/chat/rdv') or path.startswith('/chat/rendez-vous'):
        return None, None
    if path.startswith('/chat/'):
        return 'messages', None
    if path.startswith('/groups/'):
        return 'groups', None
    if path.startswith('/live/'):
        return 'lives', None
    if path.startswith(('/feed/', '/stories/', '/account/', '/friend/')):
        return 'activity', None
    return None, None


def push_allowed(user_id, data):
    """Faux si le membre a coupé cette catégorie ou mis cette conversation en sourdine."""
    category, thread = push_category(data)
    if category is None:
        return True
    prefs = NotificationPrefs.objects.filter(user_id=user_id).values(*NotificationPrefs.CATEGORIES).first()
    if prefs and not prefs.get(category, True):
        return False
    if thread and MutedThread.objects.filter(user_id=user_id, key=thread).exists():
        return False
    return True
