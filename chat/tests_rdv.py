"""Rendez-vous : proposition, réponse, partage de position et étapes du trajet."""
import datetime

from django.test import Client, TestCase, override_settings
from django.utils import timezone

from account.models import Account
from chat.models import Meetup, MeetupPosition, PrivateChatRoom, RoomChatMessage
from chat.views_rdv import distance_m
from notification.models import Notification


def mk(name):
    return Account.objects.create_user(email=f'{name}@test.mg', username=name, password='x12345678')


@override_settings(PUSH_ASYNC=False)
class RdvTests(TestCase):
    def setUp(self):
        self.a, self.b, self.c = mk('ana'), mk('ben'), mk('cat')
        self.ca, self.cb, self.cc = Client(), Client(), Client()
        self.ca.force_login(self.a); self.cb.force_login(self.b); self.cc.force_login(self.c)
        self.soon = timezone.now() + datetime.timedelta(hours=1)

    def bell(self):
        """Notifications de rendez-vous reçues par ben (hors notification de message du chat)."""
        from django.contrib.contenttypes.models import ContentType
        return Notification.objects.filter(target=self.b, content_type=ContentType.objects.get_for_model(Meetup)).count()

    def propose(self, when=None, **extra):
        data = {'user_id': self.b.pk, 'place': 'Café de la Gare', 'lat': '48.8566', 'lng': '2.3522',
                'when': when if isinstance(when, str) else (when or self.soon).isoformat()}
        data.update(extra)
        return self.ca.post('/chat/rdv/nouveau/', data)

    def accepted(self):
        self.propose()
        m = Meetup.objects.get()
        self.assertEqual(self.cb.post(f'/chat/rdv/{m.pk}/reponse/', {'action': 'accept'}).status_code, 200)
        return m

    def test_distance(self):
        self.assertAlmostEqual(distance_m(48.8566, 2.3522, 48.8566, 2.3522), 0)
        # Paris → Lyon : environ 392 km
        self.assertAlmostEqual(distance_m(48.8566, 2.3522, 45.7640, 4.8357) / 1000, 392, delta=3)

    def test_proposer_previent_l_autre_dans_la_conversation_et_la_cloche(self):
        r = self.propose()
        m = Meetup.objects.get()
        self.assertRedirects(r, f'/chat/rdv/{m.pk}/', fetch_redirect_response=False)
        self.assertEqual((m.status, m.proposed_by, m.place), (Meetup.PROPOSED, self.a, 'Café de la Gare'))
        msg = RoomChatMessage.objects.get()
        self.assertIn(f'/chat/rdv/{m.pk}/', msg.content)
        self.assertEqual(self.bell(), 1)

    def test_heure_passee_lieu_manquant_ou_coordonnees_folles_sont_refuses(self):
        self.propose(when=timezone.now() - datetime.timedelta(hours=2))
        self.propose(place='  ')
        self.propose(lat='123', lng='2')
        self.propose(when='demain')
        self.assertFalse(Meetup.objects.exists())

    def test_seul_l_autre_accepte_et_un_tiers_ne_voit_rien(self):
        self.propose()
        m = Meetup.objects.get()
        self.assertEqual(self.ca.post(f'/chat/rdv/{m.pk}/reponse/', {'action': 'accept'}).status_code, 409)
        self.assertEqual(self.cc.get(f'/chat/rdv/{m.pk}/').status_code, 404)
        self.assertEqual(self.cc.post(f'/chat/rdv/{m.pk}/reponse/', {'action': 'cancel'}).status_code, 404)
        self.assertEqual(self.cc.get(f'/chat/rdv/{m.pk}/etat/').status_code, 404)
        self.assertEqual(self.cb.post(f'/chat/rdv/{m.pk}/reponse/', {'action': 'accept'}).status_code, 200)
        m.refresh_from_db()
        self.assertEqual(m.status, Meetup.ACCEPTED)

    def test_modifier_l_heure_redemande_l_accord_de_l_autre(self):
        m = self.accepted()
        later = self.soon + datetime.timedelta(hours=2)
        self.cb.post('/chat/rdv/nouveau/', {'id': m.pk, 'place': m.place, 'lat': m.lat, 'lng': m.lng, 'when': later.isoformat()})
        m.refresh_from_db()
        self.assertEqual((m.status, m.proposed_by), (Meetup.PROPOSED, self.b))
        self.assertEqual(self.cb.post(f'/chat/rdv/{m.pk}/reponse/', {'action': 'accept'}).status_code, 409)
        self.assertEqual(self.ca.post(f'/chat/rdv/{m.pk}/reponse/', {'action': 'accept'}).status_code, 200)

    def test_pas_de_position_avant_l_accord_ni_hors_de_la_fenetre(self):
        self.propose()
        m = Meetup.objects.get()
        self.assertEqual(self.ca.post(f'/chat/rdv/{m.pk}/position/', {'lat': '48.9', 'lng': '2.3'}).status_code, 409)
        self.cb.post(f'/chat/rdv/{m.pk}/reponse/', {'action': 'accept'})
        Meetup.objects.filter(pk=m.pk).update(when=timezone.now() + datetime.timedelta(days=2))
        self.assertEqual(self.ca.post(f'/chat/rdv/{m.pk}/position/', {'lat': '48.9', 'lng': '2.3'}).status_code, 409)

    def test_etapes_du_trajet_une_seule_annonce_chacune_puis_arrivee(self):
        m = self.accepted()
        before = self.bell()
        url = f'/chat/rdv/{m.pk}/position/'
        # ~5 km, deux fois : « en route » une seule fois
        self.ca.post(url, {'lat': '48.9016', 'lng': '2.3522'})
        self.ca.post(url, {'lat': '48.9010', 'lng': '2.3522'})
        self.assertEqual(self.bell() - before, 1)
        other = self.cb.get(f'/chat/rdv/{m.pk}/etat/').json()['other']
        self.assertTrue(other['sharing'])
        self.assertAlmostEqual(other['distance'], 4940, delta=120)
        self.assertIn('lat', other)
        # ~500 m → « moins de 1 km » ; ~100 m → « moins de 200 m » ; sur place → arrivé
        self.ca.post(url, {'lat': '48.8611', 'lng': '2.3522'})
        self.ca.post(url, {'lat': '48.8575', 'lng': '2.3522'})
        self.assertEqual(self.bell() - before, 3)
        state = self.ca.post(url, {'lat': '48.8566', 'lng': '2.3523'}).json()
        self.assertTrue(state['me']['arrived'])
        self.assertEqual(self.bell() - before, 4)
        pos = MeetupPosition.objects.get(user=self.a)
        self.assertEqual((pos.lat, pos.sharing, pos.milestone), (None, False, MeetupPosition.ARRIVED))
        # L'arrivée est écrite dans la conversation ; l'autre ne voit plus de coordonnées
        self.assertTrue(RoomChatMessage.objects.filter(content__contains='arrivé').exists())
        self.assertNotIn('lat', self.cb.get(f'/chat/rdv/{m.pk}/etat/').json()['other'])

    def test_arreter_le_partage_efface_la_position(self):
        m = self.accepted()
        self.ca.post(f'/chat/rdv/{m.pk}/position/', {'lat': '48.9016', 'lng': '2.3522'})
        self.ca.post(f'/chat/rdv/{m.pk}/position/', {'stop': '1'})
        pos = MeetupPosition.objects.get(user=self.a)
        self.assertEqual((pos.lat, pos.lng, pos.sharing), (None, None, False))
        other = self.cb.get(f'/chat/rdv/{m.pk}/etat/').json()['other']
        self.assertEqual((other['sharing'], other['distance']), (False, None))

    def test_conversation_secrete_aucun_texte_en_clair(self):
        PrivateChatRoom.objects.create(user1=self.a, user2=self.b, is_active=True, encrypted=True)
        self.propose()
        self.assertTrue(Meetup.objects.exists())
        self.assertFalse(RoomChatMessage.objects.exists())
        self.assertEqual(self.bell(), 1)

    def test_pages(self):
        m = self.accepted()
        for client in (self.ca, self.cb):
            self.assertContains(client.get(f'/chat/rdv/{m.pk}/'), 'Café de la Gare')
            self.assertContains(client.get('/chat/rdv/'), 'Café de la Gare')
        self.assertEqual(self.ca.get(f'/chat/rdv/nouveau/?user_id={self.b.pk}').status_code, 200)
        self.assertEqual(self.ca.get(f'/chat/rdv/nouveau/?id={m.pk}').status_code, 200)
        self.assertEqual(self.ca.get(f'/chat/rdv/nouveau/?user_id={self.a.pk}').status_code, 404)
