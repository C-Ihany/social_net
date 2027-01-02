"""
Tests de la section Santé : annuaire, créneaux, prise de rendez-vous, espace professionnel,
cloisonnement et chiffrement des dossiers, documents privés, rappels.
Lancer :  python manage.py test sante
"""
import datetime
import tempfile
import zoneinfo

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from notification.models import Notification

from . import slots
from .models import (
    AccessLog, Appointment, Consent, Consultation, Patient, PatientDocument, Practitioner, TimeOff, WeeklyHours,
)
from .reminders import send_reminders
from .terms import TERMS_VERSION, accept, has_accepted

User = get_user_model()
PARIS = zoneinfo.ZoneInfo('Europe/Paris')
PDF = b'%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n'


def make_pro(user, verified=True, **kwargs):
    values = dict(display_name='Dr ' + user.username.title(), speciality='generaliste', country='fr',
                  city='Lyon', timezone='Europe/Paris', slot_minutes=30, is_verified=verified)
    values.update(kwargs)
    pro = Practitioner.objects.create(user=user, **values)
    for weekday in range(7):
        WeeklyHours.objects.create(practitioner=pro, weekday=weekday,
                                   start=datetime.time(9, 0), end=datetime.time(12, 0))
    return pro


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix='vazimba-test-sante-'))
class SanteBase(TestCase):
    def setUp(self):
        self.doc = User.objects.create_user(email='doc@test.mg', username='hanta', password='pass12345')
        self.other_doc = User.objects.create_user(email='doc2@test.mg', username='confrere', password='pass12345')
        self.member = User.objects.create_user(email='patient@test.mg', username='patient', password='pass12345')
        self.pro = make_pro(self.doc)
        self.other_pro = make_pro(self.other_doc)
        for user in (self.doc, self.other_doc, self.member):
            accept(user)

    def first_slot(self, pro=None, skip=0):
        pro = pro or self.pro
        days, _more = slots.next_days(pro, count=2)
        return days[0][1][skip] if len(days[0][1]) > skip else days[1][1][0]

    def book(self, slot=None, **extra):
        slot = slot or self.first_slot()
        data = {'slot': slot if isinstance(slot, str) else slot.isoformat(), 'mode': 'cabinet',
                'first_name': 'Aina', 'last_name': 'Rakoto', 'reason': 'Fièvre depuis trois jours'}
        data.update(extra)
        return self.client.post(reverse('sante:book', args=[self.pro.pk]), data)


class SlotTests(SanteBase):
    def test_creneaux_dans_le_fuseau_du_cabinet(self):
        now = datetime.datetime(2027, 3, 1, 6, 0, tzinfo=PARIS)          # lundi, 6 h à Paris
        day = now.date()
        free = slots.free_slots(self.pro, day, day, now=now)[day]
        self.assertEqual(len(free), 6)                                    # 9 h → 12 h par demi-heures
        self.assertEqual(free[0], datetime.datetime(2027, 3, 1, 9, 0, tzinfo=PARIS))
        self.assertEqual(free[-1].astimezone(PARIS).time(), datetime.time(11, 30))

    def test_delai_minimum_conges_et_rendez_vous_pris(self):
        now = datetime.datetime(2027, 3, 1, 9, 40, tzinfo=PARIS)
        day = now.date()
        free = slots.free_slots(self.pro, day, day, now=now)[day]
        self.assertEqual(free[0].astimezone(PARIS).time(), datetime.time(11, 0))    # pas dans l'heure
        patient = Patient.objects.create(practitioner=self.pro, first_name='A')
        taken = datetime.datetime(2027, 3, 2, 10, 0, tzinfo=PARIS)
        Appointment.objects.create(practitioner=self.pro, patient=patient, start=taken,
                                   end=taken + datetime.timedelta(minutes=30))
        tomorrow = day + datetime.timedelta(days=1)
        self.assertNotIn(taken, slots.free_slots(self.pro, tomorrow, tomorrow, now=now)[tomorrow])
        TimeOff.objects.create(practitioner=self.pro, first_day=tomorrow, last_day=tomorrow)
        self.assertEqual(slots.free_slots(self.pro, tomorrow, tomorrow, now=now), {})

    def test_rien_au_dela_de_la_periode_ouverte(self):
        self.pro.horizon_days = 3
        self.pro.save()
        now = datetime.datetime(2027, 3, 1, 6, 0, tzinfo=PARIS)
        free = slots.free_slots(self.pro, now.date(), now.date() + datetime.timedelta(days=30), now=now)
        self.assertEqual(max(free), now.date() + datetime.timedelta(days=3))


class PublicTests(SanteBase):
    def test_annuaire_ne_montre_que_les_fiches_verifiees(self):
        self.other_pro.is_verified = False
        self.other_pro.save()
        html = self.client.get(reverse('sante:home')).content.decode()
        self.assertIn('Dr Hanta', html)
        self.assertNotIn('Dr Confrere', html)
        self.assertEqual(self.client.get(self.other_pro.get_absolute_url()).status_code, 404)
        self.client.force_login(self.other_doc)                          # son propre aperçu
        self.assertEqual(self.client.get(self.other_pro.get_absolute_url()).status_code, 200)

    def test_filtres(self):
        self.other_pro.speciality, self.other_pro.country = 'dentiste', 'ca'
        self.other_pro.save()
        html = self.client.get(reverse('sante:home'), {'spec': 'dentiste'}).content.decode()
        self.assertIn('Dr Confrere', html)
        self.assertNotIn('Dr Hanta', html)
        html = self.client.get(reverse('sante:home'), {'pays': 'fr', 'q': 'lyon'}).content.decode()
        self.assertIn('Dr Hanta', html)
        self.assertNotIn('Dr Confrere', html)
        self.assertEqual(self.client.get(reverse('sante:home'), {'spec': 'x', 'pays': 'zz', 'page': 'abc'}).status_code, 200)

    def test_pages_dans_les_trois_langues(self):
        for lang in ('fr', 'en', 'mg'):
            self.client.cookies['zoot_language'] = lang
            for url in (reverse('sante:home'), self.pro.get_absolute_url()):
                self.assertEqual(self.client.get(url).status_code, 200, (lang, url))

    def test_reserver_demande_un_compte(self):
        r = self.book()
        self.assertEqual(r.status_code, 302)
        self.assertIn('/login/', r['Location'])
        self.assertEqual(Appointment.objects.count(), 0)


class BookingTests(SanteBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.member)

    def test_reservation_cree_dossier_rendez_vous_et_notification(self):
        slot = self.first_slot()
        r = self.book(slot)
        self.assertRedirects(r, reverse('sante:mes_rdv'))
        rdv = Appointment.objects.get()
        self.assertEqual((rdv.start, rdv.status, rdv.duration), (slot, Appointment.CONFIRMED, 30))
        self.assertEqual(rdv.patient.account, self.member)
        self.assertEqual(rdv.patient.full_name, 'Aina Rakoto')
        note = Notification.objects.get(target=self.doc)
        self.assertIn('Aina Rakoto', note.verb)
        self.assertNotIn('Fièvre', note.verb)                             # jamais le motif dans une notification
        html = self.client.get(reverse('sante:mes_rdv')).content.decode()
        self.assertIn('Dr Hanta', html)
        self.assertIn('no-store', self.client.get(reverse('sante:mes_rdv'))['Cache-Control'])

    def test_creneau_deja_pris_ou_invente(self):
        slot = self.first_slot()
        self.book(slot)
        self.client.force_login(self.other_doc)
        self.book(slot, first_name='Autre')
        self.assertEqual(Appointment.objects.count(), 1)
        self.book(slot + datetime.timedelta(minutes=7), first_name='Autre')    # hors grille
        self.book('demain', first_name='Autre')
        self.assertEqual(Appointment.objects.count(), 1)

    def test_demande_a_confirmer_puis_confirmee(self):
        self.pro.auto_confirm = False
        self.pro.save()
        self.book()
        rdv = Appointment.objects.get()
        self.assertEqual(rdv.status, Appointment.PENDING)
        self.client.force_login(self.doc)
        self.client.post(reverse('sante:rdv_action', args=[rdv.pk]), {'action': 'confirm'})
        rdv.refresh_from_db()
        self.assertEqual(rdv.status, Appointment.CONFIRMED)
        self.assertTrue(Notification.objects.filter(target=self.member, verb__contains='confirmé').exists())

    def test_annulation_par_le_patient_libere_le_creneau(self):
        slot = self.first_slot()
        self.book(slot)
        rdv = Appointment.objects.get()
        self.assertFalse(slots.is_free(self.pro, slot))
        self.client.post(reverse('sante:rdv_cancel', args=[rdv.pk]))
        rdv.refresh_from_db()
        self.assertEqual((rdv.status, rdv.cancelled_by), (Appointment.CANCELLED, 'patient'))
        self.assertTrue(slots.is_free(self.pro, slot))
        self.book(slot)                                                   # le même créneau se reprend
        self.assertEqual(Appointment.objects.filter(status=Appointment.CONFIRMED).count(), 1)

    def test_un_autre_membre_ne_peut_pas_annuler(self):
        self.book()
        rdv = Appointment.objects.get()
        self.client.force_login(self.other_doc)
        self.assertEqual(self.client.post(reverse('sante:rdv_cancel', args=[rdv.pk])).status_code, 404)

    def test_limites(self):
        for i in range(5):
            self.book(self.first_slot())
        self.assertEqual(Appointment.objects.count(), 3)                  # 3 rendez-vous à venir au plus
        self.assertEqual(Patient.objects.count(), 1)                      # un seul dossier par compte
        # nouveaux patients refusés : un inconnu ne réserve pas
        self.pro.accepts_new = False
        self.pro.save()
        self.client.force_login(self.other_doc)
        self.book(first_name='Nouveau')
        self.assertEqual(Patient.objects.count(), 1)

    def test_pas_de_rendez_vous_avec_soi_meme_ni_fiche_non_verifiee(self):
        self.client.force_login(self.doc)
        self.assertEqual(self.book().status_code, 404)
        self.pro.is_verified = False
        self.pro.save()
        self.client.force_login(self.member)
        self.assertEqual(self.book().status_code, 404)


class ProSpaceTests(SanteBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.doc)
        self.patient = Patient.objects.create(practitioner=self.pro, first_name='Aina', last_name='Rakoto',
                                              allergies='Pénicilline', history='Asthme')

    def test_sans_fiche_on_est_envoye_vers_l_inscription(self):
        self.client.force_login(self.member)
        for name in ('dashboard', 'agenda', 'patients', 'horaires', 'rdv_new'):
            self.assertRedirects(self.client.get(reverse('sante:' + name)), reverse('sante:pro_register'))

    def test_inscription_d_un_professionnel(self):
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(reverse('sante:pro_register')).status_code, 200)
        data = {'display_name': 'Sage-femme Voahangy', 'speciality': 'sage_femme', 'country': 'mg',
                'city': 'Antsirabe', 'timezone': 'Indian/Antananarivo', 'at_office': 'on', 'currency': 'MGA'}
        self.client.post(reverse('sante:pro_register'), data)             # sans l'attestation : refusé
        self.assertFalse(Practitioner.objects.filter(user=self.member).exists())
        r = self.client.post(reverse('sante:pro_register'), dict(data, attest='on', licence_document=SimpleUploadedFile('d.pdf', PDF)))
        self.assertRedirects(r, reverse('sante:horaires'))
        pro = Practitioner.objects.get(user=self.member)
        self.assertFalse(pro.is_verified)                                  # jamais publié sans vérification
        self.assertTrue(pro.licence_document)
        self.assertNotIn('Voahangy', self.client.get(reverse('sante:home')).content.decode().split('sn-cta')[0])
        # le justificatif : au professionnel et à l'administration seulement
        self.assertEqual(self.client.get(reverse('sante:licence', args=[pro.pk])).status_code, 200)
        self.client.force_login(self.doc)
        self.assertEqual(self.client.get(reverse('sante:licence', args=[pro.pk])).status_code, 404)

    def test_pages_de_l_espace_pro(self):
        Appointment.objects.create(practitioner=self.pro, patient=self.patient, start=timezone.now() + datetime.timedelta(hours=3),
                                   end=timezone.now() + datetime.timedelta(hours=3, minutes=30), reason='Contrôle')
        for lang in ('fr', 'en', 'mg'):
            self.client.cookies['zoot_language'] = lang
            for url in (reverse('sante:dashboard'), reverse('sante:agenda'), reverse('sante:agenda') + '?semaine=2027-03-03&annules=1',
                        reverse('sante:patients'), reverse('sante:patients') + '?q=rak', reverse('sante:horaires'),
                        reverse('sante:rdv_new'), reverse('sante:pro_register'), reverse('sante:patient_new'),
                        self.patient.get_absolute_url(), reverse('sante:patient_edit', args=[self.patient.pk]),
                        reverse('sante:consultation_new', args=[self.patient.pk])):
                r = self.client.get(url)
                self.assertEqual(r.status_code, 200, (lang, url))
                self.assertIn('no-store', r['Cache-Control'], url)

    def test_horaires(self):
        data = {'d0_a_start': '08:00', 'd0_a_end': '12:00', 'd0_b_start': '14:00', 'd0_b_end': '18:00',
                'd2_a_start': '09:00', 'd2_a_end': '13:00', 'slot_minutes': '20', 'horizon_days': '45', 'auto_confirm': 'on'}
        self.assertRedirects(self.client.post(reverse('sante:horaires'), data), reverse('sante:horaires'))
        self.pro.refresh_from_db()
        self.assertEqual(self.pro.hours.count(), 3)
        self.assertEqual((self.pro.slot_minutes, self.pro.horizon_days, self.pro.accepts_new), (20, 45, False))
        # plages qui se chevauchent, ou fin avant le début : rien n'est changé
        self.client.post(reverse('sante:horaires'), {'d0_a_start': '08:00', 'd0_a_end': '12:00', 'd0_b_start': '11:00', 'd0_b_end': '15:00'})
        self.client.post(reverse('sante:horaires'), {'d0_a_start': '12:00', 'd0_a_end': '08:00'})
        self.assertEqual(self.pro.hours.count(), 3)

    def test_conges(self):
        day = timezone.localdate() + datetime.timedelta(days=5)
        self.client.post(reverse('sante:conge_add'), {'first_day': day.isoformat(), 'label': 'Formation'})
        off = TimeOff.objects.get()
        self.assertEqual((off.first_day, off.last_day), (day, day))
        self.client.post(reverse('sante:conge_add'), {'first_day': '2020-01-01'})          # passé : refusé
        self.assertEqual(TimeOff.objects.count(), 1)
        self.client.force_login(self.other_doc)
        self.assertEqual(self.client.post(reverse('sante:conge_delete', args=[off.pk])).status_code, 404)

    def test_rendez_vous_pose_par_le_professionnel(self):
        day = (timezone.now().astimezone(PARIS) + datetime.timedelta(days=2)).date()
        data = {'patient': self.patient.pk, 'date': day.isoformat(), 'time': '15:10', 'duration': '45', 'mode': 'domicile'}
        self.client.post(reverse('sante:rdv_new'), data)
        rdv = Appointment.objects.get()
        self.assertEqual(rdv.start, datetime.datetime.combine(day, datetime.time(15, 10), tzinfo=PARIS))
        self.assertEqual((rdv.duration, rdv.mode, rdv.created_by), (45, 'domicile', 'pro'))
        self.client.post(reverse('sante:rdv_new'), dict(data, time='15:30'))                # chevauche
        self.assertEqual(Appointment.objects.count(), 1)
        other = Patient.objects.create(practitioner=self.other_pro, first_name='Zo')       # patient d'un confrère
        self.client.post(reverse('sante:rdv_new'), dict(data, patient=other.pk, time='17:00'))
        self.assertEqual(Appointment.objects.count(), 1)

    def test_statuts_d_un_rendez_vous(self):
        past = timezone.now() - datetime.timedelta(hours=2)
        rdv = Appointment.objects.create(practitioner=self.pro, patient=self.patient, start=past,
                                         end=past + datetime.timedelta(minutes=30))
        url = reverse('sante:rdv_action', args=[rdv.pk])
        self.client.post(url, {'action': 'noshow'})
        rdv.refresh_from_db()
        self.assertEqual(rdv.status, Appointment.NOSHOW)
        self.client.post(url, {'action': 'done', 'next': 'https://ailleurs.example/'})
        rdv.refresh_from_db()
        self.assertEqual(rdv.status, Appointment.DONE)
        r = self.client.post(url, {'action': 'cancel', 'next': '//ailleurs.example/'})      # terminé : plus d'annulation
        self.assertTrue(r['Location'].startswith('/sante/'))
        rdv.refresh_from_db()
        self.assertEqual(rdv.status, Appointment.DONE)

    def test_dossier_patient_et_consultation(self):
        data = {'first_name': 'Soa', 'last_name': 'Randria', 'birth_date': '1990-05-04', 'sex': 'f',
                'blood_group': 'O+', 'allergies': 'Arachide', 'history': 'Diabète de type 2'}
        r = self.client.post(reverse('sante:patient_new'), data)
        soa = Patient.objects.get(first_name='Soa')
        self.assertRedirects(r, soa.get_absolute_url())
        self.assertEqual(soa.history, 'Diabète de type 2')
        url = reverse('sante:consultation_new', args=[soa.pk])
        self.client.post(url, {'date': '2027-01-10'})                                       # vide : refusée
        self.assertEqual(Consultation.objects.count(), 0)
        self.client.post(url, {'date': '2027-01-10', 'observations': 'Glycémie stable', 'weight_kg': '70,5',
                               'height_cm': '165', 'bp_systolic': '120', 'bp_diastolic': '80', 'temperature': '99'})
        c = Consultation.objects.get()
        self.assertEqual((str(c.weight_kg), c.bp_systolic, c.temperature, c.bmi), ('70.5', 120, None, 25.9))
        html = self.client.get(soa.get_absolute_url()).content.decode()
        for text in ('Glycémie stable', 'Diabète de type 2', 'Arachide', 'IMC'):
            self.assertIn(text, html)
        self.assertEqual(list(soa.access_logs.values_list('action', flat=True).order_by('at')),
                         [AccessLog.CREATE, AccessLog.VIEW, AccessLog.CONSULT, AccessLog.VIEW])   # (assertRedirects ouvre le dossier)

    def test_consultation_liee_au_rendez_vous_le_termine(self):
        past = timezone.now() - datetime.timedelta(minutes=20)
        rdv = Appointment.objects.create(practitioner=self.pro, patient=self.patient, start=past,
                                         end=past + datetime.timedelta(minutes=30), reason='Toux')
        url = reverse('sante:consultation_new', args=[self.patient.pk]) + '?rdv=%d' % rdv.pk
        self.assertIn('Toux', self.client.get(url).content.decode())
        self.client.post(url, {'rdv': rdv.pk, 'reason': 'Toux', 'diagnosis': 'Bronchite'})
        rdv.refresh_from_db()
        self.assertEqual(rdv.status, Appointment.DONE)
        self.assertEqual(rdv.consultation.diagnosis, 'Bronchite')

    def test_archiver_et_supprimer(self):
        self.client.post(reverse('sante:patient_archive', args=[self.patient.pk]))
        self.patient.refresh_from_db()
        self.assertTrue(self.patient.is_archived)
        self.assertNotIn('RAKOTO', self.client.get(reverse('sante:patients')).content.decode())
        self.assertIn('RAKOTO', self.client.get(reverse('sante:patients') + '?archives=1').content.decode())
        self.client.post(reverse('sante:patient_delete', args=[self.patient.pk]), {'confirm': 'oui'})
        self.assertTrue(Patient.objects.filter(pk=self.patient.pk).exists())
        self.client.post(reverse('sante:patient_delete', args=[self.patient.pk]), {'confirm': 'supprimer'})
        self.assertFalse(Patient.objects.filter(pk=self.patient.pk).exists())


class PrivacyTests(SanteBase):
    def setUp(self):
        super().setUp()
        self.patient = Patient.objects.create(practitioner=self.pro, account=self.member, first_name='Aina',
                                              last_name='Rakoto', allergies='Pénicilline', history='Asthme sévère')
        self.consultation = Consultation.objects.create(patient=self.patient, diagnosis='Bronchite aiguë')

    def test_textes_medicaux_chiffres_dans_la_base(self):
        with connection.cursor() as cur:
            cur.execute('SELECT allergies, history FROM sante_patient WHERE id = %s', [self.patient.pk])
            allergies, history = cur.fetchone()
            cur.execute('SELECT diagnosis, reason FROM sante_consultation WHERE id = %s', [self.consultation.pk])
            diagnosis, reason = cur.fetchone()
        for raw, clear in ((allergies, 'Pénicilline'), (history, 'Asthme'), (diagnosis, 'Bronchite')):
            self.assertTrue(raw.startswith('vz1:'))
            self.assertNotIn(clear, raw)
        self.assertEqual(reason, '')                                       # un champ vide reste vide
        self.assertEqual(Patient.objects.get(pk=self.patient.pk).history, 'Asthme sévère')

    @override_settings(SANTE_DATA_KEYS='')
    def test_cle_dediee_puis_ancienne_cle_toujours_lue(self):
        from cryptography.fernet import Fernet
        from .crypto import decrypt, encrypt
        old = encrypt('secret médical')
        with override_settings(SANTE_DATA_KEYS=Fernet.generate_key().decode()):
            new = encrypt('secret médical')
            self.assertEqual(decrypt(old), 'secret médical')               # écrit avant la clé dédiée
            self.assertEqual(decrypt(new), 'secret médical')
        self.assertEqual(decrypt(new), '')                                 # clé retirée : illisible, sans erreur

    def test_un_confrere_ne_voit_aucun_dossier(self):
        self.client.force_login(self.other_doc)
        pk, cid = self.patient.pk, self.consultation.pk
        for url in (self.patient.get_absolute_url(), reverse('sante:patient_edit', args=[pk]),
                    reverse('sante:consultation_new', args=[pk]), reverse('sante:consultation_edit', args=[pk, cid])):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        for url in (reverse('sante:patient_delete', args=[pk]), reverse('sante:patient_archive', args=[pk]),
                    reverse('sante:consultation_delete', args=[pk, cid]), reverse('sante:document_add', args=[pk])):
            self.assertEqual(self.client.post(url, {'confirm': 'SUPPRIMER'}).status_code, 404, url)
        self.assertNotIn('RAKOTO', self.client.get(reverse('sante:patients')).content.decode())
        self.assertTrue(Consultation.objects.filter(pk=cid).exists())

    def test_le_patient_ne_voit_pas_son_dossier_medical(self):
        self.client.force_login(self.member)
        self.assertRedirects(self.client.get(self.patient.get_absolute_url()), reverse('sante:pro_register'))
        html = self.client.get(reverse('sante:mes_rdv')).content.decode()
        self.assertNotIn('Asthme', html)

    def test_documents(self):
        self.client.force_login(self.doc)
        add = reverse('sante:document_add', args=[self.patient.pk])
        self.client.post(add, {'file': SimpleUploadedFile('virus.pdf', b'<html><script>alert(1)</script>'), 'kind': 'autre'})
        self.assertEqual(PatientDocument.objects.count(), 0)               # faux PDF refusé
        self.client.post(add, {'file': SimpleUploadedFile('ordonnance.pdf', PDF), 'kind': 'ordonnance', 'title': 'Ordonnance du 3'})
        doc = PatientDocument.objects.get()
        self.assertFalse(doc.shared)
        self.assertRegex(doc.file.name, r'^sante/documents/[0-9a-f]{64}\.pdf$')
        url = reverse('sante:document', args=[doc.pk])
        r = self.client.get(url)
        self.assertEqual((r.status_code, r['Content-Type']), (200, 'application/pdf'))
        self.assertIn('no-store', r['Cache-Control'])
        # ni le patient (pas partagé), ni un confrère, ni un visiteur
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.other_doc)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)
        # partagé : le patient le voit dans « Mes rendez-vous » et l'ouvre
        self.client.force_login(self.doc)
        self.client.post(reverse('sante:document_action', args=[self.patient.pk, doc.pk]), {'action': 'share'})
        self.client.force_login(self.member)
        self.assertIn('Ordonnance du 3', self.client.get(reverse('sante:mes_rdv')).content.decode())
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertTrue(Notification.objects.filter(target=self.member, verb__contains='document').exists())
        # supprimé : le fichier aussi
        self.client.force_login(self.doc)
        storage, name = doc.file.storage, doc.file.name
        self.client.post(reverse('sante:document_action', args=[self.patient.pk, doc.pk]), {'action': 'delete'})
        self.assertFalse(storage.exists(name))

    def test_compte_du_patient_supprime_le_dossier_reste_sans_lien(self):
        self.member.delete()
        self.patient.refresh_from_db()
        self.assertIsNone(self.patient.account)
        self.assertEqual(self.patient.history, 'Asthme sévère')

    def test_compte_du_professionnel_supprime_tout_disparait(self):
        doc = PatientDocument.objects.create(patient=self.patient, title='Radio', file=SimpleUploadedFile('r.pdf', PDF))
        storage, name = doc.file.storage, doc.file.name
        self.assertTrue(storage.exists(name))
        self.doc.delete()
        self.assertFalse(storage.exists(name))                              # les fichiers partent aussi
        self.assertFalse(Patient.objects.filter(pk=self.patient.pk).exists())
        self.assertFalse(Consultation.objects.exists())

    def test_les_dossiers_ne_sont_pas_dans_l_administration(self):
        from django.contrib import admin
        registered = {m.__name__ for m in admin.site._registry}
        self.assertIn('Practitioner', registered)
        for name in ('Patient', 'Consultation', 'PatientDocument', 'Appointment', 'AccessLog'):
            self.assertNotIn(name, registered)


class ReminderTests(SanteBase):
    def test_rappel_la_veille_une_seule_fois(self):
        patient = Patient.objects.create(practitioner=self.pro, account=self.member, first_name='Aina')
        now = timezone.now()

        def rdv(hours, **kwargs):
            start = now + datetime.timedelta(hours=hours)
            a = Appointment.objects.create(practitioner=self.pro, patient=patient, start=start,
                                           end=start + datetime.timedelta(minutes=30), **kwargs)
            Appointment.objects.filter(pk=a.pk).update(created_at=now - datetime.timedelta(days=3))
            return a

        soon, later, cancelled = rdv(20), rdv(60), rdv(10, status=Appointment.CANCELLED)
        self.assertEqual(send_reminders(), 1)
        self.assertEqual(send_reminders(), 0)
        soon.refresh_from_db(); later.refresh_from_db(); cancelled.refresh_from_db()
        self.assertEqual((soon.reminder_sent, later.reminder_sent, cancelled.reminder_sent), (True, False, False))
        note = Notification.objects.get(target=self.member)
        self.assertIn('Rappel', note.verb)


class AdminTests(SanteBase):
    def test_verification_previent_le_professionnel(self):
        from .admin import notify_verified
        self.assertTrue(notify_verified(self.pro))
        self.assertTrue(Notification.objects.filter(target=self.doc, verb__contains='vérifiée').exists())

    def test_file_d_attente_du_tableau_de_bord(self):
        from personal.admin_dashboard import _queue
        self.other_pro.is_verified = False
        self.other_pro.save()
        row = next(r for r in _queue() if 'santé' in r['label'])
        self.assertEqual(row['count'], 1)


class TermsTests(SanteBase):
    """Acceptation des Conditions et de la Politique de confidentialité de la section Santé."""

    def setUp(self):
        super().setUp()
        self.newcomer = User.objects.create_user(email='nouveau@test.mg', username='nouveau', password='pass12345')
        self.client.force_login(self.newcomer)

    def test_textes_lisibles_sans_compte_dans_les_trois_langues(self):
        self.client.logout()
        for lang, word in (('fr', 'Conditions'), ('en', 'Terms of Use'), ('mg', 'Fepetra')):
            self.client.cookies['zoot_language'] = lang
            r = self.client.get(reverse('sante:conditions'))
            self.assertContains(r, word)
            self.assertContains(r, reverse('sante:legal_pdf', args=['conditions']))
            self.assertEqual(self.client.get(reverse('sante:confidentialite')).status_code, 200)

    def test_pdf_des_textes_sante_et_des_textes_du_site(self):
        self.client.logout()
        for url in (reverse('sante:legal_pdf', args=['conditions']), reverse('sante:legal_pdf', args=['confidentialite']),
                    reverse('legal:pdf', args=['cgu']), reverse('legal:pdf', args=['confidentialite'])):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertEqual(r['Content-Type'], 'application/pdf')
            self.assertTrue(r.content.startswith(b'%PDF-'))
            self.assertGreater(len(r.content), 5000)
        self.assertEqual(self.client.get(reverse('legal:pdf', args=['inconnu'])).status_code, 404)
        self.assertEqual(self.client.get(reverse('sante:legal_pdf', args=['inconnu'])).status_code, 404)
        for doc in ('cgu', 'confidentialite'):                            # le bouton est sur la page
            self.assertContains(self.client.get(reverse('legal:' + doc)), reverse('legal:pdf', args=[doc]))

    def test_annuaire_libre_mais_pages_personnelles_derriere_l_acceptation(self):
        self.assertEqual(self.client.get(reverse('sante:home')).status_code, 200)
        self.assertEqual(self.client.get(self.pro.get_absolute_url()).status_code, 200)
        target = reverse('sante:mes_rdv')
        r = self.client.get(target)
        self.assertRedirects(r, reverse('sante:accepter') + '?next=%2Fsante%2Fmes-rendez-vous%2F')
        r = self.client.post(reverse('sante:accepter'), {'next': target})          # case non cochée
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Consent.objects.filter(user=self.newcomer).exists())
        r = self.client.post(reverse('sante:accepter'), {'next': target, 'accept_terms': '1'})
        self.assertRedirects(r, target)
        consent = Consent.objects.get(user=self.newcomer)
        self.assertEqual(consent.version, TERMS_VERSION)
        self.assertEqual(self.client.get(target).status_code, 200)
        self.assertRedirects(self.client.get(reverse('sante:accepter')), reverse('sante:home'))   # déjà fait

    def test_la_suite_ne_sort_jamais_de_la_section(self):
        r = self.client.post(reverse('sante:accepter'), {'next': 'https://ailleurs.example/', 'accept_terms': '1'})
        self.assertRedirects(r, reverse('sante:home'))

    def test_reserver_demande_la_case_la_premiere_fois(self):
        self.assertContains(self.client.get(self.pro.get_absolute_url()), 'name="accept_terms"')
        self.book()
        self.assertFalse(Appointment.objects.exists())
        self.book(accept_terms='1')
        self.assertEqual(Appointment.objects.count(), 1)
        self.assertTrue(has_accepted(User.objects.get(pk=self.newcomer.pk)))
        self.assertNotContains(self.client.get(self.pro.get_absolute_url()), 'name="accept_terms"')

    def test_creer_une_fiche_demande_la_case(self):
        data = {'display_name': 'Dr Nouveau', 'speciality': 'generaliste', 'country': 'fr', 'city': 'Lyon',
                'timezone': 'Europe/Paris', 'at_office': 'on', 'currency': 'EUR', 'attest': 'on'}
        self.assertContains(self.client.get(reverse('sante:pro_register')), 'name="accept_terms"')
        self.client.post(reverse('sante:pro_register'), data)
        self.assertFalse(Practitioner.objects.filter(user=self.newcomer).exists())
        self.client.post(reverse('sante:pro_register'), dict(data, accept_terms='1'))
        self.assertTrue(Practitioner.objects.filter(user=self.newcomer).exists())
        self.assertTrue(Consent.objects.filter(user=self.newcomer).exists())

    def test_un_professionnel_qui_n_a_pas_accepte_la_version_courante_est_arrete(self):
        make_pro(self.newcomer)
        for name in ('dashboard', 'agenda', 'patients', 'horaires', 'pro_register'):
            r = self.client.get(reverse('sante:' + name))
            self.assertEqual(r.status_code, 302, name)
            self.assertTrue(r['Location'].startswith(reverse('sante:accepter')), name)
        # Une version plus ancienne des textes ne vaut pas accord pour la version courante.
        Consent.objects.create(user=self.newcomer, version='2020-01')
        self.assertEqual(self.client.get(reverse('sante:dashboard')).status_code, 302)
        accept(self.newcomer)
        self.assertEqual(self.client.get(reverse('sante:dashboard')).status_code, 200)


class PrescriptionTests(SanteBase):
    """Ordonnance en PDF : fabriquée à la demande, au professionnel, et au patient si elle est partagée."""

    def setUp(self):
        super().setUp()
        self.patient = Patient.objects.create(practitioner=self.pro, account=self.member, first_name='Aina',
                                              last_name='Rakoto', birth_date=datetime.date(1990, 5, 17))
        self.c = Consultation.objects.create(
            patient=self.patient, diagnosis='Bronchite aiguë', weight_kg='61.5',
            prescription='Amoxicilline 1 g : 1 comprimé matin et soir pendant 7 jours.\nParacétamol 1 g si fièvre.')
        self.url = reverse('sante:ordonnance', args=[self.c.pk])

    def test_pdf_pour_le_professionnel_avec_son_entete_et_la_prescription(self):
        self.client.force_login(self.doc)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/pdf')
        self.assertIn('no-store', r['Cache-Control'])
        self.assertTrue(r.content.startswith(b'%PDF-'))
        self.assertTrue(AccessLog.objects.filter(patient=self.patient, action=AccessLog.RX_OPEN).exists())
        self.assertContains(self.client.get(self.patient.get_absolute_url()), self.url)
        # Ce qui est écrit : prescripteur, patient, prescription, mention Vazimba — pas le diagnostic.
        data, text = _pdf_texts(self.c)
        self.assertTrue(data.startswith(b'%PDF-'))
        for expected in ('Dr Hanta', 'Aina Rakoto', '17 mai 1990', 'Amoxicilline', 'Paracétamol', 'Vazimba'):
            self.assertIn(expected, text)
        self.assertNotIn('Bronchite', text)

    def test_le_patient_ne_la_voit_que_si_elle_est_partagee(self):
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertNotContains(self.client.get(reverse('sante:mes_rdv')), self.url)

        self.client.force_login(self.doc)
        share = reverse('sante:ordonnance_share', args=[self.patient.pk, self.c.pk])
        self.client.post(share)
        self.c.refresh_from_db()
        self.assertTrue(self.c.prescription_shared)
        note = Notification.objects.filter(target=self.member).latest('pk')
        self.assertNotIn('Amoxicilline', note.verb)                        # rien de médical dans la notification

        self.client.force_login(self.member)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertContains(self.client.get(reverse('sante:mes_rdv')), self.url)

        self.client.force_login(self.doc)
        self.client.post(share)                                            # retirer le partage
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_ni_un_confrere_ni_un_autre_membre(self):
        self.c.prescription_shared = True
        self.c.save()
        outsider = User.objects.create_user(email='x@test.mg', username='x', password='pass12345')
        accept(outsider)
        for user in (self.other_doc, outsider):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.force_login(self.other_doc)
        r = self.client.post(reverse('sante:ordonnance_share', args=[self.patient.pk, self.c.pk]))
        self.assertEqual(r.status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)       # vers la connexion

    def test_pas_d_ordonnance_sans_prescription_ni_de_partage_sans_compte(self):
        self.client.force_login(self.doc)
        empty = Consultation.objects.create(patient=self.patient, diagnosis='RAS')
        self.assertEqual(self.client.get(reverse('sante:ordonnance', args=[empty.pk])).status_code, 404)
        paper = Patient.objects.create(practitioner=self.pro, first_name='Sans', last_name='Compte')
        c = Consultation.objects.create(patient=paper, prescription='Repos.')
        self.assertEqual(self.client.get(reverse('sante:ordonnance', args=[c.pk])).status_code, 200)
        r = self.client.post(reverse('sante:ordonnance_share', args=[paper.pk, c.pk]))
        self.assertEqual(r.status_code, 404)


class BackupTests(SanteBase):
    """L'export Django (celui de la sauvegarde nocturne) ne sort pas les textes médicaux en clair."""

    def test_export_chiffre_et_reimport_lisible(self):
        from django.core import serializers
        patient = Patient.objects.create(practitioner=self.pro, first_name='Aina', last_name='Rakoto',
                                         allergies='Pénicilline')
        Consultation.objects.create(patient=patient, diagnosis='Bronchite aiguë', prescription='Amoxicilline')
        dump = serializers.serialize('json', list(Patient.objects.all()) + list(Consultation.objects.all()))
        for clear in ('Pénicilline', 'P\\u00e9nicilline', 'Bronchite', 'Amoxicilline'):
            self.assertNotIn(clear, dump)
        self.assertIn('vz1:', dump)
        Consultation.objects.all().delete()
        Patient.objects.all().delete()
        for obj in serializers.deserialize('json', dump):
            obj.save()
        self.assertEqual(Patient.objects.get().allergies, 'Pénicilline')
        c = Consultation.objects.get()
        self.assertEqual((c.diagnosis, c.prescription), ('Bronchite aiguë', 'Amoxicilline'))
        with connection.cursor() as cur:
            cur.execute('SELECT allergies FROM sante_patient')
            raw = cur.fetchone()[0]
        self.assertTrue(raw.startswith('vz1:'))
        self.assertEqual(raw.count('vz1:'), 1)                             # pas de double chiffrement



class PrivateBucketGuardTests(SanteBase):
    """En production sans seau privé, aucun document médical n'est accepté (il irait dans le seau public)."""

    def test_envoi_refuse_sans_seau_prive_puis_accepte(self):
        self.client.force_login(self.doc)
        patient = Patient.objects.create(practitioner=self.pro, first_name='Aina', last_name='Rakoto')
        url = reverse('sante:document_add', args=[patient.pk])
        with override_settings(R2_ACCOUNT_ID='compte', R2_PRIVATE_BUCKET_NAME=None):
            self.client.post(url, {'file': SimpleUploadedFile('a.pdf', PDF), 'kind': 'resultat', 'title': 'Bilan'})
            self.assertFalse(PatientDocument.objects.exists())
        self.client.post(url, {'file': SimpleUploadedFile('a.pdf', PDF), 'kind': 'resultat', 'title': 'Bilan'})
        self.assertEqual(PatientDocument.objects.count(), 1)


def _pdf_texts(consultation):
    """Tout ce que l'ordonnance écrit sur la page (les textes passés à fpdf2), pour les tests :
    dans le fichier lui-même, le texte est compressé et codé par police."""
    from unittest import mock

    from legal.pdf import VazimbaPDF

    from .pdf import prescription_pdf
    seen = []
    real_cell, real_multi = VazimbaPDF.cell, VazimbaPDF.multi_cell

    def cell(self, w=None, h=None, text='', *args, **kwargs):
        seen.append(str(text))
        return real_cell(self, w, h, text, *args, **kwargs)

    def multi_cell(self, w, h=None, text='', *args, **kwargs):
        seen.append(str(text))
        return real_multi(self, w, h, text, *args, **kwargs)

    with mock.patch.object(VazimbaPDF, 'cell', cell), mock.patch.object(VazimbaPDF, 'multi_cell', multi_cell):
        data = prescription_pdf(consultation)
    return data, ' | '.join(seen)


class VerifiedEmailTests(SanteBase):
    """Vérifier une fiche envoie un e-mail de félicitations au professionnel."""

    def _boss(self):
        boss = User.objects.create_superuser(email='chef-sante@test.mg', username='chefsante', password='x12345678')
        self.client.force_login(boss)
        return boss

    def test_action_sends_mail_once(self):
        from django.core import mail
        self._boss()
        self.other_pro.is_verified = False
        self.other_pro.save()
        url = reverse('admin:sante_practitioner_changelist')
        data = {'action': 'verify', '_selected_action': [self.other_pro.pk]}
        self.client.post(url, data)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, [self.other_pro.user.email])
        self.assertIn('Félicitations', message.subject)
        self.assertIn(self.other_pro.display_name, message.body)
        self.assertIn(reverse('sante:horaires'), message.body)
        self.assertIn('Vazimba SARL', message.body)
        self.client.post(url, data)                       # déjà vérifiée : pas de second e-mail
        self.assertEqual(len(mail.outbox), 1)

    def test_no_mail_without_real_address(self):
        from django.core import mail
        from .services import send_verified_email
        user = self.other_pro.user
        user.email = 'x@pola.invalid'
        user.save()
        self.assertFalse(send_verified_email(self.other_pro))
        self.assertEqual(mail.outbox, [])

    def test_malagasy_version_is_appended_when_written(self):
        from unittest import mock
        from django.core import mail
        from django.template.loader import render_to_string as real
        from .services import send_verified_email

        def fake(name, context=None, *a, **kw):
            if name.endswith('pro_verifie_mg.txt'):
                return 'Miarahaba %s,' % context['name']
            return real(name, context, *a, **kw)

        with mock.patch('django.template.loader.render_to_string', side_effect=fake):
            self.assertTrue(send_verified_email(self.other_pro))
        body = mail.outbox[0].body
        self.assertLess(body.index('Bonjour'), body.index('Miarahaba'))
        self.assertTrue(send_verified_email(self.other_pro))          # fichier malgache vide : français seul
        self.assertNotIn('-' * 40, mail.outbox[1].body)
        self.assertNotIn('&#x27;', mail.outbox[1].body)
