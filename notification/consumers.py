from django.conf import settings
from notification.utils import extra_general_cts
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.core.paginator import Paginator
from django.core.serializers import serialize
from channels.db import database_sync_to_async
from django.contrib.contenttypes.models import ContentType

import json
from datetime import datetime

from chat.models import UnreadChatRoomMessages
from friend.models import FriendRequest, FriendList
from notification.models import Notification
from notification.utils import LazyNotificationEncoder
from notification.constants import *
from chat.exceptions import ClientError

import logging

# Les traces de débogage passaient par print() : elles étaient émises sur
# stdout en production à chaque message WebSocket (bruit dans les logs
# Railway, identifiants d'utilisateurs inclus) et n'étaient pas filtrables.
# logger.debug() est silencieux par défaut et se règle via LOGGING.
logger = logging.getLogger(__name__)


class NotificationConsumer(AsyncJsonWebsocketConsumer):
	"""
	Passing data to and from header.html. Notifications are displayed as "drop-downs" in the nav bar.
	There is two major categories of notifications:
		1. General Notifications
			1. FriendRequest
			2. FriendList
		1. Chat Notifications
			1. UnreadChatRoomMessages
	"""

	async def connect(self):
		"""
		Called when the websocket is handshaking as part of initial connection.
		Join a personal channel group so server-side code can push messages to this user.
		"""
		logger.debug("NotificationConsumer: connect: " + str(self.scope["user"]))
		user = self.scope["user"]
		# Accept first so the socket is alive even if channel layer (Redis) is unavailable
		await self.accept()
		if user.is_authenticated:
			self.room_group_name = f"user_{user.id}"
			try:
				await self.channel_layer.group_add(self.room_group_name, self.channel_name)
			except Exception as e:
				logger.debug(f"NotificationConsumer: channel_layer.group_add failed (Redis?): {e}")


	async def disconnect(self, code):
		"""
		Called when the WebSocket closes for any reason.
		"""
		logger.debug("NotificationConsumer: disconnect")
		user = self.scope["user"]
		if user.is_authenticated:
			try:
				await self.channel_layer.group_discard(f"user_{user.id}", self.channel_name)
			except Exception as e:
				logger.debug(f"NotificationConsumer: channel_layer.group_discard failed: {e}")
		for group in list(getattr(self, "_post_groups", ())):
			try:
				await self.channel_layer.group_discard(group, self.channel_name)
			except Exception:
				pass

	# ── Commentaires en direct ────────────────────────────────────────────
	async def subscribe_post(self, post_id):
		try:
			post_id = int(post_id)
		except (TypeError, ValueError):
			return
		if not await self._can_view_post(post_id):
			return
		if not hasattr(self, "_post_groups"):
			self._post_groups = set()
		group = f"post_{post_id}"
		if group in self._post_groups:
			return
		try:
			await self.channel_layer.group_add(group, self.channel_name)
			self._post_groups.add(group)
		except Exception as e:
			logger.debug(f"NotificationConsumer: subscribe_post failed: {e}")

	async def unsubscribe_post(self, post_id):
		group = f"post_{post_id}"
		if group not in getattr(self, "_post_groups", ()):
			return
		self._post_groups.discard(group)
		try:
			await self.channel_layer.group_discard(group, self.channel_name)
		except Exception:
			pass

	@database_sync_to_async
	def _can_view_post(self, post_id):
		from django.http import Http404
		from post.visibility import get_visible_post_or_404
		try:
			get_visible_post_or_404(self.scope["user"], post_id)
			return True
		except Http404:
			return False

	async def post_comment(self, event):
		"""Un commentaire vient d'être publié sur un post que l'utilisateur regarde."""
		await self.send_json({
			"general_msg_type": GENERAL_MSG_TYPE_POST_COMMENT,
			"post_id": event["post_id"],
			"comment": event["comment"],
		})


	async def receive_json(self, content):
		"""
		Called when we get a text frame. Channels will JSON-decode the payload
		for us and pass it as the first argument.
		"""
		command = content.get("command", None)
		logger.debug(f"NotificationConsumer: receive_json. Command: {command}")
		try:
			if command == "subscribe_post":
				# Suivre en direct les commentaires d'un post ouvert à l'écran.
				await self.subscribe_post(content.get("post_id"))
			elif command == "unsubscribe_post":
				await self.unsubscribe_post(content.get("post_id"))
			elif command == "get_general_notifications":
				payload = await get_general_notifications(self.scope["user"], content.get("page_number", None))
				if payload == None:
					await self.general_pagination_exhausted()
				else:
					payload = json.loads(payload)
					await self.send_general_notifications_payload(payload['notifications'], payload['new_page_number'])
			elif command == "get_new_general_notifications":
				payload = await get_new_general_notifications(self.scope["user"], content.get("newest_timestamp", None))
				if payload != None:
					payload = json.loads(payload)
					await self.send_new_general_notifications_payload(payload['notifications'])
			elif command == "accept_friend_request":
				notification_id = content['notification_id']
				payload = await accept_friend_request(self.scope['user'], notification_id)
				if payload == None:
					raise ClientError("UNKNOWN_ERROR", "Something went wrong. Try refreshing the browser.")
				else:
					payload = json.loads(payload)
					await self.send_updated_friend_request_notification(payload['notification'])
			elif command == "decline_friend_request":
				notification_id = content['notification_id']
				payload = await decline_friend_request(self.scope['user'], notification_id)
				if payload == None:
					raise ClientError("UNKNOWN_ERROR", "Something went wrong. Try refreshing the browser.")
				else:
					payload = json.loads(payload)
					await self.send_updated_friend_request_notification(payload['notification'])
			elif command == "refresh_general_notifications":
				payload = await refresh_general_notifications(self.scope["user"], content['oldest_timestamp'], content['newest_timestamp'])
				if payload == None:
					raise ClientError("UNKNOWN_ERROR", "Something went wrong. Try refreshing the browser.")
				else:
					payload = json.loads(payload)
					await self.send_general_refreshed_notifications_payload(payload['notifications'])
			elif command == "get_unread_general_notifications_count":
				payload = await get_unread_general_notification_count(self.scope["user"])
				if payload != None:
					payload = json.loads(payload)
					await self.send_unread_general_notification_count(payload['count'])
			elif command == "mark_notifications_read":
				await mark_notifications_read(self.scope["user"])
				# Immediately confirm to the client so the badge resets without waiting for the next poll
				await self.send_unread_general_notification_count(0)
			elif command == "mark_notifications_seen":
				# La cloche vient d'être ouverte : la pastille retombe à zéro, les cartes
				# restent en surbrillance jusqu'au clic.
				await mark_notifications_seen(self.scope["user"])
				await self.send_counts()
			elif command == "mark_notification_read":
				# Une seule notification (clic sur une carte) : on renvoie le nouveau compteur.
				await mark_notification_read(self.scope["user"], content.get("notification_id"))
				await self.send_counts()

			elif command == "get_chat_notifications":
				payload = await get_chat_notifications(self.scope["user"], content.get("page_number", None))
				if payload == None:
					await self.chat_pagination_exhausted()
				else:
					payload = json.loads(payload)
					await self.send_chat_notifications_payload(payload['notifications'], payload['new_page_number'])
		
			elif command == "get_new_chat_notifications":
				payload = await get_new_chat_notifications(self.scope["user"], content.get("newest_timestamp", None))
				if payload != None:
					payload = json.loads(payload)
					await self.send_new_chat_notifications_payload(payload['notifications'])

			elif command == "get_unread_chat_notifications_count":
				try:
					payload = await get_unread_chat_notification_count(self.scope["user"])
					if payload != None:
						payload = json.loads(payload)
						await self.send_unread_chat_notification_count(payload['count'])
				except Exception as e:
					logger.debug("UNREAD CHAT MESSAGE COUNT EXCEPTION: " + str(e))
					pass

				# ── Rejet d'appel depuis n'importe quelle page ─────────────────────
			elif command == "call_reject_global":
				# Le callee (sur n'importe quelle page) rejette l'appel entrant.
				# On forward le signal CALL_REJECT vers le groupe personnel du caller.
				# Seul un correspondant réel peut refuser : il faut une conversation privée
				# entre les deux comptes, sinon n'importe qui pourrait couper un appel.
				try:
					caller_id = int(content.get("caller_id"))
				except (TypeError, ValueError):
					caller_id = None
				if caller_id and await _shares_private_room(self.scope["user"].id, caller_id):
					from chat.constants import MSG_TYPE_CALL_REJECT
					try:
						await self.channel_layer.group_send(
							f"user_{caller_id}",
							{
								"type":     "chat.call",
								"msg_type": MSG_TYPE_CALL_REJECT,
								"user_id":  self.scope["user"].id,
							}
						)
					except Exception as e:
						logger.debug(f"call_reject_global error: {e}")

		except ClientError as e:
			logger.debug("EXCEPTION: receive_json ClientError: " + str(e))
			pass
		except Exception as e:
			# Catch-all: never let a random ValueError / KeyError close the WebSocket
			logger.debug("EXCEPTION: receive_json unhandled: " + str(e))
			pass

	async def display_progress_bar(self, shouldDisplay):
		logger.debug("NotificationConsumer: display_progress_bar: " + str(shouldDisplay))
		await self.send_json(
			{
				"progress_bar": shouldDisplay,
			},
		)

	async def send_general_notifications_payload(self, notifications, new_page_number):
		"""
		Called by receive_json when ready to send a json array of the notifications
		"""
		#print("NotificationConsumer: send_general_notifications_payload")
		await self.send_json(
			{
				"general_msg_type": GENERAL_MSG_TYPE_NOTIFICATIONS_PAYLOAD,
				"notifications": notifications,
				"new_page_number": new_page_number,
			},
		)

	async def send_updated_friend_request_notification(self, notification):
		"""
		After a friend request is accepted or declined, send the updated notification to template
		payload contains 'notification' and 'response':
		1. payload['notification']
		2. payload['response']
		"""
		await self.send_json(
			{
				"general_msg_type": GENERAL_MSG_TYPE_UPDATED_NOTIFICATION,
				"notification": notification,
			},
		)

	async def general_pagination_exhausted(self):
		"""
		Called by receive_json when pagination is exhausted for general notifications
		"""
		#print("General Pagination DONE... No more notifications.")
		await self.send_json(
			{
				"general_msg_type": GENERAL_MSG_TYPE_PAGINATION_EXHAUSTED,
			},
		)

	async def send_general_refreshed_notifications_payload(self, notifications):
		"""
		Called by receive_json when ready to send a json array of the notifications
		"""
		#print("NotificationConsumer: send_general_refreshed_notifications_payload: " + str(notifications))
		await self.send_json(
			{
				"general_msg_type": GENERAL_MSG_TYPE_NOTIFICATIONS_REFRESH_PAYLOAD,
				"notifications": notifications,
			},
		)

	async def send_new_general_notifications_payload(self, notifications):
		"""
		Called by receive_json when ready to send a json array of the notifications
		"""
		await self.send_json(
			{
				"general_msg_type": GENERAL_MSG_TYPE_GET_NEW_GENERAL_NOTIFICATIONS,
				"notifications": notifications,
			},
		)

	async def send_unread_general_notification_count(self, count):
		"""
		Send the number of unread "general" notifications to the template
		"""
		await self.send_json(
			{
				"general_msg_type": GENERAL_MSG_TYPE_GET_UNREAD_NOTIFICATIONS_COUNT,
				"count": count,
			},
		)

	async def send_chat_notifications_payload(self, notifications, new_page_number):
		"""
		Called by receive_json when ready to send a json array of the chat notifications
		"""
		#print("NotificationConsumer: send_chat_notifications_payload")
		await self.send_json(
			{
				"chat_msg_type": CHAT_MSG_TYPE_NOTIFICATIONS_PAYLOAD,
				"notifications": notifications,
				"new_page_number": new_page_number,
			},
		)

	async def send_new_chat_notifications_payload(self, notifications):
		"""
		Called by receive_json when ready to send a json array of the notifications
		"""
		await self.send_json(
			{
				"chat_msg_type": CHAT_MSG_TYPE_GET_NEW_NOTIFICATIONS,
				"notifications": notifications,
			},
		)

	async def chat_pagination_exhausted(self):
		"""
		Called by receive_json when pagination is exhausted for chat notifications
		"""
		logger.debug("Chat Pagination DONE... No more notifications.")
		await self.send_json(
			{
				"chat_msg_type": CHAT_MSG_TYPE_PAGINATION_EXHAUSTED,
			},
		)


	async def send_unread_chat_notification_count(self, count):
		"""
		Send the number of unread "chat" notifications to the template
		"""
		await self.send_json(
			{
				"chat_msg_type": CHAT_MSG_TYPE_GET_UNREAD_NOTIFICATIONS_COUNT,
				"count": count,
			},
		)

	# ── Channel layer event handler ──────────────────────────────────
	async def new_post_notification(self, event):
		"""
		Called by the channel layer when a friend publishes a new post.
		Forwards the data to the WebSocket client.
		"""
		await self.send_json(
			{
				"general_msg_type": GENERAL_MSG_TYPE_NEW_POST_NOTIFICATION,
				"from_username": event["from_username"],
				"from_image":    event["from_image"],
				"post_title":    event["post_title"],
				"post_id":       event["post_id"],
			}
		)

	async def chat_call(self, event):
		"""
		Reçoit un signal WebRTC (offer/answer/ice/reject/end) depuis le channel layer
		et le forward au client via le notificationSocket (présent sur TOUTES les pages).
		Filtre l'écho : ne renvoie pas si l'expéditeur == nous-même.
		"""
		if event.get("user_id") == self.scope["user"].id:
			return   # ne pas s'envoyer à soi-même
		await self.send_json(event)

	async def group_call(self, event):
		"""Un appel vocal vient de commencer dans une conversation de groupe dont on est membre :
		le client affiche le bandeau « Rejoindre » (templates/base.html)."""
		await self.send_json({
			"group_call": True,
			"group_id":   event["group_id"],
			"group_name": event["group_name"],
			"caller":     event["caller"],
			"image":      event.get("image", ""),
			"url":        event["url"],
		})

	async def chat_unread_notif(self, event):
		"""Badge non-lu temps-réel (aussi reçu par le NotificationConsumer)."""
		from chat.constants import MSG_TYPE_UNREAD_NOTIF
		await self.send_json({
			"msg_type":     MSG_TYPE_UNREAD_NOTIF,
			"from_user_id": event["from_user_id"],
			"count":        event["count"],
		})

	async def live_started(self, event):
		"""Un ami a démarré un live — transmettre au client pour afficher le toast."""
		await self.send_json({
			"general_msg_type": GENERAL_MSG_TYPE_LIVE_STARTED,
			"host_username":    event["host_username"],
			"host_image":       event["host_image"],
			"live_title":       event["live_title"],
			"live_url":         event["live_url"],
		})

	async def send_counts(self):
		"""Badges cloche + messages recalculés depuis la base."""
		user = self.scope["user"]
		if not user.is_authenticated:
			return
		try:
			general = json.loads(await get_unread_general_notification_count(user)).get('count', 0)
			await self.send_unread_general_notification_count(general)
			chat = json.loads(await get_unread_chat_notification_count(user)).get('count', 0)
			await self.send_unread_chat_notification_count(chat)
		except Exception as e:
			logger.debug(f"send_counts: {e}")

	async def notif_counts(self, event):
		"""Channel layer : une notification a été lue/supprimée → rafraîchir les badges."""
		await self.send_counts()

	async def post_action_notification(self, event):
		"""Called when someone likes/comments/reposts on this user's post."""
		# 1. Envoyer la notification dans le dropdown (type 3)
		await self.send_json({
			"general_msg_type": GENERAL_MSG_TYPE_GET_NEW_GENERAL_NOTIFICATIONS,
			"notifications": [event["notification"]],
		})
		# 2. Mettre à jour le badge immédiatement (type 4) — sans attendre le poll
		try:
			user = self.scope["user"]
			if user.is_authenticated:
				count_payload = await get_unread_general_notification_count(user)
				if count_payload:
					import json as _json
					parsed = _json.loads(count_payload)
					await self.send_json({
						"general_msg_type": GENERAL_MSG_TYPE_GET_UNREAD_NOTIFICATIONS_COUNT,
						"count": parsed.get("count", 0),
					})
		except Exception:
			pass











@database_sync_to_async
def get_general_notifications(user, page_number):
	"""
	Get General Notifications with Pagination (next page of results).
	This is for appending to the bottom of the notifications list.
	General Notifications are:
	1. FriendRequest
	2. FriendList
	3. Post (like/comment)
	"""
	if user.is_authenticated:
		from post.models import Post as PostModel
		from video.models import LiveRoom
		friend_request_ct = ContentType.objects.get_for_model(FriendRequest)
		friend_list_ct = ContentType.objects.get_for_model(FriendList)
		post_ct = ContentType.objects.get_for_model(PostModel)
		live_ct = ContentType.objects.get_for_model(LiveRoom)
		notifications = Notification.objects.filter(target=user, content_type__in=[friend_request_ct, friend_list_ct, post_ct, live_ct, *extra_general_cts()]).order_by('-timestamp')
		p = Paginator(notifications, DEFAULT_NOTIFICATION_PAGE_SIZE)

		payload = {}
		if notifications.exists():
			if int(page_number) <= p.num_pages:
				s = LazyNotificationEncoder()
				serialized_notifications = s.serialize(p.page(page_number).object_list)
				payload['notifications'] = serialized_notifications
				new_page_number = int(page_number) + 1
				payload['new_page_number'] = new_page_number
		else:
			return None
	else:
		raise ClientError("AUTH_ERROR", "User must be authenticated to get notifications.")

	return json.dumps(payload)


@database_sync_to_async
def accept_friend_request(user, notification_id):
    """
    Accept a friend request
    """
    payload = {}
    if user.is_authenticated:
        try:
            notification = Notification.objects.get(pk=notification_id)
            friend_request = notification.content_object
            # confirm this is the correct user
            # (une demande annulée, refusée ou désactivée par un blocage ne s'accepte plus)
            if (getattr(friend_request, 'receiver', None) == user
                    and getattr(friend_request, 'is_active', False)):
                # accept the request and get the updated notification
                updated_notification = friend_request.accept()
                if updated_notification is None:
                    updated_notification = notification

                # return the notification associated with this FriendRequest
                s = LazyNotificationEncoder()
                payload['notification'] = s.serialize([updated_notification])[0]
                return json.dumps(payload)
        except Notification.DoesNotExist:
            raise ClientError("AUTH_ERROR", "An error occurred with that notification. Try refreshing the browser.")
    return None


@database_sync_to_async
def decline_friend_request(user, notification_id):
	"""
	Decline a friend request
	"""
	payload = {}
	if user.is_authenticated:
		try:
			notification = Notification.objects.get(pk=notification_id)
			friend_request = notification.content_object
			# confirm this is the correct user
			if (getattr(friend_request, 'receiver', None) == user
					and getattr(friend_request, 'is_active', False)):
				# accept the request and get the updated notification
				updated_notification = friend_request.decline() or notification

				# return the notification associated with this FriendRequest
				s = LazyNotificationEncoder()
				payload['notification'] = s.serialize([updated_notification])[0]
				return json.dumps(payload)
		except Notification.DoesNotExist:
			raise ClientError("AUTH_ERROR", "An error occurred with that notification. Try refreshing the browser.")
	return None



@database_sync_to_async
def refresh_general_notifications(user, oldest_timestamp, newest_timestamp):
	"""
	Retrieve the general notifications newer than the oldest one on the screen and younger than the newest one the screen.
	The result will be: Notifications currently visible will be updated
	"""
	payload = {}
	if user.is_authenticated:
		if not oldest_timestamp or not newest_timestamp:
			payload['notifications'] = []
			return json.dumps(payload)
		oldest_ts = oldest_timestamp[0:oldest_timestamp.find("+")] # remove timezone because who cares
		oldest_ts = datetime.strptime(oldest_ts, '%Y-%m-%d %H:%M:%S.%f')
		newest_ts = newest_timestamp[0:newest_timestamp.find("+")] # remove timezone because who cares
		newest_ts = datetime.strptime(newest_ts, '%Y-%m-%d %H:%M:%S.%f')
		from post.models import Post as PostModel
		from video.models import LiveRoom
		friend_request_ct = ContentType.objects.get_for_model(FriendRequest)
		friend_list_ct = ContentType.objects.get_for_model(FriendList)
		post_ct = ContentType.objects.get_for_model(PostModel)
		live_ct = ContentType.objects.get_for_model(LiveRoom)
		notifications = Notification.objects.filter(target=user, content_type__in=[friend_request_ct, friend_list_ct, post_ct, live_ct, *extra_general_cts()], timestamp__gte=oldest_ts, timestamp__lte=newest_ts).order_by('-timestamp')

		s = LazyNotificationEncoder()
		payload['notifications'] = s.serialize(notifications)
	else:
		raise ClientError("AUTH_ERROR", "User must be authenticated to get notifications.")

	return json.dumps(payload) 


@database_sync_to_async
def get_new_general_notifications(user, newest_timestamp):
	"""
	Retrieve any notifications newer than the newest_timestatmp on the screen.
	"""
	payload = {}
	if user.is_authenticated:
		if not newest_timestamp:
			return None
		timestamp = newest_timestamp[0:newest_timestamp.find("+")] # remove timezone because who cares
		timestamp = datetime.strptime(timestamp, '%Y-%m-%d %H:%M:%S.%f')
		from post.models import Post as PostModel
		from video.models import LiveRoom
		friend_request_ct = ContentType.objects.get_for_model(FriendRequest)
		friend_list_ct = ContentType.objects.get_for_model(FriendList)
		post_ct = ContentType.objects.get_for_model(PostModel)
		live_ct = ContentType.objects.get_for_model(LiveRoom)
		notifications = Notification.objects.filter(target=user, content_type__in=[friend_request_ct, friend_list_ct, post_ct, live_ct, *extra_general_cts()], timestamp__gt=timestamp, read=False).order_by('-timestamp')
		s = LazyNotificationEncoder()
		payload['notifications'] = s.serialize(notifications)
	else:
		raise ClientError("AUTH_ERROR", "User must be authenticated to get notifications.")

	return json.dumps(payload) 



@database_sync_to_async
def get_unread_general_notification_count(user):
	payload = {}
	if user.is_authenticated:
		from post.models import Post as PostModel
		from video.models import LiveRoom
		friend_request_ct = ContentType.objects.get_for_model(FriendRequest)
		friend_list_ct = ContentType.objects.get_for_model(FriendList)
		post_ct = ContentType.objects.get_for_model(PostModel)
		live_ct = ContentType.objects.get_for_model(LiveRoom)
		# Un seul COUNT SQL au lieu d'une boucle Python sur tous les objets
		unread_count = Notification.objects.filter(
			target=user,
			content_type__in=[friend_request_ct, friend_list_ct, post_ct, live_ct, *extra_general_cts()],
			read=False, seen=False,
		).count()
		payload['count'] = unread_count
		return json.dumps(payload)
	else:
		raise ClientError("AUTH_ERROR", "User must be authenticated to get notifications.")
	return None



@database_sync_to_async
def mark_notifications_seen(user):
	"""La cloche a été ouverte : plus rien à signaler dans la pastille."""
	if user.is_authenticated:
		from notification.utils import mark_general_seen
		mark_general_seen(user)
	return


@database_sync_to_async
def mark_notification_read(user, notification_id):
	"""Marque une seule notification comme lue (clic sur sa carte)."""
	if user.is_authenticated and notification_id:
		try:
			Notification.objects.filter(pk=int(notification_id), target=user, read=False).update(read=True)
		except (TypeError, ValueError):
			pass
	return


@database_sync_to_async
def mark_notifications_read(user):
	"""
	marks a notification as "read"
	"""
	if user.is_authenticated:
		# Un seul UPDATE au lieu d'un save() par notification
		Notification.objects.filter(target=user, read=False).update(read=True)
	return



@database_sync_to_async
def get_chat_notifications(user, page_number):
	"""
	Get Chat Notifications with Pagination (next page of results).
	This is for appending to the bottom of the notifications list.
	Chat Notifications are:
	1. UnreadChatRoomMessages
	"""
	if user.is_authenticated:
		chatmessage_ct = ContentType.objects.get_for_model(UnreadChatRoomMessages)
		notifications = Notification.objects.filter(target=user, content_type=chatmessage_ct).order_by('-timestamp')
		p = Paginator(notifications, DEFAULT_NOTIFICATION_PAGE_SIZE)

		# sleep 1s for testing
		# sleep(1)  
		logger.debug("PAGES: " + str(p.num_pages))
		payload = {}
		if notifications.exists():
			if int(page_number) <= p.num_pages:
				s = LazyNotificationEncoder()
				serialized_notifications = s.serialize(p.page(page_number).object_list)
				payload['notifications'] = serialized_notifications
				new_page_number = int(page_number) + 1
				payload['new_page_number'] = new_page_number
				return json.dumps(payload)
		else:
			return None
	else:
		raise ClientError("AUTH_ERROR", "User must be authenticated to get notifications.")
	return None
	


@database_sync_to_async
def get_new_chat_notifications(user, newest_timestatmp):
	"""
	Retrieve any notifications newer than the newest_timestatmp on the screen.
	"""
	payload = {}
	if user.is_authenticated:
		if not newest_timestatmp:
			return None
		timestamp = newest_timestatmp[0:newest_timestatmp.find("+")] # remove timezone because who cares
		timestamp = datetime.strptime(timestamp, '%Y-%m-%d %H:%M:%S.%f')
		chatmessage_ct = ContentType.objects.get_for_model(UnreadChatRoomMessages)
		notifications = Notification.objects.filter(target=user, content_type__in=[chatmessage_ct], timestamp__gt=timestamp).order_by('-timestamp')
		s = LazyNotificationEncoder()
		payload['notifications'] = s.serialize(notifications)
		return json.dumps(payload) 
	else:
		raise ClientError("AUTH_ERROR", "User must be authenticated to get notifications.")

	return None



@database_sync_to_async
def get_unread_chat_notification_count(user):
    payload = {}
    if user.is_authenticated:
        chatmessage_ct = ContentType.objects.get_for_model(UnreadChatRoomMessages)
        # COUNT SQL direct — pas de len() / all() qui charge tous les objets
        unread_count = Notification.objects.filter(
            target=user,
            content_type__in=[chatmessage_ct],
        ).count()
        # (+ les conversations de groupe qui ont du nouveau)
        from chat.group_models import unread_group_count
        unread_count += unread_group_count(user)
        payload['count'] = unread_count
        return json.dumps(payload)
    else:
        raise ClientError("AUTH_ERROR", "User must be authenticated to get notifications.")
    return None


@database_sync_to_async
def _shares_private_room(user_id, other_id):
	from django.db.models import Q
	from chat.models import PrivateChatRoom
	return PrivateChatRoom.objects.filter(
		Q(user1_id=user_id, user2_id=other_id) | Q(user1_id=other_id, user2_id=user_id)).exists()
