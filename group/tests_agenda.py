from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from account.models import Account
from group.models import Group, GroupEvent, GroupMembership


class AgendaTests(TestCase):
    """L'agenda montre les événements à venir des groupes publics et de ceux dont on est membre."""

    def setUp(self):
        self.owner = Account.objects.create_user(email='ag1@test.mg', username='ag1', password='x12345678')
        self.me = Account.objects.create_user(email='ag2@test.mg', username='ag2', password='x12345678')
        self.public = Group.objects.create(name='Chorale', creator=self.owner)
        self.private = Group.objects.create(name='Cercle fermé', creator=self.owner, privacy=Group.PRIVATE)
        soon = timezone.now() + timedelta(days=2)
        GroupEvent.objects.create(group=self.public, organizer=self.owner, title='Concert du samedi', event_date=soon)
        GroupEvent.objects.create(group=self.private, organizer=self.owner, title='Réunion interne', event_date=soon)
        GroupEvent.objects.create(group=self.public, organizer=self.owner, title='Fête passée',
                                  event_date=timezone.now() - timedelta(days=3))

    def test_visitor_and_member_views(self):
        html = self.client.get(reverse('group:events')).content.decode()
        self.assertIn('Concert du samedi', html)
        self.assertNotIn('Réunion interne', html)
        self.assertNotIn('Fête passée', html)
        self.client.force_login(self.me)
        self.assertNotIn('Réunion interne', self.client.get(reverse('group:events')).content.decode())
        GroupMembership.objects.create(group=self.private, user=self.me)
        html = self.client.get(reverse('group:events')).content.decode()
        self.assertIn('Réunion interne', html)
        self.assertIn('data-ev-attend', html)
        # Onglet « J'y participe »
        ev = GroupEvent.objects.get(title='Réunion interne')
        ev.attendees.add(self.me)
        html = self.client.get(reverse('group:events') + '?tab=mine').content.decode()
        self.assertIn('Réunion interne', html)
        self.assertNotIn('Concert du samedi', html)
