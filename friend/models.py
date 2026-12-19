from django.contrib.contenttypes.fields import GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.conf import settings
from django.utils import timezone
from django.db.models.signals import post_save
from django.dispatch import receiver

from chat.utils import find_or_create_private_chat
from notification.models import Notification


class FriendList(models.Model):
	class Meta:
		verbose_name = "Liste d'amis"
		verbose_name_plural = "Listes d'amis"


	user 				= models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="user")
	friends 			= models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="friends") 

	# set up the reverse relation to GenericForeignKey
	notifications		= GenericRelation(Notification)

	def __str__(self):
		return self.user.username

	def add_friend(self, account):
		"""
		Add a new friend.
		"""
		if not account in self.friends.all():
			self.friends.add(account)
			self.save()

			content_type = ContentType.objects.get_for_model(self)

			# Create notification
			# Can create this way if you want. Doesn't matter.
			# Notification(
			# 	target=self.user,
			# 	from_user=account,
			# 	redirect_url=f"/account/{account.pk}/",
			# 	verb=f"You are now friends with {account.username}.",
			# 	content_type=content_type,
			# 	object_id=self.id,
			# ).save()

			self.notifications.create(
				target=self.user,
				from_user=account,
				redirect_url=f"/account/{account.pk}/",
				verb=f"You are now friends with {account.username}.",
				content_type=content_type,
			)
			self.save()

			# Create a private chat (or activate an old one)
			chat = find_or_create_private_chat(self.user, account)
			if not chat.is_active:
				chat.is_active = True
				chat.save()

	def remove_friend(self, account):
		"""
		Remove a friend.
		"""
		if account in self.friends.all():
			self.friends.remove(account)

			# Deactivate the private chat between these two users
			chat = find_or_create_private_chat(self.user, account)
			if chat.is_active:
				chat.is_active = False
				chat.save()

	def unfriend(self, removee):
		"""
		Initiate the action of unfriending someone.
		"""
		remover_friends_list = self # person terminating the friendship

		# Pas amis : ne rien faire. Sans cette garde, les deux notifications
		# « vous n'êtes plus amis » partaient vers n'importe quel compte.
		if not self.friends.filter(pk=removee.pk).exists():
			return False

		# Remove friend from remover friend list
		remover_friends_list.remove_friend(removee)

		# Remove friend from removee friend list
		friends_list, _created = FriendList.objects.get_or_create(user=removee)
		friends_list.remove_friend(remover_friends_list.user)

		content_type = ContentType.objects.get_for_model(self)

		# Create notification for removee
		friends_list.notifications.create(
			target=removee,
			from_user=self.user,
			redirect_url=f"/account/{self.user.pk}/",
			verb=f"You are no longer friends with {self.user.username}.",
			content_type=content_type,
		)

		# Create notification for remover
		self.notifications.create(
			target=self.user,
			from_user=removee,
			redirect_url=f"/account/{removee.pk}/",
			verb=f"You are no longer friends with {removee.username}.",
			content_type=content_type,
		)

	@property
	def get_cname(self):
		"""
		For determining what kind of object is associated with a Notification
		"""
		return "FriendList"

	def is_mutual_friend(self, friend):
		"""
		Is this a friend?
		"""
		return self.friends.filter(pk=friend.pk).exists()



class FriendRequest(models.Model):
	"""
	A friend request consists of two main parts:
		1. SENDER
			- Person sending/initiating the friend request
		2. RECIVER
			- Person receiving the friend friend
	"""

	sender 				= models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="sender")
	receiver 			= models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="receiver")

	is_active			= models.BooleanField(blank=False, null=False, default=True, db_index=True)

	class Meta:
		verbose_name = "Demande d'ami"
		verbose_name_plural = "Demandes d'ami"
		indexes = [models.Index(fields=['receiver', 'is_active'], name='friendreq_receiver_active_idx')]

	timestamp 			= models.DateTimeField(auto_now_add=True)

	notifications		= GenericRelation(Notification)

	def __str__(self):
		return self.sender.username

	def accept(self):
		"""
		Accept a friend request.
		Update both SENDER and RECEIVER friend lists.
		"""
		if not self.is_active:
			return None
		# La demande est marquée « traitée » AVANT toute notification : chaque notification
		# enregistrée part aussitôt en temps réel (notification/signals.py) avec l'état de la
		# demande ; envoyée trop tôt, elle s'affichait « acceptée » avec encore les boutons.
		self.is_active = False
		self.save(update_fields=['is_active'])
		receiver_friend_list, _created = FriendList.objects.get_or_create(user=self.receiver)
		if receiver_friend_list:
			content_type = ContentType.objects.get_for_model(self)

			# Update notification for RECEIVER
			# (.first() : la notification d'origine peut avoir été supprimée)
			receiver_notification = Notification.objects.filter(target=self.receiver, content_type=content_type, object_id=self.id).first()
			if receiver_notification is not None:
				receiver_notification.read = True   # le modèle Notification utilise "read", pas "is_active"
				receiver_notification.redirect_url = f"/account/{self.sender.pk}/"
				receiver_notification.verb = f"You accepted {self.sender.username}'s friend request."
				receiver_notification.timestamp = timezone.now()
				receiver_notification.save()

			receiver_friend_list.add_friend(self.sender)

			sender_friend_list, _created = FriendList.objects.get_or_create(user=self.sender)
			if sender_friend_list:

				# Create notification for SENDER
				self.notifications.create(
					target=self.sender,
					from_user=self.receiver,
					redirect_url=f"/account/{self.receiver.pk}/",
					verb=f"{self.receiver.username} accepted your friend request.",
					content_type=content_type,
				)

				sender_friend_list.add_friend(self.receiver)
			return receiver_notification # we will need this later to update the realtime notifications


	def decline(self):
		"""
		Decline a friend request.
		Is it "declined" by setting the `is_active` field to False
		"""
		self.is_active = False
		self.save()

		content_type = ContentType.objects.get_for_model(self)

		# Update notification for RECEIVER
		notification = Notification.objects.filter(target=self.receiver, content_type=content_type, object_id=self.id).first()
		if notification is not None:
			notification.read = True   # le modèle Notification utilise "read", pas "is_active"
			notification.redirect_url = f"/account/{self.sender.pk}/"
			notification.verb = f"You declined {self.sender}'s friend request."
			notification.from_user = self.sender
			notification.timestamp = timezone.now()
			notification.save()

		# Create notification for SENDER
		self.notifications.create(
			target=self.sender,
			verb=f"{self.receiver.username} declined your friend request.",
			from_user=self.receiver,
			redirect_url=f"/account/{self.receiver.pk}/",
			content_type=content_type,
		)

		return notification


	def cancel(self):
		"""
		Cancel a friend request.
		Is it "cancelled" by setting the `is_active` field to False.
		This is only different with respect to "declining" through the notification that is generated.
		"""
		self.is_active = False
		self.save()

		content_type = ContentType.objects.get_for_model(self)

		# Create notification for SENDER
		self.notifications.create(
			target=self.sender,
			verb=f"You cancelled the friend request to {self.receiver.username}.",
			from_user=self.receiver,
			redirect_url=f"/account/{self.receiver.pk}/",
			content_type=content_type,
		)

		notification = Notification.objects.filter(target=self.receiver, content_type=content_type, object_id=self.id).first()
		if notification is not None:
			notification.verb = f"{self.sender.username} cancelled the friend request sent to you."
			notification.timestamp = timezone.now()
			notification.read = False
			notification.save()

	@property
	def get_cname(self):
		"""
		For determining what kind of object is associated with a Notification
		"""
		return "FriendRequest"


@receiver(post_save, sender=FriendRequest)
def create_notification(sender, instance, created, **kwargs):
	if created:
		# GenericRelation.create() injecte automatiquement content_type et object_id
		# depuis l'instance parente — ne pas passer content_type manuellement ici.
		instance.notifications.create(
			target=instance.receiver,
			from_user=instance.sender,
			redirect_url=f"/account/{instance.sender.pk}/",
			verb=f"{instance.sender.username} sent you a friend request.",
		)













