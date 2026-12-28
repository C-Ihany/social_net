"""Abonnements : suivre un membre sans être son ami."""
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from account.models import Account, UserBlock
from notification.models import Notification
from post.models import Follow, Post


def member(name):
    return Account.objects.create_user(email=f'{name}@example.com', username=name, password='x-Pass-1234')


class FollowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.ana, self.bob, self.cleo = member('ana'), member('bob'), member('cleo')
        self.client.force_login(self.ana)

    def toggle(self, target):
        return self.client.post(reverse('post:follow', args=[target.pk]))

    def test_follow_then_unfollow(self):
        r = self.toggle(self.bob)
        self.assertEqual(r.json(), {'ok': True, 'following': True, 'followers': 1})
        self.assertTrue(Follow.objects.filter(follower=self.ana, followed=self.bob).exists())
        r = self.toggle(self.bob)
        self.assertEqual(r.json(), {'ok': True, 'following': False, 'followers': 0})
        self.assertFalse(Follow.objects.exists())

    def test_following_is_one_way(self):
        self.toggle(self.bob)
        self.assertEqual(Follow.followed_ids(self.ana), {self.bob.pk})
        self.assertEqual(Follow.followed_ids(self.bob), set())

    def test_cannot_follow_oneself_or_unknown_or_anonymous(self):
        self.assertEqual(self.toggle(self.ana).status_code, 400)
        self.assertEqual(self.client.post(reverse('post:follow', args=[999999])).status_code, 404)
        self.assertEqual(self.client.get(reverse('post:follow', args=[self.bob.pk])).status_code, 405)
        self.client.logout()
        self.assertEqual(self.toggle(self.bob).status_code, 401)
        self.assertFalse(Follow.objects.exists())

    def test_inactive_account_cannot_be_followed(self):
        self.bob.is_active = False
        self.bob.save()
        self.assertEqual(self.toggle(self.bob).status_code, 404)

    def test_followed_member_is_notified_once(self):
        self.toggle(self.bob)
        n = Notification.objects.get(target=self.bob)
        self.assertEqual(n.from_user, self.ana)
        self.assertEqual(n.redirect_url, f'/account/{self.ana.pk}/')
        self.assertEqual(n.get_content_object_type(), 'Follow')
        self.toggle(self.bob)   # se désabonne
        self.toggle(self.bob)   # se réabonne : pas de seconde notification le même jour
        self.assertEqual(Notification.objects.filter(target=self.bob).count(), 1)

    def test_notification_text_is_translated(self):
        from notification.verbs import localize_verb
        self.assertEqual(localize_verb('ana started following you.'), 'ana s’est abonné(e) à vous')

    def test_feed_shows_posts_of_followed_members(self):
        Post.objects.create(author=self.bob, title='', body='Bonjour de Bob')
        Post.objects.create(author=self.cleo, title='', body='Bonjour de Cleo')
        page = self.client.get('/feed/?tab=feed', follow=True).content.decode()
        self.assertNotIn('Bonjour de Bob', page)
        self.toggle(self.bob)
        page = self.client.get('/feed/?tab=feed', follow=True).content.decode()
        self.assertIn('Bonjour de Bob', page)
        self.assertNotIn('Bonjour de Cleo', page)

    def test_block_refuses_and_removes_follows(self):
        self.toggle(self.bob)
        self.client.force_login(self.bob)
        self.toggle(self.ana)
        self.assertEqual(Follow.objects.count(), 2)
        self.client.post(reverse('account:block', args=[self.ana.pk]))   # Bob bloque Ana
        self.assertEqual(Follow.objects.count(), 0)
        self.client.force_login(self.ana)
        self.assertEqual(self.toggle(self.bob).status_code, 403)
        self.assertFalse(Follow.objects.exists())

    def test_blocked_member_can_still_be_unfollowed(self):
        Follow.objects.create(follower=self.ana, followed=self.bob)
        UserBlock.objects.create(blocker=self.bob, blocked=self.ana)
        self.assertEqual(self.toggle(self.bob).json()['following'], False)

    def test_profile_shows_button_and_count(self):
        Follow.objects.create(follower=self.cleo, followed=self.bob)
        html = self.client.get(reverse('account:view', args=[self.bob.pk])).content.decode()
        self.assertIn('id="profile-follow-btn"', html)
        self.assertIn('data-following="0"', html)
        self.assertIn('id="profile-followers-val">1<', html)
        self.toggle(self.bob)
        html = self.client.get(reverse('account:view', args=[self.bob.pk])).content.decode()
        self.assertIn('data-following="1"', html)
        self.assertIn('id="profile-followers-val">2<', html)

    def test_no_button_on_own_profile(self):
        html = self.client.get(reverse('account:view', args=[self.ana.pk])).content.decode()
        self.assertNotIn('id="profile-follow-btn"', html)
        self.assertIn(reverse('post:follow-lists'), html)

    def test_lists_are_personal(self):
        Follow.objects.create(follower=self.bob, followed=self.ana)
        Follow.objects.create(follower=self.ana, followed=self.cleo)
        html = self.client.get(reverse('post:follow-lists')).content.decode()
        self.assertIn('>bob<', html)
        self.assertNotIn('>cleo<', html)
        html = self.client.get(reverse('post:follow-lists') + '?tab=abonnements').content.decode()
        self.assertIn('>cleo<', html)
        self.assertNotIn('>bob<', html)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('post:follow-lists')).status_code, 302)

    def test_deleting_an_account_removes_its_follows(self):
        self.toggle(self.bob)
        self.bob.delete()
        self.assertFalse(Follow.objects.exists())

    def test_buttons_carry_the_follower_count(self):
        Follow.objects.create(follower=self.cleo, followed=self.bob)
        Follow.objects.create(follower=self.bob, followed=self.ana)
        html = self.client.get(reverse('account:view', args=[self.bob.pk])).content.decode()
        self.assertIn('data-follow-count>1<', html)
        html = self.client.get(reverse('post:follow-lists')).content.decode()   # bob me suit ; il a 1 abonné
        self.assertIn('data-follow-count>1<', html)
