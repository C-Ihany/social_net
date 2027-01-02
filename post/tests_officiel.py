"""Le compte administrateur et la page officielle arrivent dans le fil de tous."""
from django.test import TestCase
from django.urls import reverse

from account.models import Account
from group.models import Group
from post.models import Post


def _user(name, **kw):
    u = Account.objects.create_user(email=f'{name}@test.mg', username=name, password='x12345678')
    u.email_verified = True
    for k, v in kw.items():
        setattr(u, k, v)
    u.save()
    return u


class OfficialFeedTests(TestCase):
    def setUp(self):
        self.admin = _user('reseau', is_superuser=True, is_staff=True, is_admin=True)
        self.member, self.other = _user('membre'), _user('quelquun')
        self.page = Group.objects.create(name='Officiel', slug='officiel', kind='page', creator=self.admin, is_official=True)
        self.plain = Group.objects.create(name='Autre page', slug='autre', kind='page', creator=self.other)
        self.club = Group.objects.create(name='Club', slug='club', kind='group', creator=self.admin)
        self.p_page = Post.objects.create(author=self.admin, group=self.page, body='annonce-page')
        self.p_own = Post.objects.create(author=self.admin, body='annonce-compte')
        self.p_private = Post.objects.create(author=self.admin, body='brouillon-perso', audience=Post.AUDIENCE_PRIVATE)
        self.p_club = Post.objects.create(author=self.admin, group=self.club, body='dans-le-club')
        self.p_plain = Post.objects.create(author=self.other, group=self.plain, body='page-ordinaire')
        self.p_other = Post.objects.create(author=self.other, body='inconnu')

    def test_everyone_gets_official_posts(self):
        self.client.force_login(self.member)
        html = self.client.get(reverse('post:post-view') + '?tab=feed').content.decode()
        self.assertIn('annonce-page', html)
        self.assertIn('annonce-compte', html)
        self.assertIn('Page officielle', html)
        for absent in ('brouillon-perso', 'dans-le-club', 'page-ordinaire', 'inconnu'):
            self.assertNotIn(absent, html)

    def test_foryou_puts_official_first(self):
        from post.foryou import ranked_feed_post_ids
        ids = ranked_feed_post_ids(self.member)
        self.assertEqual(set(ids[:2]), {self.p_page.pk, self.p_own.pk})
        self.assertNotIn(self.p_private.pk, ids)
