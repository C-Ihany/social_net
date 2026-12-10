"""
Sauvegarde de la base de données.

    python manage.py backup_db            # fait une sauvegarde et supprime les plus anciennes
    python manage.py backup_db --list     # montre les sauvegardes gardées
    python manage.py backup_db --dir /chemin   # écrit sur le disque (essais, copie manuelle)

La sauvegarde est un export Django (`dumpdata`, JSON compressé) : elle ne dépend ni de
`pg_dump` ni de la version de PostgreSQL, et se recharge avec `loaddata` dans une base vide
où `migrate` vient de passer (procédure plus bas).

Elle contient des données personnelles (comptes, messages) : elle n'est JAMAIS écrite dans le
seau public des médias. Il faut un seau R2 SANS accès public, donné par R2_BACKUP_BUCKET_NAME
(à défaut R2_PRIVATE_BUCKET_NAME). Sans seau privé, la commande refuse de téléverser.

Restauration (essayée le 2026-12-10 : tous les enregistrements reviennent) :
    python manage.py migrate            # sur une base VIDE
    python manage.py loaddata vazimba-AAAAMMJJ-HHMMSS.json.gz    # le fichier compressé, tel quel
Les signaux du site tournent pendant le rechargement : quelques notifications peuvent être
créées en double. Rien d'autre n'est modifié.
"""
import gzip
import logging
import os
import shutil
import tempfile
from datetime import datetime, timezone

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

logger = logging.getLogger('vazimba.backup')

PREFIX = 'sauvegardes/'
# Tables reconstruites par `migrate` ou sans valeur à restaurer.
EXCLUDE = ['contenttypes', 'auth.permission', 'sessions', 'admin.logentry']


def backup_bucket():
    """Le seau privé des sauvegardes, ou None s'il n'est pas configuré."""
    return (getattr(settings, 'R2_BACKUP_BUCKET_NAME', None)
            or getattr(settings, 'R2_PRIVATE_BUCKET_NAME', None))


def _client():
    import boto3
    return boto3.client(
        's3',
        endpoint_url=settings.AWS_S3_ENDPOINT_URL,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
        region_name='auto',
    )


def dump_to(path):
    """Écrit l'export compressé dans `path`. Renvoie sa taille en octets."""
    raw = path + '.tmp'
    try:
        call_command(
            'dumpdata', exclude=EXCLUDE, natural_foreign=True, natural_primary=True,
            output=raw, verbosity=0,
        )
        with open(raw, 'rb') as src, gzip.open(path, 'wb', compresslevel=6) as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
    finally:
        if os.path.exists(raw):
            os.remove(raw)
    return os.path.getsize(path)


def prune(names, keep):
    """Parmi des noms triables par date, ceux à supprimer pour n'en garder que `keep`."""
    names = sorted(names)
    return names[:-keep] if keep > 0 and len(names) > keep else []


class Command(BaseCommand):
    help = "Sauvegarde la base de données dans le seau R2 privé (ou un dossier)."

    def add_arguments(self, parser):
        parser.add_argument('--keep', type=int, default=14, help="Nombre de sauvegardes gardées (14).")
        parser.add_argument('--dir', help="Écrire dans ce dossier au lieu du seau R2.")
        parser.add_argument('--list', action='store_true', help="Montrer les sauvegardes gardées.")

    def handle(self, *args, **opts):
        bucket = backup_bucket()
        to_dir = opts['dir']

        if opts['list']:
            for name, size in self._list(bucket, to_dir):
                self.stdout.write(f"{name}\t{size / 1024:.0f} Ko")
            return

        if not to_dir:
            if not bucket or not getattr(settings, 'AWS_S3_ENDPOINT_URL', None):
                raise CommandError(
                    "Aucun seau privé pour les sauvegardes : créer un seau R2 sans accès public "
                    "et donner son nom dans R2_BACKUP_BUCKET_NAME (ou utiliser --dir)."
                )
            if bucket == getattr(settings, 'R2_BUCKET_NAME', None):
                raise CommandError("R2_BACKUP_BUCKET_NAME est le seau public des médias : refusé.")

        name = 'vazimba-' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S') + '.json.gz'
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, name)
            size = dump_to(path)
            if to_dir:
                os.makedirs(to_dir, exist_ok=True)
                shutil.copy(path, os.path.join(to_dir, name))
            else:
                _client().upload_file(path, bucket, PREFIX + name)

        old = prune([n for n, _ in self._list(bucket, to_dir)], opts['keep'])
        for n in old:
            if to_dir:
                os.remove(os.path.join(to_dir, n))
            else:
                _client().delete_object(Bucket=bucket, Key=PREFIX + n)

        msg = f"Sauvegarde {name} : {size / 1024:.0f} Ko ; {len(old)} ancienne(s) supprimée(s)."
        logger.info(msg)

    def _list(self, bucket, to_dir):
        if to_dir:
            if not os.path.isdir(to_dir):
                return []
            return sorted((n, os.path.getsize(os.path.join(to_dir, n)))
                          for n in os.listdir(to_dir) if n.startswith('vazimba-') and n.endswith('.json.gz'))
        if not bucket or not getattr(settings, 'AWS_S3_ENDPOINT_URL', None):
            return []
        out = []
        for page in _client().get_paginator('list_objects_v2').paginate(Bucket=bucket, Prefix=PREFIX):
            for o in page.get('Contents', []):
                n = o['Key'][len(PREFIX):]
                if n.startswith('vazimba-') and n.endswith('.json.gz'):
                    out.append((n, o['Size']))
        return sorted(out)
