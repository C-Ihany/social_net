"""Modération : filtre de termes, signalement, retrait automatique, sanction."""
from django.contrib.admin.sites import site
from django.contrib.contenttypes.models import ContentType
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from account.models import Account
from post.forms import CommentForm, PostForm
from post.models import Comment, Post, PostHide, Report
from post.moderation import find_blocked, takedown
from post.visibility import visible_posts


def _user(name, **extra):
    return Account.objects.create_user(email='%s@test.mg' % name, username=name, password='pw12345678', **extra)


class BlockedTermsTests(TestCase):
    def test_terme_interdit_detecte_sans_accent_ni_casse(self):
        self.assertTrue(find_blocked('Espèce de SALOPE'))
        self.assertTrue(find_blocked('va te faire, enculé'))
        self.assertTrue(find_blocked('nique   ta mère'))

    def test_mots_ordinaires_acceptes(self):
        # « dispute », « retard », « pédale », « Scunthorpe » ne doivent pas être pris pour des injures.
        for text in ('Une dispute en retard', 'la pédale du vélo', 'Scunthorpe', 'un reporter', 'transport'):
            self.assertIsNone(find_blocked(text), text)

    def test_formulaires_refusent_le_terme(self):
        self.assertFalse(CommentForm({'body': 'sale pute'}).is_valid())
        self.assertFalse(PostForm({'title': 'porno gratuit', 'body': 'x'}).is_valid())
        self.assertTrue(CommentForm({'body': 'Bonjour à tous'}).is_valid())

    def test_commentaire_refuse_avec_la_raison(self):
        me, author = _user('me'), _user('author')
        post = Post.objects.create(author=author, body='bonjour')
        self.client.force_login(me)
        r = self.client.post(reverse('post:add-comment', args=[post.id]), {'body': 'fils de pute'})
        self.assertEqual(r.status_code, 400)
        self.assertIn('termes interdits', r.json()['error'])
        self.assertFalse(Comment.objects.exists())


@override_settings(ADMINS=[('Vazimba', 'admin@test.mg')])
class ReportTests(TestCase):
    def setUp(self):
        self.author = _user('author')
        self.post = Post.objects.create(author=self.author, body='bonjour')
        self.url = reverse('post:report-content')

    def _report(self, user, ct='post', oid=None, reason='hate'):
        self.client.force_login(user)
        return self.client.post(self.url, {'ct': ct, 'object_id': oid or self.post.id, 'reason': reason})

    def test_signalement_alerte_les_admins_et_masque_pour_le_signaleur(self):
        me = _user('me')
        r = self._report(me)
        self.assertEqual(r.json(), {'ok': True, 'hidden': True})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('24 heures', mail.outbox[0].body)
        self.assertTrue(PostHide.objects.filter(user=me, post=self.post).exists())
        self.assertFalse(visible_posts(Post.objects.all(), me).exists())
        # Un second envoi ne crée ni doublon ni second e-mail.
        self._report(me)
        self.assertEqual(Report.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)

    def test_contenu_inexistant_ou_raison_inconnue(self):
        me = _user('me')
        self.assertEqual(self._report(me, oid=999999).status_code, 404)
        self.assertEqual(self._report(me, oid='abc').status_code, 400)
        self._report(me, reason='n-importe-quoi')
        self.assertEqual(Report.objects.get().reason, Report.REASON_OTHER)

    def test_retrait_automatique_apres_trois_signalements(self):
        viewer = _user('viewer')
        for name in ('a', 'b'):
            self._report(_user(name))
        self.assertTrue(visible_posts(Post.objects.all(), viewer).exists())
        self._report(_user('c'))
        self.assertFalse(visible_posts(Post.objects.all(), viewer).exists())
        # Signalements rejetés par la modération : la publication revient.
        Report.objects.update(status=Report.STATUS_DISMISSED)
        self.assertTrue(visible_posts(Post.objects.all(), viewer).exists())

    def test_commentaire_tres_signale_disparait(self):
        from post.comments_utils import load_comments_grouped
        comment = Comment.objects.create(post=self.post, author=self.author, body='hum')
        for name in ('a', 'b', 'c'):
            self._report(_user(name), ct='comment', oid=comment.id)
        top, totals = load_comments_grouped([self.post.id], viewer=_user('viewer'))
        self.assertEqual(totals, {})

    def test_sanction_retire_le_contenu_et_suspend_l_auteur(self):
        self._report(_user('me'))
        removed, suspended = takedown(Report.objects.get())
        self.assertEqual((removed, suspended), (True, True))
        self.assertFalse(Post.objects.exists())
        self.author.refresh_from_db()
        self.assertFalse(self.author.is_active)

    def test_sanction_ne_suspend_pas_l_equipe(self):
        staff = _user('staff')
        staff.is_staff = True
        staff.save()
        post = Post.objects.create(author=staff, body='annonce')
        report = Report.objects.create(
            reporter=_user('me'), content_type=ContentType.objects.get_for_model(Post),
            object_id=post.id, reason='other')
        self.assertEqual(takedown(report), (True, False))

    def test_action_admin_disponible(self):
        self.assertIn('takedown_and_suspend', site._registry[Report].actions)


class RulesPageTests(TestCase):
    def test_cgu_annoncent_tolerance_zero_et_24_heures(self):
        for lang, needles in (('fr', ('Tolérance zéro', '24 heures')), ('en', ('Zero tolerance', '24 hours'))):
            self.client.cookies['zoot_language'] = lang
            html = self.client.get(reverse('legal:cgu')).content.decode()
            for needle in needles:
                self.assertIn(needle, html)
            self.assertIn('mailto:contact@vazimba.io', html)

    def test_menu_propose_regles_et_contact(self):
        self.client.force_login(_user('me'))
        html = self.client.get(reverse('legal:cgu')).content.decode()
        self.assertIn('Règles et signalement', html)
        self.assertIn('Nous contacter', html)


class ChildSafetyStandardsTests(TestCase):
    """Page publique exigée par Google Play (normes contre l'exploitation des mineurs)."""

    def test_page_publique_sans_compte(self):
        for url in ('/legal/securite-enfants/', '/legal/child-safety/'):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200)
            html = r.content.decode()
            self.assertIn('Vazimba', html)
            self.assertIn('CSAE', html)
            self.assertIn('Child Safety Standards', html)
            self.assertIn('mailto:contact@vazimba.io', html)
