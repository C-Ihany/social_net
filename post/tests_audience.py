"""« Visible par » : public, amis, moi uniquement."""
from django.contrib.auth.models import AnonymousUser
from django.test import TestCase
from django.urls import reverse

from account.models import Account
from friend.models import FriendList
from post.models import Post, PostBookmark, Repost
from post.visibility import visible_posts


def _user(name):
    u = Account.objects.create_user(email=f'{name}@test.mg', username=name, password='x12345678')
    u.email_verified = True
    u.save()
    return u


class AudienceTests(TestCase):
    def setUp(self):
        self.author, self.friend, self.other = _user('auteur'), _user('ami'), _user('autre')
        FriendList.objects.get_or_create(user=self.author)[0].friends.add(self.friend)
        FriendList.objects.get_or_create(user=self.friend)[0].friends.add(self.author)
        self.pub = Post.objects.create(author=self.author, body='public')
        self.fri = Post.objects.create(author=self.author, body='amis', audience=Post.AUDIENCE_FRIENDS)
        self.pri = Post.objects.create(author=self.author, body='moi', audience=Post.AUDIENCE_PRIVATE)

    def _seen(self, viewer):
        return set(visible_posts(Post.objects.all(), viewer).values_list('body', flat=True))

    def test_rule(self):
        self.assertEqual(self._seen(AnonymousUser()), {'public'})
        self.assertEqual(self._seen(self.other), {'public'})
        self.assertEqual(self._seen(self.friend), {'public', 'amis'})
        self.assertEqual(self._seen(self.author), {'public', 'amis', 'moi'})

    def test_detail_and_actions_closed(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse('post:post-detail', args=[self.fri.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('post:post-detail', args=[self.pri.pk])).status_code, 404)
        self.client.force_login(self.friend)
        self.assertEqual(self.client.get(reverse('post:post-detail', args=[self.fri.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('post:post-detail', args=[self.pri.pk])).status_code, 404)
        # un ami ne peut pas republier une publication réservée aux amis
        r = self.client.post(reverse('post:repost'), {'post_id': self.fri.pk})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Repost.objects.exists())

    def test_profile_lists(self):
        url = reverse('account:view', kwargs={'user_id': self.author.pk})
        self.client.force_login(self.other)
        html = self.client.get(url).content.decode()
        self.assertIn(f'id="post-{self.pub.pk}"', html)
        self.assertNotIn(f'id="post-{self.fri.pk}"', html)
        self.client.force_login(self.friend)
        html = self.client.get(url).content.decode()
        self.assertIn(f'id="post-{self.fri.pk}"', html)
        self.assertNotIn(f'id="post-{self.pri.pk}"', html)

    def test_create_with_audience(self):
        self.client.force_login(self.author)
        self.client.post(reverse('post:addPost'), {'title': 't', 'body': 'secret', 'audience': 'private', 'ajax': '1'})
        self.assertEqual(Post.objects.get(body='secret').audience, 'private')
        # champ absent : public
        self.client.post(reverse('post:addPost'), {'title': 't', 'body': 'ouvert', 'ajax': '1'})
        self.assertEqual(Post.objects.get(body='ouvert').audience, 'public')

    def test_edit_keeps_or_changes_audience(self):
        self.client.force_login(self.author)
        url = reverse('post:edit-post', args=[self.fri.pk])
        self.client.post(url, {'title': '', 'body': 'amis'})
        self.fri.refresh_from_db()
        self.assertEqual(self.fri.audience, 'friends')
        self.client.post(url, {'title': '', 'body': 'amis', 'audience': 'public'})
        self.fri.refresh_from_db()
        self.assertEqual(self.fri.audience, 'public')
        self.assertIsNone(self.fri.edited_at)     # pas de marque « Modifié » pour ce seul réglage

    def test_quick_change_owner_only(self):
        url = reverse('post:set-audience', args=[self.pub.pk])
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(url, {'audience': 'private'}).status_code, 404)
        self.client.force_login(self.author)
        self.assertEqual(self.client.post(url, {'audience': 'nimporte'}).status_code, 400)
        r = self.client.post(url, {'audience': 'private'})
        self.assertEqual(r.json()['icon'], 'lock')
        self.pub.refresh_from_db()
        self.assertEqual(self.pub.audience, 'private')

    def test_bookmark_disappears_when_closed(self):
        PostBookmark.objects.create(user=self.other, post=self.pub)
        self.client.force_login(self.other)
        url = reverse('post:mes-favoris-posts')
        self.assertContains(self.client.get(url), 'public')
        Post.objects.filter(pk=self.pub.pk).update(audience='private', body='ferme-xyz')
        self.assertNotContains(self.client.get(url), 'ferme-xyz')
