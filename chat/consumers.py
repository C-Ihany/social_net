from channels.generic.websocket import AsyncJsonWebsocketConsumer
from channels.db import database_sync_to_async
from django.core.serializers import serialize
from django.utils import timezone
from django.core.paginator import Paginator

import json
import asyncio

from chat.models import RoomChatMessage, PrivateChatRoom, UnreadChatRoomMessages
# from friend.models import FriendList  # plus nécessaire — messagerie ouverte à tous
from account.utils import LazyAccountEncoder
from chat.utils import calculate_timestamp, LazyRoomChatMessageEncoder
from chat.exceptions import ClientError
from chat.e2ee_check import is_ciphertext, ms
from chat.constants import *   # inclut MSG_TYPE_REACTION
from chat.constants import file_preview
from account.models import Account

import logging

# Les traces de débogage passaient par print() : elles étaient émises sur
# stdout en production à chaque message WebSocket (bruit dans les logs
# Railway, identifiants d'utilisateurs inclus) et n'étaient pas filtrables.
# logger.debug() est silencieux par défaut et se règle via LOGGING.
logger = logging.getLogger(__name__)


class ChatConsumer(AsyncJsonWebsocketConsumer):


	async def connect(self):
		"""
		Called when the websocket is handshaking as part of initial connection.
		"""
		logger.debug("ChatConsumer: connect: " + str(self.scope["user"]))

		# let everyone connect. But limit read/write to authenticated users
		await self.accept()

		# the room_id will define what it means to be "connected". If it is not None, then the user is connected.
		self.room_id = None
		# ID de l'interlocuteur en cours d'appel (pour router les signaux WebRTC)
		self.call_peer_id = None
		# IDs des utilisateurs nous ayant réellement appelés : seuls ces
		# destinataires (plus le peer courant) peuvent être ciblés via
		# `peer_id` dans les signaux d'appel — voir receive_json.
		self.known_call_peers = set()
		# Vrai entre l'envoi de notre offre d'appel et la réponse : si l'on se déconnecte pendant
		# que ça sonne chez l'autre, on le prévient (sinon son écran sonnait sans fin).
		self.call_ringing_out = False

		# Groupe personnel — reçoit les appels entrants même sans room active
		if self.scope["user"].is_authenticated:
			await self.channel_layer.group_add(
				f"user_{self.scope['user'].id}",
				self.channel_name,
			)


	async def receive_json(self, content):
		"""
		Called when we get a text frame. Channels will JSON-decode the payload
		for us and pass it as the first argument.
		"""
		# Messages will have a "command" key we can switch on
		logger.debug("ChatConsumer: receive_json")
		command = content.get("command", None)
		try:
			# connect() accepte tout le monde (cf. commentaire ci-dessus) :
			# le contrôle d'accès se fait donc ici, à chaque commande.
			if not self.scope["user"].is_authenticated:
				raise ClientError(401, "Authentification requise.")
			if command == "join":
				logger.debug("joining room: " + str(content['room']))
				await self.join_room(content["room"])
			elif command == "leave":
				# Leave the room
				await self.leave_room(content["room"])
			elif command == "send":
				if len(content["message"].lstrip()) == 0:
					raise ClientError(422, "Le message est vide.")
				await self.send_room(content["room"], content["message"], content.get("reply_to_id"),
				                     encrypted=bool(content.get("encrypted")))
			elif command == "get_room_chat_messages":
				await self.display_progress_bar(True)
				room = await get_room_or_error(content['room_id'], self.scope["user"])
				payload = await get_room_chat_messages(room, content['page_number'], self.scope["user"])
				if payload != None:
					payload = json.loads(payload)
					await self.send_messages_payload(payload['messages'], payload['new_page_number'])
				else:
					raise ClientError(204, "Les messages n'ont pas pu être chargés.")
				await self.display_progress_bar(False)
			elif command == "get_user_info":
				await self.display_progress_bar(True)
				room = await get_room_or_error(content['room_id'], self.scope["user"])
				payload = get_user_info(room, self.scope["user"])
				if payload != None:
					payload = json.loads(payload)
					await self.send_user_info_payload(payload['user_info'])
				else:
					raise ClientError(204, "Le profil de votre contact n'a pas pu être chargé.")
				await self.display_progress_bar(False)
			elif command == "typing":
				# Broadcast "typing" indicator to everyone else in the room
				if self.room_id:
					try:
						room = await get_room_or_error(self.room_id, self.scope["user"])
						await self.channel_layer.group_send(
							room.group_name,
							{
								"type": "chat.typing",
								"username": self.scope["user"].username,
								"user_id":  self.scope["user"].id,
							}
						)
					except Exception:
						pass
			elif command == "call_offer":
				# ── Offre WebRTC : envoi via le GROUPE PERSONNEL du callee ──
				# Fonctionne même si le callee a une autre conv ouverte
				logger.debug(f"[CALL] call_offer reçu de user_{self.scope['user'].id}, self.room_id={self.room_id}")
				if self.room_id:
					try:
						room      = await get_room_or_error(self.room_id, self.scope["user"])
						other     = await get_other_user(room, self.scope["user"])
						if await is_blocked(room):
							raise ClientError("BLOCKED", BLOCKED_MESSAGE)
						call_mode = content.get("call_mode", "video")
						self.call_peer_id = other.id
						self.call_ringing_out = True
						logger.debug(f"[CALL] envoi vers groupe user_{other.id}")
						await self.channel_layer.group_send(
							f"user_{other.id}",
							{
								"type":          "chat.call",
								"msg_type":      MSG_TYPE_CALL_OFFER,
								"user_id":       self.scope["user"].id,
								"username":      self.scope["user"].username,
								"profile_image": self.scope["user"].profile_image.url if self.scope["user"].profile_image else "",
								"sdp":           content.get("sdp", {}),
								"call_mode":     call_mode,
								"room_id":       str(self.room_id),
							}
						)
						logger.debug(f"[CALL] group_send OK → user_{other.id}")

						# ── Push notification : réveille l'écran même si éteint ──
						# On lance la push en tâche de fond (fire-and-forget) pour
						# ne pas bloquer la signalisation WebRTC.
						caller      = self.scope["user"]
						caller_img  = caller.profile_image.url if caller.profile_image else None
						await send_call_push(other, caller.username, caller_img, self.room_id, call_mode)

					except ClientError:
						raise
					except Exception:
						logger.exception("call_offer")
				else:
					logger.debug(f"[CALL] IGNORÉ: self.room_id est None — le caller n'a pas joint de room")

			elif command in ("call_answer", "call_ice", "call_reject", "call_end"):
				# ── Autres signaux : router vers le groupe personnel du peer ──
				# Le client peut cibler explicitement un peer (ex: refus "occupé"
				# envoyé à un 2e appelant sans perturber l'appel en cours).
				if not self.scope["user"].is_authenticated:
					raise ClientError(401, "Authentification requise.")
				peer_id = None
				explicit_peer = content.get("peer_id")
				if explicit_peer is not None:
					try:
						peer_id = int(explicit_peer)
					except (TypeError, ValueError):
						peer_id = None
				# Un peer explicite n'est accepté que s'il nous a réellement
				# appelés (cas du refus « occupé » adressé à un 2e appelant).
				if peer_id is not None and peer_id not in self.known_call_peers and peer_id != self.call_peer_id:
					peer_id = None
				if not peer_id:
					peer_id = self.call_peer_id
				if not peer_id and self.room_id:
					try:
						room  = await get_room_or_error(self.room_id, self.scope["user"])
						other = await get_other_user(room, self.scope["user"])
						peer_id = other.id
					except Exception:
						pass
				if peer_id:
					_type_map = {
						"call_answer": MSG_TYPE_CALL_ANSWER,
						"call_ice":    MSG_TYPE_CALL_ICE,
						"call_reject": MSG_TYPE_CALL_REJECT,
						"call_end":    MSG_TYPE_CALL_END,
					}
					payload = {
						"type":     "chat.call",
						"msg_type": _type_map[command],
						"user_id":  self.scope["user"].id,
					}
					if command == "call_answer":
						payload["sdp"] = content.get("sdp", {})
					elif command == "call_ice":
						payload["candidate"] = content.get("candidate", {})
					await self.channel_layer.group_send(f"user_{peer_id}", payload)
					# Ne réinitialiser le peer courant QUE si le signal le visait
					# (un refus "occupé" ciblant un 2e appelant ne doit pas
					#  casser le routage de l'appel en cours).
					if command in ("call_reject", "call_end") and peer_id == self.call_peer_id:
						self.call_peer_id = None
						self.call_ringing_out = False
			elif command == "send_file":
				# The file was already saved to DB by the HTTP upload view.
				# We just need to broadcast it to the room group.
				await self.send_file_room(
					content["room"],
					content.get("msg_id"),
					content["file_url"],
					content["file_name"],
					content["file_type"],
				)
			elif command == "react":
				await self.react_message(content.get("msg_id"), content.get("emoji"))
			elif command == "read":
				# Accusé de lecture : la conversation est ouverte ET visible chez cette personne.
				await self.read_room()
			elif command == "delete":
				await self.delete_message(content.get("msg_id"))
			elif command == "edit":
				await self.edit_message(content.get("msg_id"), content.get("message"))
		except ClientError as e:
			await self.handle_client_error(e)
		except Exception:
			logger.exception("ChatConsumer: receive_json (%s)", command)
			await self.send_json({"error": 500, "message": "Une erreur interne s'est produite."})


	async def disconnect(self, code):
		"""
		Called when the WebSocket closes for any reason.
		"""
		# Leave the room
		logger.debug("ChatConsumer: disconnect")
		try:
			if self.room_id != None:
				await self.leave_room(self.room_id)
		except Exception as e:
			logger.debug("EXCEPTION: " + str(e))
			pass
		# Appel lancé, pas encore décroché : l'autre arrête de sonner.
		if getattr(self, 'call_ringing_out', False) and getattr(self, 'call_peer_id', None):
			try:
				await self.channel_layer.group_send(f"user_{self.call_peer_id}", {
					"type": "chat.call", "msg_type": MSG_TYPE_CALL_END, "user_id": self.scope["user"].id,
				})
			except Exception:
				pass
		# Quitter le groupe personnel
		if self.scope["user"].is_authenticated:
			try:
				await self.channel_layer.group_discard(
					f"user_{self.scope['user'].id}",
					self.channel_name,
				)
			except Exception:
				pass


	async def join_room(self, room_id):
		"""
		Called by receive_json when someone sent a join command.
		"""
		# The logged-in user is in our scope thanks to the authentication ASGI middleware (AuthMiddlewareStack)
		logger.debug("ChatConsumer: join_room: " + str(room_id))
		try:
			room = await get_room_or_error(room_id, self.scope["user"])
		except ClientError as e:
			return await self.handle_client_error(e)

		# Add user to "users" list for room
		await connect_user(room, self.scope["user"])

		# Store that we're in the room
		self.room_id = room.id

		await on_user_connected(room, self.scope["user"])

		# Add them to the group so they get room messages
		await self.channel_layer.group_add(
			room.group_name,
			self.channel_name,
		)

		# Instruct their client to finish opening the room
		await self.send_json({
			"join": str(room.id),
			"encrypted": room.encrypted,
			# (qui a activé ou coupé la conversation secrète en dernier : montré à l'autre à l'ouverture)
			**(await secret_change_of(room)),
		})

		if self.scope["user"].is_authenticated:
			# Notify the group that someone joined
			await self.channel_layer.group_send(
				room.group_name,
				{
					"type": "chat.join",
					"room_id": room_id,
					"profile_image": self.scope["user"].profile_image.url,
					"username": self.scope["user"].username,
					"user_id": self.scope["user"].id,
				}
			)

	async def leave_room(self, room_id):
		"""
		Called by receive_json when someone sent a leave command.
		"""
		# The logged-in user is in our scope thanks to the authentication ASGI middleware
		logger.debug("ChatConsumer: leave_room")

		room = await get_room_or_error(room_id, self.scope["user"])

		# Remove user from "connected_users" list
		await disconnect_user(room, self.scope["user"])

		# Notify the group that someone left
		await self.channel_layer.group_send(
			room.group_name,
			{
				"type": "chat.leave",
				"room_id": room_id,
				"profile_image": self.scope["user"].profile_image.url,
				"username": self.scope["user"].username,
				"user_id": self.scope["user"].id,
			}
		)

		# Remove that we're in the room
		self.room_id = None

		# Remove them from the group so they no longer get room messages
		await self.channel_layer.group_discard(
			room.group_name,
			self.channel_name,
		)
		# Instruct their client to finish closing the room
		await self.send_json({
			"leave": str(room.id),
		})


	async def send_room(self, room_id, message, reply_to_id=None, encrypted=False):
		"""
		Called by receive_json when someone sends a message to a room.
		"""
		logger.debug("ChatConsumer: send_room")
		# Check they are in this room
		if self.room_id != None:
			if str(room_id) != str(self.room_id):
				logger.debug("CLIENT ERRROR 1")
				raise ClientError("ROOM_ACCESS_DENIED", "Accès refusé à cette conversation.")
		else:
			logger.debug("CLIENT ERRROR 2")
			raise ClientError("ROOM_ACCESS_DENIED", "Accès refusé à cette conversation.")

		# Get the room and send to the group about it
		room = await get_room_or_error(room_id, self.scope["user"])
		if await is_blocked(room):
			raise ClientError("BLOCKED", BLOCKED_MESSAGE)

		# Conversation secrète : seuls les messages chiffrés y entrent (et seulement là). Un message
		# en clair y serait lisible par le serveur sans que les deux personnes le sachent.
		if room.encrypted and not encrypted:
			raise ClientError("SECRET_ROOM", "Conversation secrète : ce message n'était pas chiffré, il n'est pas parti.")
		if encrypted and (not room.encrypted or not is_ciphertext(message)):
			raise ClientError("NOT_SECRET_ROOM", "Message chiffré refusé ici.")
		preview = SECRET_PREVIEW if encrypted else message

		# get list of connected_users — must go through database_sync_to_async
		connected_users = await get_connected_users(room)

		# Récupérer les données du message cité (si reply)
		# Le message cité doit appartenir à cette conversation (sinon on l'ignore).
		reply_data = await get_reply_data(reply_to_id, room) if reply_to_id else None
		if reply_data is None:
			reply_to_id = None

		# Execute these functions asynchronously; capture msg_id for avatar lookup
		results = await asyncio.gather(
			append_unread_msg_if_not_connected(room, room.user1, connected_users, preview),
			append_unread_msg_if_not_connected(room, room.user2, connected_users, preview),
			create_room_chat_message(room, self.scope["user"], message, reply_to_id, encrypted),
		)
		msg_obj = results[2]  # RoomChatMessage instance

		await self.channel_layer.group_send(
			room.group_name,
			{
				"type":             "chat.message",
				"profile_image":    self.scope["user"].profile_image.url,
				"username":         self.scope["user"].username,
				"user_id":          self.scope["user"].id,
				"message":          message,
				"msg_id":           msg_obj.id,
				"encrypted":        encrypted,
				"ts":               ms(msg_obj.timestamp),
				"reply_to_id":      reply_data['id']       if reply_data else None,
				"reply_to_username": reply_data['username'] if reply_data else None,
				"reply_to_content": reply_data['content']  if reply_data else None,
			}
		)

		# ── Badge non-lu temps-réel ──────────────────────────────────
		# Si le destinataire n'est pas dans cette room, notifier son groupe
		# personnel pour mettre à jour le badge dans la sidebar en live.
		other = room.user1 if room.user2.id == self.scope["user"].id else room.user2
		if other not in connected_users:
			unread_count = await get_unread_count(room, other)
			await self.channel_layer.group_send(
				f"user_{other.id}",
				{
					"type":         "chat.unread_notif",
					"msg_type":     MSG_TYPE_UNREAD_NOTIF,
					"from_user_id": self.scope["user"].id,
					"count":        unread_count,
					# (de quoi créer la ligne de la conversation chez quelqu'un qui ne l'avait pas encore)
					"from_username": self.scope["user"].username,
					"from_image":    self.scope["user"].profile_image.url if self.scope["user"].profile_image else "",
					"preview":       preview[:60],
				}
			)


	async def send_file_room(self, room_id, msg_id, file_url, file_name, file_type):
		"""
		Broadcast a file attachment to the room group.
		The RoomChatMessage was already created by the HTTP upload view.
		"""
		if self.room_id is None or str(room_id) != str(self.room_id):
			raise ClientError("ROOM_ACCESS_DENIED", "Accès refusé à cette conversation.")

		room = await get_room_or_error(room_id, self.scope["user"])
		if await is_blocked(room):
			raise ClientError("BLOCKED", BLOCKED_MESSAGE)
		# L'adresse du fichier ne vient JAMAIS du navigateur : on la recalcule d'après le message,
		# s'il est bien à cette personne et dans cette conversation. Avant, n'importe quel lien
		# envoyé ici s'affichait chez l'autre comme une pièce jointe.
		found = await file_link_or_none(msg_id, room, self.scope["user"])
		if not found:
			raise ClientError("FILE_ACCESS_DENIED", "Fichier introuvable dans cette conversation")
		file_url, file_msg = found
		if file_msg.encrypted:
			file_name = ''      # (le vrai nom est dans le message chiffré)
		connected_users = await get_connected_users(room)

		# Increment unread count for the other (disconnected) user
		preview = SECRET_FILE_PREVIEW if file_msg.encrypted else file_preview(file_msg.file_type, file_name)
		await asyncio.gather(
			append_unread_msg_if_not_connected(room, room.user1, connected_users, preview),
			append_unread_msg_if_not_connected(room, room.user2, connected_users, preview),
		)

		await self.channel_layer.group_send(
			room.group_name,
			{
				"type":          "chat.file",
				"profile_image": self.scope["user"].profile_image.url,
				"username":      self.scope["user"].username,
				"user_id":       self.scope["user"].id,
				"msg_id":        msg_id,
				"file_url":      file_url,
				"file_name":     file_name,
				"file_type":     file_msg.file_type or file_type,
				"encrypted":     file_msg.encrypted,
				"content":       file_msg.content if file_msg.encrypted else '',
				"ts":            ms(file_msg.timestamp),
			}
		)

		# Badge non-lu temps-réel (même logique que send_room)
		other = room.user1 if room.user2.id == self.scope["user"].id else room.user2
		if other not in connected_users:
			unread_count = await get_unread_count(room, other)
			await self.channel_layer.group_send(
				f"user_{other.id}",
				{
					"type":         "chat.unread_notif",
					"msg_type":     MSG_TYPE_UNREAD_NOTIF,
					"from_user_id": self.scope["user"].id,
					"count":        unread_count,
					# (de quoi créer la ligne de la conversation chez quelqu'un qui ne l'avait pas encore)
					"from_username": self.scope["user"].username,
					"from_image":    self.scope["user"].profile_image.url if self.scope["user"].profile_image else "",
					"preview":       preview[:60],
				}
			)

	async def react_message(self, msg_id, emoji):
		"""Toggle une réaction emoji sur un message, broadcast le résultat."""
		if not self.room_id or not msg_id or not emoji:
			return
		try:
			room = await get_room_or_error(self.room_id, self.scope["user"])
			if await is_blocked(room):
				return
			if not await toggle_reaction(msg_id, room, self.scope["user"], emoji):
				return
			reactions = await get_message_reactions(msg_id)
			await self.channel_layer.group_send(
				room.group_name,
				{
					"type":      "chat.reaction",
					"msg_id":    str(msg_id),
					"reactions": reactions,
				}
			)
		except Exception as e:
			logger.debug(f"react_message error: {e}")

	async def read_room(self):
		"""Enregistre « lu jusqu'à maintenant » et l'annonce à la conversation : l'expéditeur
		voit ses coches passer en double coche. Rien n'est diffusé s'il n'y avait rien à lire."""
		if not self.room_id:
			return
		room = await get_room_or_error(self.room_id, self.scope["user"])
		read_at = await mark_read(room, self.scope["user"])
		if read_at is None:
			return
		await self.channel_layer.group_send(
			room.group_name,
			{
				"type":    "chat.read",
				"user_id": self.scope["user"].id,
				"ts":      ms(read_at),
			}
		)

	async def edit_message(self, msg_id, text):
		"""Corriger son propre message : texte en clair seulement, dans les 24 h."""
		if not self.room_id:
			raise ClientError("ROOM_ACCESS_DENIED", "Accès refusé à cette conversation.")
		room = await get_room_or_error(self.room_id, self.scope["user"])
		if await is_blocked(room):
			raise ClientError("BLOCKED", BLOCKED_MESSAGE)
		text = (text or '').strip()
		if not text or len(text) > 5000:
			raise ClientError("EDIT_DENIED", "Ce message ne peut pas être modifié.")
		result = await edit_own_message(msg_id, room, self.scope["user"], text)
		if result is None:
			raise ClientError("EDIT_DENIED", "Ce message ne peut pas être modifié.")
		await self.channel_layer.group_send(room.group_name, {
			"type": "chat.edited", "msg_id": str(result["msg_id"]),
			"user_id": self.scope["user"].id, "message": text, "was_last": result["was_last"],
		})

	async def chat_edited(self, event):
		await self.send_json({
			"msg_type": MSG_TYPE_EDITED,
			"msg_id":   event["msg_id"],
			"user_id":  event["user_id"],
			"message":  event["message"],
			"was_last": event.get("was_last", False),
		})

	async def delete_message(self, msg_id):
		"""« Supprimer pour tout le monde » : seul l'auteur peut supprimer son message. Permis même
		entre personnes bloquées (on retire ce qu'on a soi-même écrit)."""
		if not self.room_id:
			raise ClientError("ROOM_ACCESS_DENIED", "Accès refusé à cette conversation.")
		room = await get_room_or_error(self.room_id, self.scope["user"])
		result = await delete_own_message(msg_id, room, self.scope["user"])
		if result is None:
			raise ClientError("DELETE_DENIED", "Ce message ne peut pas être supprimé.")
		await self.channel_layer.group_send(
			room.group_name,
			{
				"type":     "chat.deleted",
				"msg_id":   str(result["msg_id"]),
				"user_id":  self.scope["user"].id,
				"was_last": result["was_last"],
			}
		)
		# L'autre personne n'a pas la conversation ouverte et ce message était son aperçu
		# (liste, cloche) : l'aperçu devient « Message supprimé » chez elle aussi.
		if result["unread_count"]:
			other = room.user1 if room.user2.id == self.scope["user"].id else room.user2
			await self.channel_layer.group_send(
				f"user_{other.id}",
				{
					"type":          "chat.unread_notif",
					"msg_type":      MSG_TYPE_UNREAD_NOTIF,
					"from_user_id":  self.scope["user"].id,
					"count":         result["unread_count"],
					"from_username": self.scope["user"].username,
					"from_image":    self.scope["user"].profile_image.url if self.scope["user"].profile_image else "",
					"preview":       DELETED_PREVIEW,
					"deleted":       True,
				}
			)

	# These helper methods are named by the types we send - so chat.join becomes chat_join
	async def chat_join(self, event):
		"""
		Called when someone has joined our chat.
		"""
		# Send a message down to the client
		logger.debug("ChatConsumer: chat_join: " + str(self.scope["user"].id))
		if event["username"]:
			await self.send_json(
				{
					"msg_type": MSG_TYPE_ENTER,
					"room": event["room_id"],
					"profile_image": event["profile_image"],
					"username": event["username"],
					"user_id": event["user_id"],
					"message": event["username"] + " connected.",
				},
			)

	async def chat_leave(self, event):
		"""
		Called when someone has left our chat.
		"""
		# Send a message down to the client
		logger.debug("ChatConsumer: chat_leave")
		if event["username"]:
			await self.send_json(
			{
				"msg_type": MSG_TYPE_LEAVE,
				"room": event["room_id"],
				"profile_image": event["profile_image"],
				"username": event["username"],
				"user_id": event["user_id"],
				"message": event["username"] + " disconnected.",
			},
		)


	async def chat_message(self, event):
		"""
		Called when someone has messaged our chat.
		"""
		# Send a message down to the client
		logger.debug("ChatConsumer: chat_message")

		timestamp = calculate_timestamp(timezone.now())

		await self.send_json(
			{
				"msg_type":          MSG_TYPE_MESSAGE,
				"username":          event["username"],
				"user_id":           event["user_id"],
				"profile_image":     event["profile_image"],
				"message":           event["message"],
				"natural_timestamp": timestamp,
				"msg_id":            event.get("msg_id"),
				"encrypted":         event.get("encrypted", False),
				"ts":                event.get("ts"),
				"reply_to_id":       event.get("reply_to_id"),
				"reply_to_username": event.get("reply_to_username"),
				"reply_to_content":  event.get("reply_to_content"),
			},
		)

	async def chat_file(self, event):
		"""Broadcast a file attachment to all clients in the room."""
		timestamp = calculate_timestamp(timezone.now())
		await self.send_json({
			"msg_type":        MSG_TYPE_FILE,
			"username":        event["username"],
			"user_id":         event["user_id"],
			"profile_image":   event["profile_image"],
			"file_url":        event["file_url"],
			"file_name":       event["file_name"],
			"file_type":       event["file_type"],
			"natural_timestamp": timestamp,
			"msg_id":          event.get("msg_id"),
			"encrypted":       event.get("encrypted", False),
			"content":         event.get("content", ""),
			"ts":              event.get("ts"),
		})

	async def chat_secret(self, event):
		"""La conversation secrète a été activée ou coupée par l'une des deux personnes."""
		await self.send_json({
			"msg_type":  MSG_TYPE_SECRET,
			"encrypted": event["encrypted"],
			"username":  event["username"],
			"user_id":   event["user_id"],
		})

	async def chat_call(self, event):
		"""Relay WebRTC signaling — never echo back to the sender."""
		logger.debug(f"[CALL] chat_call: user={self.scope['user'].id}, event_user_id={event.get('user_id')}, msg_type={event.get('msg_type')}")
		if event.get("user_id") == self.scope["user"].id:
			logger.debug(f"[CALL] chat_call: filtré (echo propre)")
			return
		# Mémoriser l'appelant pour router les réponses (answer/ice) dans l'autre sens
		mt = event.get("msg_type")
		if mt == MSG_TYPE_CALL_OFFER:
			# Ne PAS écraser le peer courant si on est déjà en appel avec
			# quelqu'un d'autre (sinon les signaux ICE/end de l'appel en cours
			# seraient routés vers le nouvel appelant).
			if self.call_peer_id is None or self.call_peer_id == event.get("user_id"):
				self.call_peer_id = event.get("user_id")
			if event.get("user_id") is not None:
				self.known_call_peers.add(event.get("user_id"))
		elif mt in (MSG_TYPE_CALL_END, MSG_TYPE_CALL_REJECT):
			# Ne réinitialiser que si le signal vient du peer courant
			if self.call_peer_id is None or self.call_peer_id == event.get("user_id"):
				self.call_peer_id = None
				self.call_ringing_out = False
		elif mt == MSG_TYPE_CALL_ANSWER:
			self.call_ringing_out = False
		await self.send_json(event)
		logger.debug(f"[CALL] chat_call: send_json OK")

	# ── Événements du groupe personnel destinés à la cloche ──────────────
	# Le ChatConsumer est aussi abonné à user_<id> (appels entrants). Sans ces
	# handlers, chaque « j'aime » reçu pendant qu'une conversation est ouverte
	# levait « No handler for message type » et fermait le socket du chat.
	async def post_action_notification(self, event):
		pass

	async def new_post_notification(self, event):
		pass

	async def live_started(self, event):
		pass

	async def group_call(self, event):
		"""Appel d'une conversation de groupe : annoncé par le NotificationConsumer (bandeau), rien à faire ici."""
		return

	async def notif_counts(self, event):
		pass

	async def chat_unread_notif(self, event):
		"""Notification badge non-lu temps-réel via le groupe personnel."""
		await self.send_json({
			"msg_type":     MSG_TYPE_UNREAD_NOTIF,
			"from_user_id": event["from_user_id"],
			"count":        event["count"],
			"from_username": event.get("from_username", ""),
			"from_image":    event.get("from_image", ""),
			"preview":       event.get("preview"),
			# (aperçu d'un message supprimé : le navigateur l'écrit dans sa langue)
			"deleted":       event.get("deleted", False),
		})

	async def chat_read(self, event):
		"""L'autre personne a lu la conversation jusqu'à `ts` (ms)."""
		await self.send_json({
			"msg_type": MSG_TYPE_READ,
			"user_id":  event["user_id"],
			"ts":       event["ts"],
		})

	async def chat_deleted(self, event):
		"""Un message a été supprimé par son auteur : la bulle devient « Message supprimé »."""
		await self.send_json({
			"msg_type": MSG_TYPE_DELETED,
			"msg_id":   event["msg_id"],
			"user_id":  event["user_id"],
			"was_last": event.get("was_last", False),
		})

	async def chat_reaction(self, event):
		"""Broadcast la mise à jour des réactions d'un message."""
		await self.send_json({
			"msg_type":  MSG_TYPE_REACTION,
			"msg_id":    event["msg_id"],
			"reactions": event["reactions"],
		})

	async def chat_typing(self, event):
		"""Broadcast typing indicator — skip the typer themselves."""
		if event.get("user_id") == self.scope["user"].id:
			return
		await self.send_json({
			"msg_type": MSG_TYPE_TYPING,
			"username": event["username"],
			"user_id":  event["user_id"],
		})

	async def send_messages_payload(self, messages, new_page_number):
		"""
		Send a payload of messages to the ui
		"""
		logger.debug("ChatConsumer: send_messages_payload. ")

		await self.send_json(
			{
				"messages_payload": "messages_payload",
				"messages": messages,
				"new_page_number": new_page_number,
			},
		)

	async def send_user_info_payload(self, user_info):
		"""
		Send a payload of user information to the ui
		"""
		logger.debug("ChatConsumer: send_user_info_payload. ")
		await self.send_json(
			{
				"user_info": user_info,
			},
		)

	async def display_progress_bar(self, is_displayed):
		"""
		1. is_displayed = True
		- Display the progress bar on UI
		2. is_displayed = False
		- Hide the progress bar on UI
		"""
		logger.debug("DISPLAY PROGRESS BAR: " + str(is_displayed))
		await self.send_json(
			{
				"display_progress_bar": is_displayed
			}
		)


	async def handle_client_error(self, e):
		"""
		Called when a ClientError is raised.
		Sends error data to UI.
		"""
		errorData = {}
		errorData['error'] = e.code
		if e.message:
			errorData['message'] = e.message
			await self.send_json(errorData)
		return


BLOCKED_MESSAGE = "Cette conversation n'est pas disponible."


@database_sync_to_async
def is_blocked(room):
	"""Vrai si l'une des deux personnes a bloqué l'autre : plus de message, de fichier ni d'appel
	(la conversation reste lisible)."""
	from account.models import UserBlock
	return UserBlock.is_blocked_between(room.user1, room.user2)


@database_sync_to_async
def secret_change_of(room):
	"""{'secret_by': nom, 'secret_by_id': n, 'secret_at': ms} du dernier changement, ou {}."""
	if not room.secret_changed_at or not room.secret_changed_by_id:
		return {}
	who = Account.objects.filter(pk=room.secret_changed_by_id).values_list('username', flat=True).first()
	return {'secret_by': who or '', 'secret_by_id': room.secret_changed_by_id, 'secret_at': ms(room.secret_changed_at)}


@database_sync_to_async
def file_link_or_none(msg_id, room, user):
	"""Le lien vérifié d'un fichier envoyé par `user` dans `room`, sinon None."""
	try:
		msg = RoomChatMessage.objects.get(pk=int(msg_id), room=room, user=user, deleted_at__isnull=True)
	except (RoomChatMessage.DoesNotExist, TypeError, ValueError):
		return None
	return (msg.file_link, msg) if msg.file_link else None


@database_sync_to_async
def get_room_or_error(room_id, user):
	"""
	Tries to fetch a room for the user, checking permissions along the way.
	"""
	try:
		# select_related pré-charge user1 et user2 en un seul JOIN
		# → évite SynchronousOnlyOperation quand on y accède dans le contexte async (send_room)
		room = PrivateChatRoom.objects.select_related('user1', 'user2').get(pk=room_id)
	except (PrivateChatRoom.DoesNotExist, ValueError, TypeError):
		raise ClientError("ROOM_INVALID", "Conversation introuvable.")

	# Is this user allowed in the room? (must be user1 or user2)
	# NOTE: on accède explicitement aux deux pour s'assurer qu'ils sont bien mis en cache
	user1, user2 = room.user1, room.user2
	if user != user1 and user != user2:
		raise ClientError("ROOM_ACCESS_DENIED", "Accès refusé à cette conversation.")

	# La messagerie est ouverte à tous les utilisateurs connectés (pas besoin d'être amis)
	return room


# I don't think this requires @database_sync_to_async since we are just accessing a model field
# https://docs.djangoproject.com/en/3.1/ref/models/instances/#refreshing-objects-from-database
def get_user_info(room, user):
	"""
	Retrieve the user info for the user you are chatting with
	"""
	try:
		# Determine who is who
		other_user = room.user1
		if other_user == user:
			other_user = room.user2

		payload = {}
		s = LazyAccountEncoder()
		# convert to list for serializer and select first entry (there will be only 1)
		payload['user_info'] = s.serialize([other_user])[0] 
		return json.dumps(payload)
	except ClientError as e:
		raise ClientError("DATA_ERROR", "Le profil de votre contact n'a pas pu être chargé.")
	return None


@database_sync_to_async
def create_room_chat_message(room, user, message, reply_to_id=None, encrypted=False):
	kwargs = {'user': user, 'room': room, 'content': message, 'encrypted': encrypted}
	if reply_to_id:
		try:
			kwargs['reply_to_id'] = int(reply_to_id)
		except (ValueError, TypeError):
			pass
	return RoomChatMessage.objects.create(**kwargs)


@database_sync_to_async
def get_reply_data(reply_to_id, room):
	"""Retourne {'id', 'username', 'content'} du message cité (dans `room`), ou None."""
	try:
		msg = RoomChatMessage.objects.select_related('user').get(pk=int(reply_to_id), room=room, deleted_at__isnull=True)
		if msg.encrypted:
			body = msg.preview          # (le serveur ne peut pas citer un message chiffré)
		else:
			body = msg.content[:100] if msg.content else f'[{msg.file_type or "fichier"}]'
		return {'id': str(msg.id), 'username': msg.user.username, 'content': body}
	except Exception:
		return None


@database_sync_to_async
def toggle_reaction(msg_id, room, user, emoji):
	"""
	Toggle la réaction emoji de cet utilisateur sur ce message.
	- Même emoji → supprime (toggle off)
	- Emoji différent → remplace
	- Pas de réaction → crée
	Retourne False si le message n'appartient pas à `room`.
	"""
	from chat.models import MessageReaction
	try:
		if not RoomChatMessage.objects.filter(pk=int(msg_id), room=room, deleted_at__isnull=True).exists():
			return False
	except (ValueError, TypeError):
		return False
	try:
		r = MessageReaction.objects.get(message_id=int(msg_id), user=user)
		if r.emoji == emoji:
			r.delete()
		else:
			r.emoji = emoji
			r.save()
	except MessageReaction.DoesNotExist:
		MessageReaction.objects.create(message_id=int(msg_id), user=user, emoji=emoji)
	return True


@database_sync_to_async
def get_message_reactions(msg_id):
	"""Retourne la liste agrégée des réactions : [{emoji, count, users}, ...]."""
	from chat.models import MessageReaction
	from collections import defaultdict
	qs = MessageReaction.objects.filter(message_id=int(msg_id)).select_related('user')
	grouped = defaultdict(list)
	for r in qs:
		grouped[r.emoji].append(r.user.username)
	return [{'emoji': k, 'count': len(v), 'users': v} for k, v in grouped.items()]


@database_sync_to_async
def mark_read(room, user):
	from chat.models import mark_room_read
	return mark_room_read(room, user)


@database_sync_to_async
def edit_own_message(msg_id, room, user, text):
	"""Remplace le texte du message `msg_id` s'il est à `user`, dans `room`, en clair, sans
	fichier seul, pas supprimé et envoyé depuis moins de 24 h. Renvoie None en cas de refus."""
	from datetime import timedelta
	try:
		msg = RoomChatMessage.objects.get(pk=int(msg_id), room=room, user_id=user.id,
		                                  deleted_at__isnull=True, encrypted=False)
	except (RoomChatMessage.DoesNotExist, TypeError, ValueError):
		return None
	if not msg.content or msg.timestamp < timezone.now() - timedelta(hours=RoomChatMessage.EDIT_HOURS):
		return None
	last_id = (RoomChatMessage.objects.filter(room=room).order_by('-timestamp', '-id')
		.values_list('id', flat=True).first())
	msg.content = text
	msg.edited_at = timezone.now()
	msg.save(update_fields=['content', 'edited_at'])
	return {'msg_id': msg.id, 'was_last': last_id == msg.id}


@database_sync_to_async
def delete_own_message(msg_id, room, user):
	"""
	Supprime le message `msg_id` s'il est bien à `user`, dans `room`, et pas déjà supprimé.
	Renvoie None en cas de refus, sinon {'msg_id', 'was_last', 'unread_count'} :
	- was_last : c'était le dernier message de la conversation (donc l'aperçu de la liste) ;
	- unread_count : non-lus de l'autre personne si son aperçu (liste, cloche) vient d'être
	  remplacé par « Message supprimé », sinon 0.
	"""
	from django.contrib.contenttypes.models import ContentType
	from notification.models import Notification
	try:
		msg = RoomChatMessage.objects.get(pk=int(msg_id), room=room, user_id=user.id, deleted_at__isnull=True)
	except (RoomChatMessage.DoesNotExist, TypeError, ValueError):
		return None
	last_id = (RoomChatMessage.objects.filter(room=room).order_by('-timestamp', '-id')
		.values_list('id', flat=True).first())
	was_last = (last_id == msg.id)
	if not msg.delete_for_everyone():
		return None
	unread_count = 0
	if was_last:
		unread = UnreadChatRoomMessages.objects.filter(room=room).exclude(user_id=user.id).first()
		if unread is not None and unread.count > 0:
			# (.update() : pas de signal, le compteur et la date de la notification ne bougent pas)
			UnreadChatRoomMessages.objects.filter(pk=unread.pk).update(most_recent_message=DELETED_PREVIEW)
			Notification.objects.filter(
				target_id=unread.user_id, object_id=str(unread.id),
				content_type=ContentType.objects.get_for_model(UnreadChatRoomMessages),
			).update(verb=DELETED_PREVIEW)
			unread_count = unread.count
	return {'msg_id': msg.id, 'was_last': was_last, 'unread_count': unread_count}


@database_sync_to_async
def get_room_chat_messages(room, page_number, user=None):
	try:
		qs = RoomChatMessage.objects.by_room(room)
		p = Paginator(qs, DEFAULT_ROOM_CHAT_MESSAGE_PAGE_SIZE)

		payload = {}
		messages_data = None
		new_page_number = int(page_number)  
		if new_page_number <= p.num_pages:
			new_page_number = new_page_number + 1
			s = LazyRoomChatMessageEncoder()
			if user is not None:
				from chat.models import peer_read_at
				s.viewer_id = user.id
				s.peer_read_at = peer_read_at(room, user)
			payload['messages'] = s.serialize(p.page(page_number).object_list)
		else:
			payload['messages'] = "None"
		payload['new_page_number'] = new_page_number
		return json.dumps(payload)
	except Exception as e:
		logger.debug("EXCEPTION: " + str(e))
	return None



@database_sync_to_async
def get_other_user(room, user):
	"""Retourne l'autre participant d'une room 1-à-1."""
	return room.user1 if room.user2.id == user.id else room.user2


@database_sync_to_async
def get_connected_users(room):
	"""Return a QuerySet-evaluated list of users currently connected to the room."""
	return list(room.connected_users.all())


@database_sync_to_async
def connect_user(room, user):
	# add user to connected_users list
	account = Account.objects.get(pk=user.id)
	return room.connect_user(account)


@database_sync_to_async
def disconnect_user(room, user):
	# remove from connected_users list
	account = Account.objects.get(pk=user.id)
	return room.disconnect_user(account)


@database_sync_to_async
def send_call_push(callee, caller_name, caller_image, room_id, call_mode):
    """
    Envoie une Web Push notification d'appel entrant au callee.
    Fonctionne même écran éteint si le navigateur/PWA est installé.
    """
    try:
        from notification.models import PushSubscription
        PushSubscription.send_call_notification(
            callee=callee,
            caller_name=caller_name,
            caller_image=caller_image,
            room_id=room_id,
            call_mode=call_mode,
        )
    except Exception as e:
        logger.debug(f"[CALL] push notification error: {e}")


@database_sync_to_async
def get_unread_count(room, user):
	"""Retourne le compteur non-lu actuel pour (room, user)."""
	try:
		return UnreadChatRoomMessages.objects.get(room=room, user=user).count
	except UnreadChatRoomMessages.DoesNotExist:
		return 0


# If the user is not connected to the chat, increment "unread messages" count
@database_sync_to_async
def append_unread_msg_if_not_connected(room, user, connected_users, message):
	if not user in connected_users: 
		try:
			unread_msgs = UnreadChatRoomMessages.objects.get(room=room, user=user)
			unread_msgs.most_recent_message = message
			unread_msgs.count += 1
			unread_msgs.save()
		except UnreadChatRoomMessages.DoesNotExist:
			UnreadChatRoomMessages(room=room, user=user, count=1, most_recent_message=message).save()
		_push_new_message(room, user, message)
	return


def _push_new_message(room, user, preview):
	"""Notification push (iPhone, navigateur) du message reçu, à la personne qui n'a pas la
	conversation ouverte. Avant, seule la cloche dans l'application était prévenue : téléphone
	verrouillé ou application fermée, un message n'annonçait rien."""
	try:
		from django.urls import reverse
		from notification.models import PushSubscription
		sender = room.user2 if user.pk == room.user1_id else room.user1
		PushSubscription.send_notification(
			user=user,
			title=sender.username,
			body=(preview or '')[:160],
			url=reverse('chat:private-chat-room') + f'?room_id={room.id}',
		)
	except Exception:
		logger.exception('[CHAT] notification push du message')

# When a user connects, reset their unread message count.
@database_sync_to_async
def on_user_connected(room, user):
	"""L'utilisateur ouvre la conversation : ses non-lus passent à zéro."""
	from chat.models import reset_unread
	reset_unread(room, user)
	return
