"""
Corrections de l'audit 2026-11 (fil) : brouillons publiables, capsules temporelles
réellement scellées, tendances sans fuite, carte de post commune.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from account.models import UserBlock
from group.models import Group, GroupMembership
from .models import Post, Repost
from .views import get_trending_hashtags

User = get_user_model()

STATIC = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
SECRET = 'motsecretdelacapsule'


@override_settings(STORAGES=STATIC)
class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.me = User.objects.create_user(email='me@test.mg', username='me', password='x')
        self.other = User.objects.create_user(email='o@test.mg', username='other', password='x')
        self.client.force_login(self.me)


class DraftTests(Base):
    def test_publish_now_keeps_body_and_publishes(self):
        post = Post.objects.create(author=self.me, title='Brouillon', body='<p>corps</p>', status='draft')
        r = self.client.post(reverse('post:publish-draft', args=[post.pk]))
        self.assertRedirects(r, reverse('post:post-detail', args=[post.pk]), fetch_redirect_response=False)
        post.refresh_from_db()
        self.assertEqual(post.status, 'published')
        self.assertEqual(post.body, '<p>corps</p>')

    def test_publish_is_owner_only_and_post_only(self):
        post = Post.objects.create(author=self.other, title='x', body='y', status='draft')
        self.assertEqual(self.client.post(reverse('post:publish-draft', args=[post.pk])).status_code, 404)
        mine = Post.objects.create(author=self.me, title='x', body='y', status='draft')
        self.assertEqual(self.client.get(reverse('post:publish-draft', args=[mine.pk])).status_code, 405)
        post.refresh_from_db()
        self.assertEqual(post.status, 'draft')

    def test_edit_form_can_publish_a_draft(self):
        post = Post.objects.create(author=self.me, title='B', body='corps', status='draft')
        self.client.post(reverse('post:edit-post', args=[post.pk]), {'title': 'B', 'body': 'corps'})
        post.refresh_from_db()
        self.assertEqual(post.status, 'draft')
        self.client.post(reverse('post:edit-post', args=[post.pk]), {'title': 'B', 'body': 'corps', 'action': 'publish'})
        post.refresh_from_db()
        self.assertEqual(post.status, 'published')

    def test_drafts_page_and_delete_now(self):
        post = Post.objects.create(author=self.me, title='B', body='corps', status='draft')
        html = self.client.get(reverse('post:mes-brouillons')).content.decode()
        self.assertIn(reverse('post:publish-draft', args=[post.pk]), html)
        self.assertNotIn('name="action" value="publish"', html)
        r = self.client.post(reverse('post:delete-post-now', args=[post.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertFalse(Post.objects.filter(pk=post.pk).exists())
        theirs = Post.objects.create(author=self.other, title='x', body='y')
        self.assertEqual(self.client.post(reverse('post:delete-post-now', args=[theirs.pk])).status_code, 404)

    def test_add_post_ajax_returns_redirect(self):
        r = self.client.post(reverse('post:addPost'), {'title': 'T', 'body': 'b', 'ajax': '1', 'action': 'draft'})
        self.assertEqual(r.json()['redirect'], reverse('post:mes-brouillons'))


class VintanaSealTests(Base):
    def _capsule(self, **kw):
        data = dict(author=self.other, title='Pour plus tard', post_type=Post.VINTANA,
                    body='<div class="vintana-body"><p>%s #scelle</p></div>' % SECRET,
                    reveal_date=timezone.now() + timedelta(days=30))
        data.update(kw)
        return Post.objects.create(**data)

    def test_detail_page_does_not_reveal(self):
        post = self._capsule()
        r = self.client.get(reverse('post:post-detail', args=[post.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(SECRET, r.content.decode())
        self.assertIn('pc-vintana-locked', r.content.decode())
        # … même pour son auteur
        self.client.force_login(self.other)
        self.assertNotIn(SECRET, self.client.get(reverse('post:post-detail', args=[post.pk])).content.decode())

    def test_revealed_capsule_is_readable(self):
        post = self._capsule(reveal_date=timezone.now() - timedelta(minutes=1))
        self.assertIn(SECRET, self.client.get(reverse('post:post-detail', args=[post.pk])).content.decode())

    def test_hashtag_search_and_trends_skip_sealed(self):
        self._capsule()
        self.assertNotIn(SECRET, self.client.get(reverse('post:hashtag', args=['scelle'])).content.decode())
        r = self.client.get(reverse('recherche'), {'q': SECRET})
        self.assertNotIn('Pour plus tard', r.content.decode())
        tags = get_trending_hashtags(limit=25, hours=24, with_preview=True)
        self.assertFalse([t for t in tags if t['slug'] == 'scelle'])

    def test_creation_pages_are_gone(self):
        # Pages de création retirées : les anciens noms de route renvoient à « Créer un post »
        for name in ('post:kabary-create', 'post:vintana-create'):
            r = self.client.get(reverse(name))
            self.assertRedirects(r, reverse('post:addPost'), fetch_redirect_response=False)
            self.assertEqual(self.client.post(reverse(name), {'message': 'x', 'vato': 'x'}).status_code, 302)
        self.assertFalse(Post.objects.filter(post_type__in=[Post.VINTANA, Post.KABARY]).exists())

    def test_old_capsule_and_speech_keep_working_with_new_labels(self):
        self._capsule(title='Capsule Vintana', author=self.other)
        Post.objects.create(author=self.other, title='Mon discours', post_type=Post.KABARY,
                            body='<div class="kbr-body"><div class="kbr-section"><p>Bonjour</p></div></div>')
        from friend.models import FriendList
        fl, _c = FriendList.objects.get_or_create(user=self.me)
        fl.friends.add(self.other)
        html = self.client.get(reverse('post:post-view') + '?tab=feed').content.decode()
        self.assertIn('Capsule temporelle', html)
        self.assertIn('pc-vintana-locked', html)
        self.assertIn('kbr-body', html)
        self.assertNotIn('Capsule Vintana', html)
        # (le menu « Créer » de base.html cite encore Kabary : hors de ce module)
        feed = html.split('id="cb-post-list-anchor"')[1].split('feed-right-col')[0]
        self.assertNotIn('Kabary', feed)
        self.assertNotIn('Vintana', feed)


class TrendsLeakTests(Base):
    def test_drafts_and_private_groups_are_not_trending(self):
        Post.objects.create(author=self.other, title='t', body='brouillon #fuitebrouillon', status='draft')
        g = Group.objects.create(name='Privé', creator=self.other, privacy=Group.PRIVATE)
        GroupMembership.objects.create(user=self.other, group=g, role=GroupMembership.ADMIN)
        Post.objects.create(author=self.other, title='t', body='secret #fuitegroupe', group=g)
        Post.objects.create(author=self.other, title='t', body='public #visible')
        slugs = {t['slug'] for t in get_trending_hashtags(limit=25, hours=24, with_preview=True)}
        self.assertIn('visible', slugs)
        self.assertNotIn('fuitebrouillon', slugs)
        self.assertNotIn('fuitegroupe', slugs)
        self.assertEqual(self.client.get(reverse('post:tendances')).status_code, 200)


class SharedCardTests(Base):
    def setUp(self):
        super().setUp()
        self.post = Post.objects.create(author=self.other, title='Bonjour', body='<p>texte #salut</p>')

    def test_detail_and_hashtag_use_the_shared_card(self):
        for url in (reverse('post:post-detail', args=[self.post.pk]), reverse('post:hashtag', args=['salut'])):
            html = self.client.get(url).content.decode()
            self.assertIn('id="post-%d"' % self.post.pk, html)
            self.assertIn('window.VZ_CARD', html)
            self.assertIn('vzPostMenu(this)', html)
            self.assertNotIn('/view/', html)                 # ancienne adresse de profil inexistante
            self.assertNotIn('reaction_type', html)          # mauvais nom de paramètre
            self.assertNotIn('SOCIAL NET', html)

    def test_reaction_parameter_and_toggle(self):
        url = reverse('post:react-post')
        r = self.client.post(url, {'post_id': self.post.pk, 'reaction': 'heart'})
        self.assertEqual(r.json()['user_reaction'], 'heart')
        r = self.client.post(url, {'post_id': self.post.pk, 'reaction': 'heart'})
        self.assertIsNone(r.json()['user_reaction'])
        self.assertEqual(self.client.post(url, {'post_id': 'abc', 'reaction': 'like'}).status_code, 404)

    def test_feed_knows_my_reposts(self):
        from friend.models import FriendList
        fl, _c = FriendList.objects.get_or_create(user=self.me)
        fl.friends.add(self.other)
        Repost.objects.create(user=self.me, post=self.post)
        html = self.client.get(reverse('post:post-view') + '?tab=feed').content.decode()
        self.assertIn('data-reposted="1"', html)
        self.assertNotIn('>groupe<', html)
        self.assertNotIn('href="#"', html.split('rsb-footer-links')[1].split('</div>')[0])

    def test_card_script_is_centralised(self):
        from pathlib import Path
        from django.conf import settings
        js = (Path(settings.BASE_DIR) / 'static' / 'js' / 'vz-post-card.js').read_text()
        for name in ('window.sendReaction', 'window.submitComment', 'window.submitReply',
                     'window.deleteComment', 'window.vzPostDelete', 'reaction: reactionType'):
            self.assertIn(name, js)
        html = self.client.get(reverse('post:post-view') + '?tab=feed').content.decode()
        self.assertNotIn('function sendReaction', html)
        self.assertNotIn('rwOpen', html)

    def test_mentions_hide_blocked_and_inactive(self):
        User.objects.create_user(email='z1@test.mg', username='zed_ok', password='x')
        blocked = User.objects.create_user(email='z2@test.mg', username='zed_bloque', password='x')
        off = User.objects.create_user(email='z3@test.mg', username='zed_off', password='x')
        off.is_active = False
        off.save(update_fields=['is_active'])
        UserBlock.objects.create(blocker=self.me, blocked=blocked)
        names = {u['username'] for u in self.client.get(reverse('post:mention-autocomplete'), {'q': 'zed'}).json()['users']}
        self.assertEqual(names, {'zed_ok'})

    def test_product_picker_has_no_broken_onclick(self):
        html = self.client.get(reverse('post:addPost')).content.decode()
        self.assertNotIn('JSON.stringify(p.ref)', html)
        self.assertIn("item.getAttribute('data-ref')", html)


class PagesRenderTests(Base):
    def test_pages_render(self):
        Post.objects.create(author=self.me, title='B', body='corps', status='draft')
        mine = Post.objects.create(author=self.me, title='À moi', body='x')
        names = ['post:mes-brouillons', 'post:mes-favoris-posts', 'post:tendances', 'post:addPost',
                 'post:video-feed', 'post:index', 'recherche']
        for name in names:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(reverse('recherche'), {'q': 'moi'}).status_code, 200)
        self.assertEqual(self.client.get(reverse('post:edit-post', args=[mine.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('post:delete-post', args=[mine.pk])).status_code, 200)


class NearbyTabTests(Base):
    """Onglet « près de chez moi » : pays où l'on vit, ou pays d'origine pour la diaspora."""
    def test_diaspora_member_sees_origin_country(self):
        me = self.me
        me.region, me.origin_country = 'diaspora', 'sn'
        me.save(update_fields=['region', 'origin_country'])
        cousin = User.objects.create_user(email='c@test.mg', username='cousin', password='x')
        cousin.region, cousin.origin_country = 'diaspora', 'sn'
        cousin.save(update_fields=['region', 'origin_country'])
        Post.objects.create(author=self.other, title='Depuis Dakar', body='x', region='sn')
        Post.objects.create(author=cousin, title='Diaspora du Sénégal', body='x', region='diaspora')
        Post.objects.create(author=self.other, title='Depuis Nairobi', body='x', region='ke')
        Post.objects.create(author=self.other, title='Autre diaspora', body='x', region='diaspora')
        html = self.client.get(reverse('post:post-view') + '?tab=region').content.decode()
        self.assertIn('Depuis Dakar', html)
        self.assertIn('Diaspora du Sénégal', html)
        self.assertNotIn('Depuis Nairobi', html)
        self.assertNotIn('Autre diaspora', html)
        self.assertIn('?tab=region', html)          # l'onglet est proposé

    def test_resident_sees_own_country_only(self):
        self.me.region = 'ke'
        self.me.save(update_fields=['region'])
        Post.objects.create(author=self.other, title='Depuis Dakar', body='x', region='sn')
        Post.objects.create(author=self.other, title='Depuis Nairobi', body='x', region='ke')
        html = self.client.get(reverse('post:post-view') + '?tab=region').content.decode()
        self.assertIn('Depuis Nairobi', html)
        self.assertNotIn('Depuis Dakar', html)

    def test_no_tab_without_location(self):
        html = self.client.get(reverse('post:post-view') + '?tab=feed').content.decode()
        self.assertNotIn('?tab=region', html)


class EditedMarkTests(TestCase):
    """Un post publié puis corrigé porte la mention « Modifié » ; seul son auteur le corrige."""

    def setUp(self):
        from account.models import Account
        self.me = Account.objects.create_user(email='ed1@test.mg', username='ed1', password='x12345678')
        self.other = Account.objects.create_user(email='ed2@test.mg', username='ed2', password='x12345678')
        self.post = Post.objects.create(author=self.me, title='', body='avant')

    def test_edit_marks_post(self):
        self.client.force_login(self.me)
        url = reverse('post:edit-post', args=[self.post.pk])
        self.client.post(url, {'title': '', 'body': 'avant'})
        self.post.refresh_from_db()
        self.assertIsNone(self.post.edited_at)          # rien n'a changé
        self.client.post(url, {'title': '', 'body': 'après'})
        self.post.refresh_from_db()
        self.assertEqual(self.post.body, 'après')
        self.assertIsNotNone(self.post.edited_at)
        html = self.client.get(reverse('post:post-detail', args=[self.post.pk])).content.decode()
        self.assertIn('pc-edited', html)

    def test_draft_not_marked(self):
        draft = Post.objects.create(author=self.me, body='b', status=Post.STATUS_DRAFT)
        self.client.force_login(self.me)
        self.client.post(reverse('post:edit-post', args=[draft.pk]), {'title': '', 'body': 'c', 'action': 'publish'})
        draft.refresh_from_db()
        self.assertEqual(draft.status, Post.STATUS_PUBLISHED)
        self.assertIsNone(draft.edited_at)

    def test_other_member_cannot_edit_or_delete(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(reverse('post:edit-post', args=[self.post.pk]), {'body': 'x'}).status_code, 403)
        self.assertEqual(self.client.post(reverse('post:delete-post-now', args=[self.post.pk])).status_code, 404)
        self.post.refresh_from_db()
        self.assertEqual(self.post.body, 'avant')


class ReactionRaceTests(TestCase):
    """Deux appuis simultanés sur « J'aime » ne provoquent plus d'erreur 500."""

    def test_duplicate_create_is_absorbed(self):
        from unittest import mock
        from account.models import Account
        from .models import Reaction
        me = Account.objects.create_user(email='rx@test.mg', username='rx', password='x12345678')
        post = Post.objects.create(author=me, body='x')
        Reaction.objects.create(post=post, user=me, reaction_type='like')
        self.client.force_login(me)
        # La première lecture ne voit pas encore la réaction de l'autre requête
        with mock.patch.object(Reaction.objects, 'get', side_effect=Reaction.DoesNotExist):
            r = self.client.post(reverse('post:react-post'), {'post_id': post.pk, 'reaction': 'heart'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Reaction.objects.filter(post=post, user=me).count(), 1)
        self.assertEqual(Reaction.objects.get(post=post, user=me).reaction_type, 'heart')


class PollTests(TestCase):
    def setUp(self):
        from account.models import Account
        self.me = Account.objects.create_user(email='pl1@test.mg', username='pl1', password='x12345678')
        self.other = Account.objects.create_user(email='pl2@test.mg', username='pl2', password='x12345678')
        self.client.force_login(self.me)

    def test_create_vote_and_change(self):
        from .models import PollVote, poll_state
        self.client.post(reverse('post:addPost'), {'title': '', 'body': 'Thé ou café ?', 'action': 'publish',
                                                   'poll_option': ['Thé', 'Café', '', '']})
        post = Post.objects.get(author=self.me)
        self.assertTrue(post.has_poll)
        tea, coffee = post.poll_options.all()
        html = self.client.get(reverse('post:post-detail', args=[post.pk])).content.decode()
        self.assertIn('pc-poll__opt', html)
        r = self.client.post(reverse('post:poll-vote'), {'post_id': post.pk, 'option_id': tea.pk})
        self.assertEqual(r.json()['mine'], tea.pk)
        self.client.post(reverse('post:poll-vote'), {'post_id': post.pk, 'option_id': coffee.pk})   # change d'avis
        self.client.force_login(self.other)
        r = self.client.post(reverse('post:poll-vote'), {'post_id': post.pk, 'option_id': coffee.pk})
        self.assertEqual(PollVote.objects.count(), 2)
        state = poll_state(post, self.other)
        self.assertEqual([o['count'] for o in state['options']], [0, 2])
        self.assertEqual(state['options'][1]['pct'], 100)
        self.assertEqual(self.client.post(reverse('post:poll-vote'), {'post_id': post.pk, 'option_id': 999999}).status_code, 400)

    def test_single_answer_is_not_a_poll(self):
        self.client.post(reverse('post:addPost'), {'title': '', 'body': 'x', 'action': 'publish', 'poll_option': ['Seule']})
        self.assertFalse(Post.objects.get(author=self.me).has_poll)
