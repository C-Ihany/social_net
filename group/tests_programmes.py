import datetime
import zoneinfo

from django.test import TestCase
from django.urls import reverse

from account.models import Account
from group.models import Group, PageProgram, program_grid


class ProgramGridTests(TestCase):
    """Page d'une chaîne de télévision ou d'une radio : grille des programmes."""

    def setUp(self):
        self.owner = Account.objects.create_user(email='tv1@test.mg', username='tv1', password='x12345678')
        self.fan = Account.objects.create_user(email='tv2@test.mg', username='tv2', password='x12345678')
        self.page = Group.objects.create(name='Radio Demo', creator=self.owner, kind=Group.KIND_PAGE,
                                         category=Group.CAT_MEDIA, tz='Indian/Antananarivo')
        from group.models import GroupMembership
        GroupMembership.objects.create(group=self.page, user=self.owner, role=GroupMembership.ADMIN)
        self.url = reverse('group:programs', args=[self.page.slug])

    def _at(self, weekday, hour, minute=0):
        # 2026-12-28 est un lundi
        return datetime.datetime(2026, 12, 28 + weekday, hour, minute, tzinfo=zoneinfo.ZoneInfo('Indian/Antananarivo'))

    def test_owner_fills_grid_on_several_days(self):
        self.client.force_login(self.owner)
        self.client.post(self.url, {'title': 'Matinale', 'start': '06:00', 'end': '09:00', 'days': ['0', '1', '2', '3', '4']})
        self.client.post(self.url, {'title': 'Journal', 'start': '12:30', 'days': ['0']})
        self.assertEqual(self.page.programs.count(), 6)
        # corriger une émission
        slot = self.page.programs.get(title='Journal')
        self.client.post(self.url, {'id': slot.pk, 'title': 'Journal de midi', 'start': '12:00', 'days': ['0']})
        slot.refresh_from_db()
        self.assertEqual((slot.title, slot.start), ('Journal de midi', datetime.time(12, 0)))
        self.assertEqual(self.page.programs.count(), 6)
        self.client.post(self.url, {'action': 'delete', 'id': slot.pk})
        self.assertEqual(self.page.programs.count(), 5)
        # il manque le jour : rien n'est créé
        self.client.post(self.url, {'title': 'Sans jour', 'start': '10:00'})
        self.assertEqual(self.page.programs.count(), 5)

    def test_only_the_page_manager(self):
        self.client.force_login(self.fan)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, {'title': 'x', 'start': '10:00', 'days': ['0']}).status_code, 403)
        other = Group.objects.create(name='Atelier', creator=self.owner, kind=Group.KIND_PAGE)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(reverse('group:programs', args=[other.slug])).status_code, 403)

    def test_now_and_next(self):
        make = lambda day, start, end, title: PageProgram.objects.create(
            group=self.page, weekday=day, start=start, end=end, title=title)
        make(0, datetime.time(6, 0), datetime.time(9, 0), 'Matinale')
        make(0, datetime.time(12, 0), None, 'Journal')
        make(0, datetime.time(13, 0), None, 'Musique')
        make(0, datetime.time(22, 0), datetime.time(1, 0), 'Nuit')
        make(1, datetime.time(6, 0), datetime.time(9, 0), 'Matinale du mardi')
        grid = program_grid(self.page, self._at(0, 7))
        self.assertEqual((grid['now'].title, grid['next'].title), ('Matinale', 'Journal'))
        grid = program_grid(self.page, self._at(0, 10))                 # entre deux émissions
        self.assertEqual((grid['now'], grid['next'].title), (None, 'Journal'))
        self.assertEqual(program_grid(self.page, self._at(0, 12, 30))['now'].title, 'Journal')   # sans heure de fin
        self.assertEqual(program_grid(self.page, self._at(0, 23))['now'].title, 'Nuit')
        grid = program_grid(self.page, self._at(1, 0, 30))              # après minuit : la veille déborde
        self.assertEqual((grid['now'].title, grid['next'].title), ('Nuit', 'Matinale du mardi'))

    def test_page_shows_grid_and_stream(self):
        PageProgram.objects.create(group=self.page, weekday=0, start=datetime.time(6, 0), title='Matinale')
        self.page.stream_url, self.page.stream_kind = 'https://flux.example/radio.mp3', 'audio'
        self.page.save()
        html = self.client.get(reverse('group:detail', args=[self.page.slug])).content.decode()
        self.assertIn('data-tab="programs"', html)
        self.assertIn('Matinale', html)
        self.assertIn('<audio', html)
        plain = Group.objects.create(name='Peintre', creator=self.owner, kind=Group.KIND_PAGE)
        self.assertNotIn('data-tab="programs"', self.client.get(reverse('group:detail', args=[plain.slug])).content.decode())

    def test_stream_must_be_https_with_a_kind(self):
        from group.forms import PageForm
        base = {'name': 'Radio Demo', 'category': 'media', 'description': '', 'comments_open': 'on'}
        self.assertFalse(PageForm(dict(base, stream_url='http://flux.example/a.mp3', stream_kind='audio'), instance=self.page).is_valid())
        self.assertFalse(PageForm(dict(base, stream_url='https://flux.example/a.mp3'), instance=self.page).is_valid())
        self.assertTrue(PageForm(dict(base, stream_url='https://flux.example/a.mp3', stream_kind='audio'), instance=self.page).is_valid())
