"""Pages : la vitrine d'un artiste ou d'un spécialiste — lui seul publie, on s'abonne d'un clic."""
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from account.models import Account
from group.models import Group, GroupMembership
from post.models import Post


def member(name):
    return Account.objects.create_user(email=f'{name}@example.com', username=name, password='x-Pass-1234')


class PageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.artist, self.fan, self.other = member('artiste'), member('fan'), member('autre')
        self.client.force_login(self.artist)
        self.client.post(reverse('group:page-create'), {'name': 'Atelier Soa', 'category': 'art',
                                                        'description': 'Peintures', 'comments_open': 'on'})
        self.page = Group.objects.get(name='Atelier Soa')

    def follow(self, user):
        self.client.force_login(user)
        return self.client.post(reverse('group:join', args=[self.page.slug]))

    def test_creation_makes_a_public_page_run_by_its_creator(self):
        self.assertTrue(self.page.is_page)
        self.assertEqual(self.page.privacy, Group.PUBLIC)
        self.assertEqual(self.page.creator, self.artist)
        self.assertTrue(GroupMembership.objects.filter(group=self.page, user=self.artist, role='admin').exists())

    def test_page_cannot_be_made_private_through_the_form(self):
        self.client.post(reverse('group:edit', args=[self.page.slug]),
                         {'name': 'Atelier Soa', 'category': 'art', 'privacy': 'private', 'comments_open': 'on'})
        self.page.refresh_from_db()
        self.assertEqual(self.page.privacy, Group.PUBLIC)

    def test_reserved_slug_is_never_given(self):
        self.client.post(reverse('group:page-create'), {'name': 'Pages', 'comments_open': 'on'})
        self.assertNotEqual(Group.objects.get(name='Pages').slug, 'pages')

    def test_page_limit(self):
        for i in range(6):
            self.client.post(reverse('group:page-create'), {'name': f'Page {i}', 'comments_open': 'on'})
        self.assertEqual(Group.objects.filter(kind='page', creator=self.artist).count(), 5)

    def test_following_is_immediate_and_reversible(self):
        self.follow(self.fan)
        self.assertTrue(GroupMembership.objects.filter(group=self.page, user=self.fan, role='member').exists())
        self.client.post(reverse('group:leave', args=[self.page.slug]))
        self.assertFalse(GroupMembership.objects.filter(group=self.page, user=self.fan).exists())

    def test_only_the_creator_publishes(self):
        self.follow(self.fan)
        r = self.client.post(reverse('group:add-post', args=[self.page.slug]), {'body': 'Je squatte'})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Post.objects.filter(group=self.page).exists())
        self.client.force_login(self.artist)
        self.client.post(reverse('group:add-post', args=[self.page.slug]), {'body': 'Nouvelle toile'})
        self.assertEqual(Post.objects.get(group=self.page).author, self.artist)

    def test_followers_cannot_create_events_and_nobody_is_added_by_force(self):
        self.follow(self.fan)
        r = self.client.post(reverse('group:event-create', args=[self.page.slug]),
                             {'title': 'Fête', 'event_date': '2030-01-01T10:00'})
        self.assertEqual(r.status_code, 403)
        self.client.force_login(self.artist)
        r = self.client.post(reverse('group:invite-member', args=[self.page.slug]), {'user_id': self.other.pk})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(GroupMembership.objects.filter(group=self.page, user=self.other).exists())

    def test_page_shows_composer_to_its_creator_only(self):
        html = self.client.get(reverse('group:detail', args=[self.page.slug])).content.decode()
        self.assertIn('id="gd-post-body"', html)
        self.follow(self.fan)
        html = self.client.get(reverse('group:detail', args=[self.page.slug])).content.decode()
        self.assertNotIn('id="gd-post-body"', html)
        self.assertIn('Abonné', html)

    def test_followers_list_is_for_the_creator_only(self):
        self.follow(self.fan)
        self.client.force_login(self.other)
        html = self.client.get(reverse('group:detail', args=[self.page.slug])).content.decode()
        self.assertNotIn('title="fan"', html)
        self.client.force_login(self.artist)
        html = self.client.get(reverse('group:detail', args=[self.page.slug])).content.decode()
        self.assertIn('fan', html)

    def test_page_posts_reach_followers_feed(self):
        Post.objects.create(author=self.artist, group=self.page, title='', body='Vernissage samedi')
        self.client.force_login(self.fan)
        self.assertNotIn('Vernissage samedi', self.client.get('/feed/?tab=feed', follow=True).content.decode())
        self.follow(self.fan)
        self.assertIn('Vernissage samedi', self.client.get('/feed/?tab=feed', follow=True).content.decode())

    def test_closed_comments(self):
        post = Post.objects.create(author=self.artist, group=self.page, title='', body='Toile')
        self.page.comments_open = False
        self.page.save()
        self.follow(self.fan)
        r = self.client.post(reverse('post:add-comment', args=[post.pk]), {'body': 'Bravo'})
        self.assertEqual(r.status_code, 403)
        html = self.client.get(reverse('group:detail', args=[self.page.slug])).content.decode()
        self.assertIn('pc-comments-closed', html)
        self.client.force_login(self.artist)
        r = self.client.post(reverse('post:add-comment', args=[post.pk]), {'body': 'Merci à tous'})
        self.assertNotEqual(r.status_code, 403)

    def test_open_comments_by_default(self):
        post = Post.objects.create(author=self.artist, group=self.page, title='', body='Toile')
        self.client.force_login(self.fan)
        r = self.client.post(reverse('post:add-comment', args=[post.pk]), {'body': 'Bravo'})
        self.assertNotEqual(r.status_code, 403)

    def test_directories_are_separate(self):
        Group.objects.create(name='Club de lecture', creator=self.other)
        pages = self.client.get(reverse('group:page-list')).content.decode()
        groups = self.client.get(reverse('group:list')).content.decode()
        self.assertIn('Atelier Soa', pages)
        self.assertNotIn('Club de lecture', pages)
        self.assertIn('Club de lecture', groups)
        self.assertNotIn('Atelier Soa', groups)

    def test_page_list_is_public_and_creation_needs_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse('group:page-list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('group:detail', args=[self.page.slug])).status_code, 200)
        self.assertEqual(self.client.get(reverse('group:page-create')).status_code, 302)

    def test_groups_still_let_members_publish(self):
        club = Group.objects.create(name='Club', creator=self.other)
        GroupMembership.objects.create(group=club, user=self.fan)
        self.client.force_login(self.fan)
        self.client.post(reverse('group:add-post', args=[club.slug]), {'body': 'Bonjour le club'})
        self.assertTrue(Post.objects.filter(group=club, author=self.fan).exists())

    def test_profile_links_to_the_members_pages(self):
        html = self.client.get(reverse('account:view', args=[self.artist.pk])).content.decode()
        self.assertIn(reverse('group:detail', args=[self.page.slug]), html)

    def test_follower_count_leaves_the_creator_out_and_shows_on_buttons(self):
        self.follow(self.fan)
        self.client.force_login(self.other)
        html = self.client.get(reverse('group:detail', args=[self.page.slug])).content.decode()
        self.assertIn('data-follow-count>1<', html)
        listing = self.client.get(reverse('group:page-list')).content.decode()
        self.assertIn('data-follow-count>1<', listing)


class PageAvatarTests(TestCase):
    """Une page a sa propre photo de profil, distincte de celle de son créateur."""

    def setUp(self):
        cache.clear()
        self.artist = member('peintre')
        self.client.force_login(self.artist)
        self.client.post(reverse('group:page-create'), {'name': 'Galerie Bleue', 'category': 'art',
                                                        'description': 'Toiles', 'comments_open': 'on'})
        self.page = Group.objects.get(name='Galerie Bleue')

    def _png(self, name='logo.png'):
        import io
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image
        buf = io.BytesIO()
        Image.new('RGB', (40, 40), (10, 120, 200)).save(buf, 'PNG')
        return SimpleUploadedFile(name, buf.getvalue(), content_type='image/png')

    def test_without_avatar_the_creator_photo_shows(self):
        self.assertIsNone(self.page.avatar_url)
        page = self.client.get(reverse('group:detail', args=[self.page.slug]))
        self.assertContains(page, self.artist.profile_image.url)

    def test_page_takes_its_own_photo(self):
        import shutil, tempfile
        from django.test import override_settings
        tmp = tempfile.mkdtemp()
        try:
            with override_settings(MEDIA_ROOT=tmp):
                r = self.client.post(reverse('group:edit', args=[self.page.slug]), {
                    'name': 'Galerie Bleue', 'category': 'art', 'description': 'Toiles', 'comments_open': 'on',
                    'avatar': self._png()})
                self.assertEqual(r.status_code, 302)
                self.page.refresh_from_db()
                self.assertTrue(self.page.avatar_url)
                self.assertContains(self.client.get(reverse('group:detail', args=[self.page.slug])), self.page.avatar_url)
                self.assertContains(self.client.get(reverse('group:page-list')), self.page.avatar_url)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_a_fake_image_is_refused(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        r = self.client.post(reverse('group:edit', args=[self.page.slug]), {
            'name': 'Galerie Bleue', 'category': 'art', 'description': 'Toiles', 'comments_open': 'on',
            'avatar': SimpleUploadedFile('faux.png', b'pas une image', content_type='image/png')})
        self.assertEqual(r.status_code, 200)
        self.page.refresh_from_db()
        self.assertFalse(self.page.avatar)


class PageNotificationTests(TestCase):
    """Une page qui publie prévient ses abonnés, en son nom."""

    def setUp(self):
        cache.clear()
        self.artist, self.fan, self.other = member('artiste'), member('fan'), member('autre')
        self.client.force_login(self.artist)
        self.client.post(reverse('group:page-create'), {'name': 'Atelier Soa', 'comments_open': 'on'})
        self.page = Group.objects.get(name='Atelier Soa')
        GroupMembership.objects.create(group=self.page, user=self.fan, role='member')

    def publish(self, text='Nouvelle toile'):
        self.client.force_login(self.artist)
        return self.client.post(reverse('group:add-post', args=[self.page.slug]), {'body': text})

    def page_photo(self):
        # Le fichier n'existe pas sur le disque de test : on donne directement son adresse
        from unittest import mock
        return mock.patch.object(Group, 'avatar_url', new_callable=mock.PropertyMock,
                                 return_value='/media/group_avatars/soa.webp')

    def test_followers_are_told_in_the_page_name(self):
        from notification.models import Notification
        from notification.verbs import localize_verb
        self.publish()
        notif = Notification.objects.get(target=self.fan)
        self.assertEqual(notif.redirect_url, reverse('group:detail', args=[self.page.slug]))
        self.assertEqual(localize_verb(notif.verb), 'Atelier Soa a une nouvelle publication')
        self.assertNotIn('artiste', notif.verb)
        # ni le créateur ni un membre non abonné ne reçoivent rien
        self.assertFalse(Notification.objects.filter(target__in=[self.artist, self.other]).exists())

    def test_one_unread_notification_per_page(self):
        from notification.models import Notification
        self.publish('Un')
        self.publish('Deux')
        self.assertEqual(Notification.objects.filter(target=self.fan).count(), 1)
        Notification.objects.filter(target=self.fan).update(read=True)
        self.publish('Trois')
        self.assertEqual(Notification.objects.filter(target=self.fan).count(), 2)

    def test_journal_shows_the_page_and_its_photo(self):
        self.publish()
        self.client.force_login(self.fan)
        with self.page_photo():
            r = self.client.get(reverse('notification:journal'))
        self.assertContains(r, 'Atelier Soa a une nouvelle publication')
        self.assertContains(r, 'group_avatars/soa.webp')

    def test_bell_payload_uses_the_page_photo(self):
        from notification.models import Notification
        from notification.utils import LazyNotificationEncoder
        self.publish()
        with self.page_photo():
            data = LazyNotificationEncoder().serialize([Notification.objects.get(target=self.fan)])[0]
        self.assertIn('group_avatars/soa.webp', data['from']['image_url'])
        self.assertEqual(data['verb'], 'Atelier Soa a une nouvelle publication')

    def test_groups_do_not_notify_every_member(self):
        from notification.models import Notification
        self.client.force_login(self.artist)
        self.client.post(reverse('group:create'), {'name': 'Club photo', 'category': 'art', 'privacy': 'public'})
        club = Group.objects.get(name='Club photo')
        GroupMembership.objects.create(group=club, user=self.fan, role='member')
        self.client.post(reverse('group:add-post', args=[club.slug]), {'body': 'Salut'})
        self.assertFalse(Notification.objects.filter(target=self.fan).exists())
