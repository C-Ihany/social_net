import os
import django

# Obligatoire : configurer Django AVANT d'importer des modèles ou consumers
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'ZOOT.settings')
django.setup()


def _reset_chat_presence():
	"""
	Aucune connexion WebSocket ne survit à un redémarrage (déploiement Railway),
	mais la table `connected_users` des conversations, elle, gardait les
	participants « connectés » : leurs nouveaux messages n'étaient alors plus
	comptés comme non lus. On repart d'une présence vide à chaque démarrage.
	"""
	try:
		from chat.models import PrivateChatRoom
		PrivateChatRoom.connected_users.through.objects.all().delete()
		# (même chose pour les conversations de groupe : présence et appel vocal en cours)
		from chat.group_models import GroupChatMember, GroupCallParticipant
		GroupChatMember.objects.filter(connections__gt=0).update(connections=0)
		GroupCallParticipant.objects.all().delete()
	except Exception:
		pass  # base indisponible ou migrations pas encore passées


_reset_chat_presence()

from channels.auth import AuthMiddlewareStack
from channels.routing import ProtocolTypeRouter, URLRouter
from channels.security.websocket import AllowedHostsOriginValidator
from django.urls import path, re_path
from django.core.asgi import get_asgi_application

from chat.consumers import ChatConsumer
from chat.group_consumer import GroupChatConsumer
# (le chat public n'est plus branché : aucune page ne l'utilise, et son consumer laissait
#  n'importe qui, même sans compte, en lire l'historique — l'app public_chat reste en place)
from notification.consumers import NotificationConsumer
from video.consumers import LiveConsumer
from ZOOT.middleware import TimezoneScopeMiddleware

application = ProtocolTypeRouter({

	'http': get_asgi_application(),
	'websocket': AllowedHostsOriginValidator(
		AuthMiddlewareStack(
			TimezoneScopeMiddleware(URLRouter([
					path('', NotificationConsumer.as_asgi()),
					path('chat/<room_id>/', ChatConsumer.as_asgi()),
					path('chat-groupe/<int:group_id>/', GroupChatConsumer.as_asgi()),
					path('live/<room_id>/', LiveConsumer.as_asgi()),
			]))
		)
	),
})



