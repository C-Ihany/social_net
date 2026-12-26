"""Chiffrement des textes médicaux dans la base.

Les champs `EncryptedTextField` (allergies, antécédents, notes de consultation, motif d'un
rendez-vous…) sont chiffrés avant d'être écrits : une copie de la base (sauvegarde nocturne,
export, accès direct à PostgreSQL) ne contient que du texte illisible. Le site les déchiffre
à la lecture, pour le seul professionnel à qui le dossier appartient (contrôle fait dans les vues).

Clés :
  - SANTE_DATA_KEYS (variable d'environnement) : une ou plusieurs clés Fernet séparées par des
    virgules ; la première chiffre, toutes déchiffrent (pour changer de clé sans rien perdre).
    En créer une :  python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
  - sans cette variable : une clé dérivée de SECRET_KEY. ATTENTION : changer SECRET_KEY rendrait
    alors les dossiers illisibles. En production, définir SANTE_DATA_KEYS et la conserver à part.

Conséquence voulue : on ne peut pas chercher dans ces champs en SQL (les noms des patients,
eux, ne sont pas chiffrés, pour la recherche).
"""
import base64
import functools
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.db import models

logger = logging.getLogger(__name__)

PREFIX = 'vz1:'          # marque un texte chiffré (un texte sans cette marque est rendu tel quel)
UNREADABLE = ''          # ce que l'on rend quand aucune clé ne déchiffre


@functools.lru_cache(maxsize=4)
def _fernet_for(keys, secret):
    fernets = []
    for key in keys:
        try:
            fernets.append(Fernet(key))
        except Exception:
            logger.error('SANTE_DATA_KEYS : une clé est invalide et a été ignorée.')
    derived = base64.urlsafe_b64encode(hashlib.sha256(('vazimba-sante:' + secret).encode()).digest())
    fernets.append(Fernet(derived))          # toujours en dernier : relit les textes d'avant la clé dédiée
    return MultiFernet(fernets)


def _fernet():
    raw = getattr(settings, 'SANTE_DATA_KEYS', '') or ''
    keys = tuple(k.strip() for k in raw.split(',') if k.strip())
    return _fernet_for(keys, settings.SECRET_KEY)


def encrypt(text):
    if text in (None, ''):
        return text
    return PREFIX + _fernet().encrypt(str(text).encode()).decode()


def decrypt(value):
    if not value or not isinstance(value, str) or not value.startswith(PREFIX):
        return value
    try:
        return _fernet().decrypt(value[len(PREFIX):].encode()).decode()
    except (InvalidToken, ValueError):
        logger.error('Santé : un texte chiffré est illisible avec les clés actuelles.')
        return UNREADABLE


class EncryptedTextField(models.TextField):
    """TextField chiffré dans la base, en clair dans le code Python."""

    def from_db_value(self, value, expression, connection):
        return decrypt(value)

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        return encrypt(value)      # (une valeur Python est toujours en clair : jamais de double chiffrement)

    # Export et import Django (`dumpdata` / `loaddata`, donc la sauvegarde nocturne) : sans ces
    # deux méthodes, l'export lirait la valeur Python, déjà déchiffrée, et l'écrirait en clair
    # dans le fichier de sauvegarde. On exporte donc le texte chiffré, et on le déchiffre à l'import
    # (il sera rechiffré à l'enregistrement).
    def value_from_object(self, obj):
        return encrypt(super().value_from_object(obj))

    def to_python(self, value):
        return decrypt(super().to_python(value))
