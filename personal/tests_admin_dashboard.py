"""Tableau de bord de l'administration : la page d'accueil de /admin/ s'affiche avec ses chiffres."""
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from account.models import Account
from personal import admin_dashboard


class AdminDashboardTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = Account.objects.create_superuser(
            email='chef@test.mg', username='chef', password='x-Motdepasse-9')
        Account.objects.create_user(email='a@test.mg', username='a', password='x-Motdepasse-9')

    def test_build_returns_every_block(self):
        data = admin_dashboard.build(7, refresh=True)
        self.assertEqual(data['days'], 7)
        self.assertEqual(len(data['day_labels']), 7)
        for chart in data['charts']:
            self.assertEqual(len(chart['values']), 7)
            self.assertEqual(chart['total'], sum(chart['values']))
        members = next(c for c in data['charts'] if c['id'] == 'members')
        self.assertEqual(members['total'], 2)          # les deux comptes créés à l'instant
        self.assertEqual(data['tiles'][0]['value'], 2)  # tuile « Membres »
        self.assertTrue(all(q['url'] for q in data['queue']))

    def test_unknown_period_falls_back_to_default(self):
        self.assertEqual(admin_dashboard.build(12345, refresh=True)['days'], admin_dashboard.DEFAULT_PERIOD)

    def test_index_shows_dashboard_to_staff(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('admin:index') + '?jours=7')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Tableau de bord')
        self.assertContains(response, 'id="vza-data"')
        self.assertContains(response, 'Signalements à traiter')

    def test_index_requires_staff(self):
        member = Account.objects.get(username='a')
        self.client.force_login(member)
        response = self.client.get(reverse('admin:index'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/admin/login/', response['Location'])


class QueueIsLiveTests(TestCase):
    def test_pending_report_counter_follows_the_database(self):
        from django.contrib.auth import get_user_model
        from django.contrib.contenttypes.models import ContentType
        from post.models import Report
        from personal import admin_dashboard

        user = get_user_model().objects.create_user(
            email='q@example.com', username='queueuser', password='x')
        admin_dashboard.build(30, refresh=True)
        report = Report.objects.create(
            reporter=user, content_type=ContentType.objects.get_for_model(user),
            object_id=user.pk, reason='spam')
        self.assertEqual(admin_dashboard.build(30)['queue'][0]['count'], 1)
        report.delete()
        data = admin_dashboard.build(30)
        self.assertEqual(data['queue'][0]['count'], 0)
        self.assertEqual(data['queue_total'], 0)
