"""Nombre de vues des publications : une vue par membre, pas pour l'auteur."""
from django.test import TestCase
from django.urls import reverse

from account.models import Account
from post.models import Post, PostView
from post.templatetags.vz_tags import vz_compact


def _user(name):
    u = Account.objects.create_user(email=f'{name}@test.mg', username=name, password='x12345678')
    u.email_verified = True
    u.save()
    return u


class PostViewsTests(TestCase):
    def setUp(self):
        self.author, self.reader = _user('auteur'), _user('lecteur')
        self.post = Post.objects.create(author=self.author, body='bonjour')
        self.secret = Post.objects.create(author=self.author, body='moi', audience=Post.AUDIENCE_PRIVATE)
        self.url = reverse('post:views')

    def _count(self, post):
        post.refresh_from_db()
        return post.view_count

    def test_one_view_per_member(self):
        self.client.force_login(self.reader)
        r = self.client.post(self.url, {'ids': f'{self.post.pk},abc,{self.post.pk}'})
        self.assertEqual(r.json()['counts'], {str(self.post.pk): 1})
        self.client.post(self.url, {'ids': str(self.post.pk)})
        self.assertEqual(self._count(self.post), 1)
        self.assertEqual(PostView.objects.count(), 1)

    def test_author_and_hidden_posts_not_counted(self):
        self.client.force_login(self.author)
        self.client.post(self.url, {'ids': str(self.post.pk)})
        self.assertEqual(self._count(self.post), 0)
        self.client.force_login(self.reader)
        self.client.post(self.url, {'ids': str(self.secret.pk)})
        self.assertEqual(self._count(self.secret), 0)

    def test_login_required_and_card_shows_count(self):
        self.assertEqual(self.client.post(self.url, {'ids': str(self.post.pk)}).status_code, 302)
        Post.objects.filter(pk=self.post.pk).update(view_count=1234)
        self.client.force_login(self.reader)
        html = self.client.get(reverse('post:post-detail', args=[self.post.pk])).content.decode()
        self.assertIn('1,2\u00a0k', html)

    def test_compact(self):
        self.assertEqual(vz_compact(999), '999')
        self.assertEqual(vz_compact(2_500_000), '2,5\u00a0M')


class ReactorsListTests(TestCase):
    """Toucher les émojis : la liste de ceux qui ont réagi."""

    def test_list_hides_blocked_and_closed_posts(self):
        from account.models import UserBlock
        from post.models import Reaction
        author, fan, other = _user('a1'), _user('fan'), _user('o1')
        post = Post.objects.create(author=author, body='x')
        Reaction.objects.create(post=post, user=fan, reaction_type='heart')
        Reaction.objects.create(post=post, user=other, reaction_type='like')
        url = reverse('post:reactions-who', args=[post.pk])
        self.client.force_login(author)
        data = self.client.get(url).json()
        self.assertEqual({r['username'] for r in data['rows']}, {'fan', 'o1'})
        self.assertEqual(data['total'], 2)
        self.assertIn('data-reactions-of="%d"' % post.pk,
                      self.client.get(reverse('post:post-detail', args=[post.pk])).content.decode())
        UserBlock.objects.create(blocker=author, blocked=other)
        self.assertEqual([r['username'] for r in self.client.get(url).json()['rows']], ['fan'])
        Post.objects.filter(pk=post.pk).update(audience='private')
        self.client.force_login(fan)
        self.assertEqual(self.client.get(url).status_code, 404)
