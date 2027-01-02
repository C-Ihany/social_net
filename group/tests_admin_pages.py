from django.test import TestCase
from django.urls import reverse

from account.models import Account
from .models import Group, GroupMembership


class PageAdminTests(TestCase):
    """L'administration range les pages dans leur propre rubrique."""

    def setUp(self):
        self.boss = Account.objects.create_superuser(email='boss@test.mg', username='boss', password='x12345678')
        self.page = Group.objects.create(name='Atelier Test', creator=self.boss, kind=Group.KIND_PAGE)
        self.group = Group.objects.create(name='Club Test', creator=self.boss)
        self.client.force_login(self.boss)

    def test_lists_are_separate(self):
        pages = self.client.get(reverse('admin:group_page_changelist')).content.decode()
        self.assertIn('Atelier Test', pages)
        self.assertNotIn('Club Test', pages)
        groups = self.client.get(reverse('admin:group_group_changelist')).content.decode()
        self.assertIn('Club Test', groups)
        self.assertNotIn('Atelier Test', groups)

    def test_change_form_opens_and_saves_as_page(self):
        url = reverse('admin:group_page_change', args=[self.page.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        r = self.client.post(url, {
            'name': 'Atelier Renommé', 'slug': self.page.slug, 'description': '', 'creator': self.boss.pk,
            'category': '', 'region': '', 'comments_open': 'on',
            'memberships-TOTAL_FORMS': 0, 'memberships-INITIAL_FORMS': 0,
            'programs-TOTAL_FORMS': 0, 'programs-INITIAL_FORMS': 0, 'stream_kind': '', 'stream_url': '', 'tz': '',
        })
        self.assertEqual(r.status_code, 302, r.content.decode()[:600])
        self.page.refresh_from_db()
        self.assertEqual(self.page.name, 'Atelier Renommé')
        self.assertEqual(self.page.kind, Group.KIND_PAGE)
        self.assertTrue(GroupMembership.objects.filter(group=self.page, user=self.boss, role=GroupMembership.ADMIN).exists())


class AdminNavPagesTests(TestCase):
    """« Pages » a sa propre rubrique dans le menu de l'administration."""

    def test_pages_rubric_in_menu(self):
        from account.models import Account
        boss = Account.objects.create_superuser(email='chef@test.mg', username='chef', password='x12345678')
        self.client.force_login(boss)
        html = self.client.get('/admin/').content.decode()
        self.assertIn('<span class="vza-nav-app-name" title="Pages">Pages</span>', html)
        self.assertIn('href="/admin/group/page/"', html)
