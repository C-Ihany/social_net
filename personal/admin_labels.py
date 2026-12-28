"""Libellés français des champs dans l'administration.

Beaucoup de champs n'ont pas d'intitulé : Django affiche alors leur nom technique
(« Created at », « Body », « User »…). Plutôt que de modifier chaque modèle (et de
créer autant de migrations), on donne ici un intitulé français à ces champs au
démarrage. Seuls les champs sans intitulé propre sont touchés, et seulement quand
la langue affichée est le français : ailleurs, l'intitulé d'origine reste.
"""
from django.utils.functional import lazy
from django.utils.translation import get_language

LABELS = {
    'username': "Nom d'utilisateur", 'user': 'Membre', 'users': 'Membres', 'author': 'Auteur',
    'blocked': 'Membre bloqué', 'blocker': 'Bloqué par', 'friends': 'Amis',
    'receiver': 'Destinataire', 'sender': 'Expéditeur', 'creator': 'Créateur', 'organizer': 'Organisateur',
    'attendees': 'Participants', 'host': 'Animateur', 'added_by': 'Ajouté par',
    'user1': 'Membre 1', 'user2': 'Membre 2', 'from_user': 'De la part de', 'user_follower': 'Abonné',
    'is_active': 'Actif', 'timestamp': 'Date', 'created_at': 'Créé le', 'updated_at': 'Modifié le',
    'deleted_at': 'Supprimé le', 'expires_at': 'Expire le', 'ended_at': 'Terminé le', 'joined_at': 'Rejoint le',
    'last_seen': 'Vu pour la dernière fois', 'last_read_at': 'Dernière lecture',
    'reset_timestamp': 'Remise à zéro le', 'verified_at': 'Vérifié le', 'verified_by': 'Vérifié par',
    'position_updated_at': 'Position mise à jour le',
    'title': 'Titre', 'name': 'Nom', 'content': 'Contenu', 'body': 'Texte', 'caption': 'Légende',
    'snippet': 'Extrait', 'category': 'Catégorie', 'tags': 'Étiquettes', 'tag': 'Hashtag', 'link': 'Lien',
    'slug': "Identifiant d'adresse", 'status': 'Statut', 'role': 'Rôle', 'privacy': 'Confidentialité',
    'order': 'Ordre', 'count': 'Nombre', 'likes': 'J’aime', 'parent': 'Commentaire parent',
    'post': 'Publication', 'group': 'Groupe', 'room': 'Conversation', 'continent': 'Continent',
    'file': 'Fichier', 'file_type': 'Type de fichier', 'media': 'Média', 'media_type': 'Type de média',
    'media_fit': 'Cadrage du média', 'video': 'Vidéo', 'audio': 'Audio', 'audio_type': "Type d'audio",
    'audio_trim_start': "Début de l'extrait audio", 'header_image': "Image d'en-tête",
    'poster': 'Image de couverture', 'cover': 'Image de couverture',
    'story_type': 'Type de story', 'bg_gradient': 'Dégradé de fond', 'text_align': 'Alignement du texte',
    'text_bg': 'Fond du texte', 'text_color': 'Couleur du texte', 'text_size': 'Taille du texte',
    'text_x': 'Position horizontale du texte', 'text_y': 'Position verticale du texte',
    'connected_users': 'Membres connectés', 'encrypted': 'Chiffré',
    'secret_changed_at': 'Secret modifié le', 'secret_changed_by': 'Secret modifié par',
    'reply_to': 'En réponse à', 'most_recent_message': 'Dernier message',
    'device_id': "Identifiant de l'appareil", 'keys': 'Clés', 'platform': 'Plateforme',
    'sandbox': 'Environnement de test', 'token': 'Jeton',
    'content_type': 'Type de contenu', 'object_id': "Identifiant de l'objet", 'read': 'Lu', 'seen': 'Vu',
    'redirect_url': 'Lien de destination', 'target': 'Destinataire', 'verb': 'Texte',
    'host_channel': "Canal de l'animateur", 'replay_available': 'Rediffusion disponible',
    'replay_url': 'Lien de la rediffusion', 'viewer_count': 'Spectateurs', 'views_count': 'Vues',
    'accepted_at': 'Acceptée le', 'closed_at': 'Clôturée le', 'delivered_at': 'Livrée le',
    'picked_up_at': 'Récupérée le', 'ready_at': 'Prête le', 'delivery_fee': 'Frais de livraison',
    'delivery_latitude': 'Latitude de livraison', 'delivery_longitude': 'Longitude de livraison',
    'pickup_address': 'Adresse de retrait', 'pickup_latitude': 'Latitude de retrait',
    'pickup_longitude': 'Longitude de retrait', 'subtotal': 'Sous-total',
    'cart': 'Panier', 'item': 'Plat', 'options': 'Options', 'quantity': 'Quantité',
    'instructions': 'Instructions', 'included_ingredients': 'Ingrédients inclus',
    'ingredients_extra': 'Ingrédients en supplément', 'removed_ingredients': 'Ingrédients retirés',
    'target_courier': 'Livreur noté', 'target_restaurant': 'Restaurant noté', 'target_user': 'Membre noté',
    'date_joined': "Date d'inscription", 'last_login': 'Dernière connexion',
}

# Applications du projet (pas celles de Django)
_APPS = {'account', 'personal', 'friend', 'public_chat', 'stories', 'chat', 'e2ee', 'notification',
         'post', 'group', 'video', 'bazar', 'tourisme', 'resto', 'sante', 'boutique'}


def _label(french, original):
    return french if (get_language() or 'fr').startswith('fr') else original


_lazy_label = lazy(_label, str)


def apply():
    from django.apps import apps
    for model in apps.get_models():
        if model._meta.app_label not in _APPS:
            continue
        for field in model._meta.get_fields():
            name = getattr(field, 'name', None)
            current = getattr(field, 'verbose_name', None)
            if not name or name not in LABELS or not isinstance(current, str):
                continue
            # Intitulé automatique de Django = le nom du champ, « _ » remplacés par des espaces
            if current.lower() != name.replace('_', ' ').lower():
                continue
            field.verbose_name = _lazy_label(LABELS[name], current)
