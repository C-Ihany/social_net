"""Sauvegarde de la base et alertes d'erreur par e-mail."""
import gzip
import json
import logging
import os
import tempfile

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from personal.management.commands.backup_db import prune
from ZOOT.logging_handlers import ThrottledAdminEmailHandler


class BackupTests(TestCase):
    def test_la_sauvegarde_contient_les_comptes_et_se_relit(self):
        get_user_model().objects.create_user(email='sauve@test.mg', username='sauve', password='x12345678')
        with tempfile.TemporaryDirectory() as d:
            call_command('backup_db', dir=d, verbosity=0)
            files = os.listdir(d)
            self.assertEqual(len(files), 1)
            self.assertTrue(files[0].startswith('vazimba-') and files[0].endswith('.json.gz'))
            data = json.loads(gzip.open(os.path.join(d, files[0])).read())
        models = {o['model'] for o in data}
        self.assertIn('account.account', models)
        self.assertNotIn('sessions.session', models)
        self.assertNotIn('contenttypes.contenttype', models)

    def test_les_anciennes_sauvegardes_sont_supprimees(self):
        with tempfile.TemporaryDirectory() as d:
            for day in range(1, 6):
                open(os.path.join(d, f'vazimba-2026010{day}-013000.json.gz'), 'wb').close()
            open(os.path.join(d, 'autre-fichier.txt'), 'wb').close()
            call_command('backup_db', dir=d, keep=3, verbosity=0)
            left = sorted(os.listdir(d))
        self.assertIn('autre-fichier.txt', left)                      # jamais touché
        backups = [n for n in left if n.startswith('vazimba-')]
        self.assertEqual(len(backups), 3)
        self.assertEqual(backups[0], 'vazimba-20260104-013000.json.gz')  # les plus récentes restent

    def test_prune(self):
        self.assertEqual(prune(['b', 'a', 'c'], 2), ['a'])
        self.assertEqual(prune(['a'], 2), [])
        self.assertEqual(prune(['a', 'b'], 0), [])

    @override_settings(R2_BACKUP_BUCKET_NAME=None, R2_PRIVATE_BUCKET_NAME=None)
    def test_sans_seau_prive_rien_n_est_televerse(self):
        with self.assertRaises(CommandError):
            call_command('backup_db', verbosity=0)

    @override_settings(R2_BACKUP_BUCKET_NAME='vazimba-media', R2_BUCKET_NAME='vazimba-media',
                       AWS_S3_ENDPOINT_URL='https://exemple.invalid')
    def test_le_seau_public_des_medias_est_refuse(self):
        with self.assertRaises(CommandError):
            call_command('backup_db', verbosity=0)


@override_settings(ADMINS=[('Vazimba', 'admin@test.mg')], DEBUG=False,
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class ErrorMailTests(TestCase):
    def setUp(self):
        cache.clear()
        self.log = logging.getLogger('vz.test.errmail')
        self.log.propagate = False
        self.handler = ThrottledAdminEmailHandler()
        self.log.addHandler(self.handler)
        self.addCleanup(self.log.removeHandler, self.handler)

    def _boom(self, exc):
        try:
            raise exc
        except Exception:
            self.log.exception('erreur')

    def test_une_meme_erreur_n_envoie_qu_un_e_mail(self):
        for _ in range(5):
            self._boom(ValueError('x'))          # même ligne : même erreur
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['admin@test.mg'])

    def test_deux_erreurs_differentes_envoient_deux_e_mails(self):
        self._boom(ValueError('x'))
        try:
            raise KeyError('y')
        except Exception:
            self.log.exception('autre')
        self.assertEqual(len(mail.outbox), 2)

    def test_plafond_par_heure(self):
        from ZOOT import logging_handlers
        for i in range(logging_handlers.MAX_PER_HOUR + 5):
            self.log.error('erreur numéro %d' % i)   # messages tous différents
        self.assertEqual(len(mail.outbox), logging_handlers.MAX_PER_HOUR)
