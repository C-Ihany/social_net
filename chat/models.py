from django.conf import settings
from django.db import models
from django.utils import timezone
from django.contrib.contenttypes.fields import GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver
from django.urls import reverse

from notification.models import Notification
from ZOOT.storage import private_storage

class PrivateChatRoom(models.Model):
	"""
	A private room for people to chat in.
	"""
	class Meta:
		verbose_name = 'Conversation privée'
		verbose_name_plural = 'Conversations privées'

	user1               = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="user1")
	user2               = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="user2")

	# Users who are currently connected to the socket (Used to keep track of unread messages)
	connected_users     = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="connected_users")

	is_active 			= models.BooleanField(default=False)

	# Conversation secrète : les nouveaux messages et fichiers y sont chiffrés de bout en bout
	# dans les navigateurs (static/js/e2ee/vz-e2ee.mjs). Le serveur ne peut plus les lire.
	encrypted           = models.BooleanField(default=False)
	# Qui a activé ou coupé la conversation secrète en dernier, et quand : l'autre personne le voit
	# en ouvrant la conversation, même si elle n'était pas là au moment du changement.
	secret_changed_by   = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
	secret_changed_at   = models.DateTimeField(null=True, blank=True)

	def connect_user(self, user):
		"""
		return true if user is added to the connected_users list
		"""
		is_user_added = False
		if not user in self.connected_users.all():
			self.connected_users.add(user)
			is_user_added = True
		return is_user_added 


	def disconnect_user(self, user):
		"""
		return true if user is removed from connected_users list
		"""
		is_user_removed = False
		if user in self.connected_users.all():
			self.connected_users.remove(user)
			is_user_removed = True
		return is_user_removed

	@property
	def group_name(self):
		"""
		Returns the Channels Group name that sockets should subscribe to to get sent
		messages as they are generated.
		"""
		return f"PrivateChatRoom-{self.id}"


class RoomChatMessageManager(models.Manager):
	def by_room(self, room):
		# Auteur, message cité et réactions chargés avec la page : l'encodeur
		# faisait ~3 requêtes par message à chaque ouverture d'une conversation.
		from django.db.models import Prefetch
		qs = (RoomChatMessage.objects.filter(room=room)
			.select_related('user', 'reply_to', 'reply_to__user')
			.prefetch_related(Prefetch('reactions', queryset=MessageReaction.objects.select_related('user')))
			.order_by("-timestamp"))
		return qs

class RoomChatMessage(models.Model):
	"""
	Chat message created by a user inside a Room.
	Can be a text message, a file attachment, or both.
	"""
	user      = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
	room      = models.ForeignKey(PrivateChatRoom, on_delete=models.CASCADE)
	timestamp = models.DateTimeField(auto_now_add=True)
	content   = models.TextField(unique=False, blank=True, default='')

	# ── File attachment ──────────────────────────────────────────────────────
	# (dans le seau PRIVÉ quand il est configuré : voir ZOOT/storage.py ; on n'y accède que par
	#  file_link, jamais par file.url, qui serait un lien direct)
	file      = models.FileField(upload_to='chat_files/', blank=True, null=True, storage=private_storage)
	# 'image' | 'video' | 'document' | '' (text-only)
	file_type = models.CharField(max_length=20, blank=True, default='')

	# Chiffré de bout en bout : `content` est alors le texte chiffré (Megolm), et le fichier
	# éventuel est chiffré lui aussi (sa clé est DANS le texte chiffré).
	encrypted = models.BooleanField(default=False)

	# ── Reply (citation) ─────────────────────────────────────────────────────
	reply_to  = models.ForeignKey(
		'self', on_delete=models.SET_NULL, null=True, blank=True,
		related_name='replies'
	)

	# « Supprimer pour tout le monde » : la ligne reste (la bulle devient « Message supprimé »
	# chez les deux personnes), mais le texte est vidé et le fichier retiré du stockage.
	deleted_at = models.DateTimeField(null=True, blank=True)
	# Texte corrigé par son auteur (dans les 24 h) : la bulle porte « modifié »
	edited_at  = models.DateTimeField(null=True, blank=True)
	EDIT_HOURS = 24

	objects = RoomChatMessageManager()

	class Meta:
		verbose_name = 'Message privé'
		verbose_name_plural = 'Messages privés'
		indexes = [models.Index(fields=['room', 'timestamp'], name='chatmsg_room_time_idx')]

	def __str__(self):
		if self.deleted_at:
			return '[supprimé]'
		if self.file:
			return f'[{self.file_type or "file"}] {self.file.name}'
		return self.content[:80]

	@property
	def is_deleted(self):
		return self.deleted_at is not None

	@property
	def preview(self):
		"""Le texte à montrer hors de la conversation (aperçu, notification, citation)."""
		from chat.constants import DELETED_PREVIEW, SECRET_FILE_PREVIEW, SECRET_PREVIEW
		if self.deleted_at:
			return DELETED_PREVIEW
		if self.encrypted:
			return SECRET_FILE_PREVIEW if self.file else SECRET_PREVIEW
		return self.content

	def delete_for_everyone(self):
		"""Supprime le message pour les deux personnes : texte vidé (clair ou chiffré), fichier
		retiré du stockage, réactions effacées. Renvoie False s'il l'était déjà."""
		if self.deleted_at:
			return False
		if self.file:
			name, storage = self.file.name, self.file.storage
			try:
				storage.delete(name)
				# (ancien fichier pas encore déplacé dans le seau privé : il est dans le seau public,
				#  voir chat.views.chat_file)
				from django.core.files.storage import default_storage
				if storage is not default_storage and default_storage.exists(name):
					default_storage.delete(name)
			except Exception:
				import logging
				logging.getLogger(__name__).exception('delete_for_everyone : fichier %s', name)
		self.content = ''
		self.file = None
		self.file_type = ''
		self.deleted_at = timezone.now()
		self.save(update_fields=['content', 'file', 'file_type', 'deleted_at'])
		self.reactions.all().delete()
		return True

	@property
	def file_link(self):
		"""L'adresse à donner au navigateur pour ce fichier : une page de Vazimba qui vérifie
		que la personne est dans la conversation avant de le montrer (chat.views.chat_file)."""
		return reverse('chat:file', args=[self.pk]) if self.file else ''


class MessageReaction(models.Model):
	"""
	Réaction emoji sur un message de chat.
	Un seul emoji par utilisateur par message (style WhatsApp).
	"""
	message = models.ForeignKey(
		RoomChatMessage, on_delete=models.CASCADE, related_name='reactions'
	)
	user  = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
	emoji = models.CharField(max_length=10)

	class Meta:
		unique_together = ('message', 'user')

	def __str__(self):
		return f'{self.emoji} par {self.user.username} sur msg {self.message_id}'



PREVIEW_MAX = 250   # (Notification.verb fait 255 caractères)


class UnreadChatRoomMessages(models.Model):
	"""
	Keep track of the number of unread messages by a specific user in a specific private chat.
	When the user connects the chat room, the messages will be considered "read" and 'count' will be set to 0.
	"""
	class Meta:
		verbose_name = 'Compteur de messages non lus'
		verbose_name_plural = 'Compteurs de messages non lus'

	room                = models.ForeignKey(PrivateChatRoom, on_delete=models.CASCADE, related_name="room")

	user                = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

	count               = models.IntegerField(default=0)

	most_recent_message = models.CharField(max_length=500, blank=True, null=True)

	# last time msgs were read by the user
	reset_timestamp     = models.DateTimeField()

	# Accusé de lecture : `user` a lu la conversation jusqu'à cette date. Un message de l'autre
	# personne envoyé avant porte la double coche chez elle. (Écrit par mark_room_read, avec
	# .update() : les signaux de la cloche ci-dessous ne sont pas concernés.)
	last_read_at        = models.DateTimeField(null=True, blank=True)

	notifications       = GenericRelation(Notification)


	def __str__(self):
		return f"Messages that {str(self.user.username)} has not read yet."

	def save(self, *args, **kwargs):
		if not self.id: # if just created, add a timestamp. Otherwise do not automatically change it ever.
			self.reset_timestamp = timezone.now()
		# L'aperçu est recopié dans Notification.verb (255 caractères) : un long message levait une
		# erreur sur PostgreSQL et n'était jamais diffusé.
		if self.most_recent_message:
			self.most_recent_message = self.most_recent_message[:PREVIEW_MAX]
		return super(UnreadChatRoomMessages, self).save(*args, **kwargs)

	@property
	def get_cname(self):
		"""
		For determining what kind of object is associated with a Notification
		"""
		return "UnreadChatRoomMessages"

	@property
	def get_other_user(self):
		"""
		Get the other user in the chat room
		"""
		if self.user == self.room.user1:
			return self.room.user2
		else:
			return self.room.user1


@receiver(post_save, sender=PrivateChatRoom)
def create_unread_chatroom_messages_obj(sender, instance, created, **kwargs):
	if created:
		unread_msgs1 = UnreadChatRoomMessages(room=instance, user=instance.user1)
		unread_msgs1.save()

		unread_msgs2 = UnreadChatRoomMessages(room=instance, user=instance.user2)
		unread_msgs2.save()



@receiver(pre_save, sender=UnreadChatRoomMessages)
def _stash_previous_count(sender, instance, **kwargs):
	"""Mémorise le compteur en base avant écriture (lu par le post_save ci-dessous)."""
	instance._prev_count = None
	if instance.id is not None:
		instance._prev_count = (UnreadChatRoomMessages.objects
			.filter(id=instance.id).values_list('count', flat=True).first())


@receiver(post_save, sender=UnreadChatRoomMessages)
def sync_unread_notification(sender, instance, created, **kwargs):
	"""
	Tient la notification « message non lu » de la cloche en phase avec le compteur :
	- compteur à zéro (conversation ouverte) → plus aucune notification, doublons compris ;
	- compteur qui monte → notification créée ou rafraîchie (texte, date).
	En post_save, la ligne est déjà écrite : la diffusion temps réel
	(notification/signals.py) lit donc le bon compteur.
	"""
	content_type = ContentType.objects.get_for_model(instance)
	existing = Notification.objects.filter(
		target=instance.user, content_type=content_type, object_id=str(instance.id))
	if instance.count == 0:
		if created:
			return
		existing.delete()
		return
	prev = getattr(instance, '_prev_count', None)
	if prev is not None and prev >= instance.count:
		return
	other_user = instance.room.user2 if instance.user_id == instance.room.user1_id else instance.room.user1
	notification = existing.first()
	if notification is not None:
		notification.verb = (instance.most_recent_message or '')[:PREVIEW_MAX]
		notification.timestamp = timezone.now()
		notification.from_user = other_user
		notification.save()
	else:
		instance.notifications.create(
			target=instance.user,
			from_user=other_user,
			redirect_url=reverse('chat:private-chat-room') + f'?room_id={instance.room.id}',
			verb=(instance.most_recent_message or '')[:PREVIEW_MAX],
			content_type=content_type,
		)


@receiver(post_save, sender=RoomChatMessage)
def activate_room_on_first_message(sender, instance, created, **kwargs):
	"""Une conversation apparaît dans la liste des deux personnes dès son premier message.
	Avant, seule l'amitié l'activait : une conversation avec un non-ami (contact Bazar, profil)
	n'était jamais listée."""
	if created:
		PrivateChatRoom.objects.filter(pk=instance.room_id, is_active=False).update(is_active=True)


def reset_unread(room, user):
	"""
	Remet à zéro les non-lus de `user` dans `room` (ouverture de la conversation).
	Le signal ci-dessus supprime alors la notification de la cloche « Messages ».
	"""
	unread, _ = UnreadChatRoomMessages.objects.get_or_create(room=room, user_id=user.id)
	if unread.count != 0 or unread.notifications.exists():
		unread.count = 0
		unread.save()
	return unread


def mark_room_read(room, user):
	"""
	Accusé de lecture : `user` a la conversation sous les yeux. Enregistre « lu jusqu'à maintenant »
	et renvoie cette date, ou None s'il n'y avait rien de nouveau à lire (rien à annoncer à l'autre).
	"""
	unread, _ = UnreadChatRoomMessages.objects.get_or_create(room=room, user_id=user.id)
	incoming = RoomChatMessage.objects.filter(room=room).exclude(user_id=user.id)
	if unread.last_read_at is not None:
		incoming = incoming.filter(timestamp__gt=unread.last_read_at)
	if not incoming.exists():
		return None
	now = timezone.now()
	UnreadChatRoomMessages.objects.filter(pk=unread.pk).update(last_read_at=now)
	return now


def peer_read_at(room, user):
	"""Jusqu'à quand l'AUTRE personne de la conversation a lu (None : jamais)."""
	return (UnreadChatRoomMessages.objects.filter(room=room).exclude(user_id=user.id)
		.values_list('last_read_at', flat=True).first())


# ── Rendez-vous entre deux personnes d'une conversation ──────────────────────
class Meetup(models.Model):
	"""Un lieu et une heure convenus dans une conversation privée. L'un propose, l'autre
	accepte (ou propose autre chose). Une fois accepté, chacun peut partager sa position
	le temps du trajet : l'autre voit la distance qui reste et reçoit les étapes."""
	PROPOSED, ACCEPTED, DECLINED, CANCELLED = 'proposed', 'accepted', 'declined', 'cancelled'
	STATUS_CHOICES = [(PROPOSED, 'Proposé'), (ACCEPTED, 'Accepté'), (DECLINED, 'Refusé'), (CANCELLED, 'Annulé')]
	# Le partage de position n'est possible qu'autour de l'heure convenue.
	WINDOW_BEFORE = timezone.timedelta(hours=3)
	WINDOW_AFTER = timezone.timedelta(hours=3)

	room        = models.ForeignKey(PrivateChatRoom, on_delete=models.CASCADE, related_name='meetups')
	creator     = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='meetups_created')
	# La dernière personne à avoir proposé (ou modifié) : c'est à l'autre d'accepter.
	proposed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='meetups_proposed')
	place       = models.CharField(max_length=120)
	lat         = models.FloatField()
	lng         = models.FloatField()
	when        = models.DateTimeField(db_index=True)
	status      = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PROPOSED)
	created_at  = models.DateTimeField(auto_now_add=True)
	updated_at  = models.DateTimeField(auto_now=True)

	class Meta:
		ordering = ['when']

	def __str__(self):
		return f'{self.place} — {self.when:%Y-%m-%d %H:%M} ({self.status})'

	def get_absolute_url(self):
		return reverse('chat:rdv-detail', args=[self.pk])

	@property
	def get_cname(self):
		return 'Meetup'      # (type de notification : voir notification/utils.py)

	def has_member(self, user):
		return user.pk in (self.room.user1_id, self.room.user2_id)

	def other(self, user):
		return self.room.user2 if self.room.user1_id == user.pk else self.room.user1

	@property
	def is_live(self):
		"""Accepté, et dans la fenêtre où les positions peuvent être partagées."""
		now = timezone.now()
		return self.status == self.ACCEPTED and self.when - self.WINDOW_BEFORE <= now <= self.when + self.WINDOW_AFTER

	@property
	def is_past(self):
		return timezone.now() > self.when + self.WINDOW_AFTER


class MeetupPosition(models.Model):
	"""Où en est une des deux personnes sur le chemin du rendez-vous. La position n'est
	gardée que pendant le partage : elle est effacée à l'arrêt, à l'arrivée et à la fin."""
	NONE, STARTED, NEAR, CLOSE, ARRIVED = 0, 1, 2, 3, 4
	NEAR_M, CLOSE_M, ARRIVED_M = 1000, 200, 50

	meetup     = models.ForeignKey(Meetup, on_delete=models.CASCADE, related_name='positions')
	user       = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
	lat        = models.FloatField(null=True, blank=True)
	lng        = models.FloatField(null=True, blank=True)
	distance_m = models.PositiveIntegerField(null=True, blank=True)
	sharing    = models.BooleanField(default=False)
	milestone  = models.PositiveSmallIntegerField(default=NONE)
	arrived_at = models.DateTimeField(null=True, blank=True)
	updated_at = models.DateTimeField(auto_now=True)

	class Meta:
		constraints = [models.UniqueConstraint(fields=['meetup', 'user'], name='meetup_position_unique')]

	def clear(self):
		self.lat = self.lng = None
		self.sharing = False


# Conversations de groupe (modèles dans chat/group_models.py)
from chat.group_models import GroupChat, GroupChatMember, GroupChatMessage, GroupCallParticipant  # noqa: E402,F401
