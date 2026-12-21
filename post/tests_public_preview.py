"""Aperçu public d'une publication : ce que voit un visiteur non connecté (et Facebook)."""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from account.models import Account
from group.models import Group
from post.models import Post


class PublicPreviewTests(TestCase):
    def setUp(self):
        self.author = Account.objects.create_user(email='a@example.com', username='auteur', password='x')

    def url(self, post):
        return reverse('post:post-detail', args=[post.pk])

    def assertSentToLogin(self, response):
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith(reverse('login')))

    def test_published_post_has_preview_with_open_graph(self):
        post = Post.objects.create(author=self.author, body='<b>Bonjour</b> tout le monde')
        r = self.client.get(self.url(post))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('property="og:title"', html)
        self.assertIn('Bonjour tout le monde', html)
        self.assertIn('auteur', html)
        self.assertIn('noindex', html)

    def test_draft_private_group_sealed_and_missing_go_to_login(self):
        private = Group.objects.create(name='Secret', creator=self.author, privacy=Group.PRIVATE)
        draft = Post.objects.create(author=self.author, body='SECRET-A', status=Post.STATUS_DRAFT)
        in_private = Post.objects.create(author=self.author, body='SECRET-B', group=private)
        sealed = Post.objects.create(author=self.author, body='SECRET-C', post_type=Post.VINTANA,
                                     reveal_date=timezone.now() + timedelta(days=3))
        for post in (draft, in_private, sealed):
            r = self.client.get(self.url(post))
            self.assertSentToLogin(r)
        self.assertSentToLogin(self.client.get(reverse('post:post-detail', args=[999999])))

    def test_suspended_author_has_no_preview(self):
        post = Post.objects.create(author=self.author, body='bonjour')
        Account.objects.filter(pk=self.author.pk).update(is_active=False)
        self.assertSentToLogin(self.client.get(self.url(post)))

    def test_member_still_gets_the_full_page(self):
        post = Post.objects.create(author=self.author, body='bonjour')
        self.client.force_login(self.author)
        r = self.client.get(self.url(post))
        self.assertEqual(r.status_code, 200)
        self.assertTemplateUsed(r, 'post/post_detail.html')


class OpenInAppTests(TestCase):
    def setUp(self):
        self.author = Account.objects.create_user(email='b@example.com', username='auteur2', password='x')
        self.post = Post.objects.create(author=self.author, body='bonjour')
        self.url = reverse('post:post-detail', args=[self.post.pk])

    def test_iphone_banner_and_no_android_button_by_default(self):
        html = self.client.get(self.url).content.decode()
        self.assertIn('apple-itunes-app', html)
        self.assertNotIn('intent://', html)

    def test_android_browser_gets_open_in_app_link(self):
        html = self.client.get(self.url, HTTP_USER_AGENT='Mozilla/5.0 (Linux; Android 14) Chrome/120').content.decode()
        self.assertIn('intent://', html)
        self.assertIn('package=com.vazimba.io', html)

    def test_inside_the_app_no_store_prompts(self):
        html = self.client.get(self.url, HTTP_USER_AGENT='Mozilla/5.0 (Linux; Android 14) VazimbaApp/1.5 Android').content.decode()
        self.assertNotIn('intent://', html)
        self.assertNotIn('apple-itunes-app', html)

    def test_association_files(self):
        r = self.client.get('/.well-known/apple-app-site-association')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/json')
        self.assertIn('com.vazimba.io', r.content.decode())
        self.assertEqual(self.client.get('/.well-known/assetlinks.json').status_code, 404)
        with self.settings(ANDROID_APP_SHA256=['AA:BB']):
            r = self.client.get('/.well-known/assetlinks.json')
            self.assertEqual(r.status_code, 200)
            self.assertIn('AA:BB', r.content.decode())


class ShareMeasureTests(TestCase):
    def setUp(self):
        self.author = Account.objects.create_user(email='c@example.com', username='auteur3', password='x')
        self.post = Post.objects.create(author=self.author, body='bonjour')
        self.url = reverse('post:post-detail', args=[self.post.pk])

    def count(self, key):
        from personal.models import DailyCounter
        return DailyCounter.total(key, timezone.localdate(), timezone.localdate())

    def test_visitor_counted_once_and_bots_ignored(self):
        self.client.get(self.url, HTTP_USER_AGENT='facebookexternalhit/1.1')
        self.assertEqual(self.count('share_view'), 0)
        ua = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Safari/604.1'
        self.client.get(self.url, HTTP_USER_AGENT=ua)
        self.client.get(self.url, HTTP_USER_AGENT=ua)
        self.assertEqual(self.count('share_view'), 1)

    def test_signup_after_preview_is_counted(self):
        ua = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Safari/604.1'
        self.client.get(self.url, HTTP_USER_AGENT=ua)
        r = self.client.post(reverse('register'), {
            'email': 'nouveau@example.com', 'username': 'nouveau', 'region': 'fr',
            'password1': 'Un-mot-de-passe-long-42', 'password2': 'Un-mot-de-passe-long-42',
            'accept_terms': 'on',
        }, HTTP_USER_AGENT=ua)
        self.assertTrue(Account.objects.filter(username='nouveau').exists(), r.content.decode()[:300])
        self.assertEqual(self.count('share_signup'), 1)


class OtherPagesPreviewTagsTests(TestCase):
    def test_profile_and_group_pages_carry_preview_tags(self):
        from group.models import Group
        user = Account.objects.create_user(email='d@example.com', username='profil', password='x')
        group = Group.objects.create(name='Randonneurs', creator=user, description='Sorties du dimanche')
        for url, expected in ((reverse('account:view', args=[user.pk]), 'profil'),
                              (reverse('group:detail', args=[group.slug]), 'Randonneurs')):
            html = self.client.get(url).content.decode()
            self.assertIn('property="og:title" content="%s' % expected, html)
            self.assertIn('property="og:image"', html)
