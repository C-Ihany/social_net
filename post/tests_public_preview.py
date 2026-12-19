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
