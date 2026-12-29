from django.core.serializers.python import Serializer
from django.contrib.humanize.templatetags.humanize import naturaltime
from .verbs import localize_verb


def _safe_img_url(user):
	"""Return user profile image URL, or '' if missing/unset."""
	if not user:
		return ''
	try:
		return str(user.profile_image.url)
	except (ValueError, AttributeError):
		return ''


class LazyNotificationEncoder(Serializer):
	"""
	Serialize a Notification into JSON.
	There are 4 types
		1. FriendRequest
		2. FriendList
		3. UnreadChatRoomMessage
		4. Post (like/comment/repost)
	"""
	def get_dump_object(self, obj):
		dump_object = {}
		# Guard: if the linked object was deleted, content_object is None.
		# Skip gracefully to avoid crashing the entire serialization batch.
		try:
			ctype = obj.get_content_object_type()
		except Exception:
			return dump_object  # Return empty dict; filtered out downstream.
		if ctype == "FriendRequest":
			try:
				is_active = str(obj.content_object.is_active)
			except Exception:
				is_active = 'False'
			dump_object.update({'notification_type': ctype})
			dump_object.update({'notification_id': str(obj.pk)})
			dump_object.update({'verb': localize_verb(obj.verb)})
			dump_object.update({'is_active': is_active})
			dump_object.update({'is_read': str(obj.read)})
			dump_object.update({'natural_timestamp': str(naturaltime(obj.timestamp))})
			dump_object.update({'timestamp': str(obj.timestamp)})
			dump_object.update({
				'actions': {
					'redirect_url': str(obj.redirect_url) if obj.redirect_url else '/',
				},
				"from": {
					"image_url": _safe_img_url(obj.from_user)
				}
			})
		if ctype == "FriendList":
			dump_object.update({'notification_type': ctype})
			dump_object.update({'notification_id': str(obj.pk)})
			dump_object.update({'verb': localize_verb(obj.verb)})
			dump_object.update({'natural_timestamp': str(naturaltime(obj.timestamp))})
			dump_object.update({'is_read': str(obj.read)})
			dump_object.update({'timestamp': str(obj.timestamp)})
			dump_object.update({
				'actions': {
					'redirect_url': str(obj.redirect_url) if obj.redirect_url else '/',
				},
				"from": {
					"image_url": _safe_img_url(obj.from_user)
				}
			})
		if ctype == "UnreadChatRoomMessages":
			dump_object.update({'notification_type': ctype})
			dump_object.update({'notification_id': str(obj.pk)})
			dump_object.update({'verb': localize_verb(obj.verb)})
			dump_object.update({'natural_timestamp': str(naturaltime(obj.timestamp))})
			dump_object.update({'timestamp': str(obj.timestamp)})
			try:
				other = obj.content_object.get_other_user
				from_img = str(other.profile_image.url)
				from_title = str(other.username)
			except Exception:
				from_img = ''
				from_title = ''
			dump_object.update({
				'actions': {
					'redirect_url': str(obj.redirect_url) if obj.redirect_url else '/',
				},
				"from": {
					"title": from_title,
					"image_url": from_img,
				}
			})
		if ctype == "Post":
			dump_object.update({'notification_type': 'Post'})
			dump_object.update({'notification_id': str(obj.pk)})
			dump_object.update({'verb': localize_verb(obj.verb)})
			dump_object.update({'natural_timestamp': str(naturaltime(obj.timestamp))})
			dump_object.update({'timestamp': str(obj.timestamp)})
			dump_object.update({'is_read': str(obj.read)})
			dump_object.update({
				'actions': {
					'redirect_url': str(obj.redirect_url) if obj.redirect_url else '/',
				},
				"from": {
					"image_url": _safe_img_url(obj.from_user),
				}
			})

		if ctype in ("Order", "Restaurant", "Meetup", "Follow", "Group"):
			# Resto Vazimba : commande (statut, nouvelle commande) ou restaurant (rattachement livreur)
			dump_object.update({'notification_type': 'Post'})   # rendu générique (verbe + lien) côté JS
			dump_object.update({'notification_id': str(obj.pk)})
			dump_object.update({'verb': localize_verb(obj.verb)})
			dump_object.update({'natural_timestamp': str(naturaltime(obj.timestamp))})
			dump_object.update({'timestamp': str(obj.timestamp)})
			dump_object.update({'is_read': str(obj.read)})
			dump_object.update({
				'actions': {
					'redirect_url': str(obj.redirect_url) if obj.redirect_url else '/resto/',
				},
				"from": {
					# Une page parle en son nom : sa photo, pas celle de son créateur
					"image_url": (ctype == "Group" and getattr(obj.content_object, 'avatar_url', '')) or _safe_img_url(obj.from_user),
				}
			})

		if ctype == "Live":
			dump_object.update({'notification_type': 'Live'})
			dump_object.update({'notification_id': str(obj.pk)})
			dump_object.update({'verb': localize_verb(obj.verb)})
			dump_object.update({'natural_timestamp': str(naturaltime(obj.timestamp))})
			dump_object.update({'timestamp': str(obj.timestamp)})
			dump_object.update({'is_read': str(obj.read)})
			dump_object.update({
				'actions': {
					'redirect_url': str(obj.redirect_url) if obj.redirect_url else '/live/',
				},
				"from": {
					"image_url": _safe_img_url(obj.from_user),
				}
			})

		return dump_object

def extra_general_cts():
	"""Types de contenu supplémentaires de la cloche (rendu générique : verbe + lien) :
	les rendez-vous du chat, les abonnements, les commandes et validations de boutique."""
	from django.contrib.contenttypes.models import ContentType
	from boutique.models import Order, Shop
	from chat.models import Meetup
	from group.models import Group
	from post.models import Follow
	return [ContentType.objects.get_for_model(m) for m in (Meetup, Follow, Order, Shop, Group)]


def mark_general_seen(user):
	"""Marque « vues » les notifications de la cloche (pas celles des messages) : la pastille
	retombe à zéro sans que les cartes perdent leur surbrillance « non lu »."""
	from chat.models import UnreadChatRoomMessages
	from django.contrib.contenttypes.models import ContentType
	from notification.models import Notification
	chat_ct = ContentType.objects.get_for_model(UnreadChatRoomMessages)
	return Notification.objects.filter(target=user, seen=False).exclude(content_type=chat_ct).update(seen=True)
