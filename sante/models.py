"""Santé : annuaire de professionnels, prise de rendez-vous, et l'espace de travail du
professionnel (agenda, horaires, dossiers patients, consultations, documents).

Règles tenues par ce module :
  - un dossier patient appartient à UN professionnel ; personne d'autre ne le lit (ni un autre
    professionnel, ni l'administration du site : ces modèles ne sont pas dans /admin/) ;
  - les textes médicaux sont chiffrés dans la base (sante/crypto.py) ;
  - les documents vont dans le stockage privé et ne sortent que par une vue qui vérifie les droits ;
  - chaque ouverture ou modification d'un dossier est inscrite au journal d'accès.
"""
import datetime
import uuid
import zoneinfo

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from regions import COUNTRIES, CURRENCY_CHOICES, DEFAULT_CURRENCY, format_money
from ZOOT.storage import private_storage

from .crypto import EncryptedTextField

SPECIALITY_CHOICES = [
    ('generaliste',   _('Médecine générale')),
    ('pediatre',      _('Pédiatrie')),
    ('gynecologue',   _('Gynécologie')),
    ('sage_femme',    _('Sage-femme')),
    ('dentiste',      _('Chirurgie dentaire')),
    ('cardiologue',   _('Cardiologie')),
    ('dermatologue',  _('Dermatologie')),
    ('ophtalmologue', _('Ophtalmologie')),
    ('orl',           _('ORL')),
    ('psychiatre',    _('Psychiatrie')),
    ('psychologue',   _('Psychologie')),
    ('kine',          _('Kinésithérapie')),
    ('infirmier',     _('Soins infirmiers')),
    ('pharmacien',    _('Pharmacie')),
    ('nutrition',     _('Nutrition et diététique')),
    ('orthophoniste', _('Orthophonie')),
    ('osteopathe',    _('Ostéopathie')),
    ('chirurgien',    _('Chirurgie')),
    ('radiologue',    _('Radiologie et imagerie')),
    ('biologiste',    _('Analyses et biologie médicale')),
    ('autre',         _('Autre profession de santé')),
]
SPECIALITY_ICONS = {
    'generaliste': 'medical_services', 'pediatre': 'child_care', 'gynecologue': 'pregnant_woman',
    'sage_femme': 'child_friendly', 'dentiste': 'mood', 'cardiologue': 'favorite',
    'dermatologue': 'face', 'ophtalmologue': 'visibility', 'orl': 'hearing',
    'psychiatre': 'psychology', 'psychologue': 'psychology', 'kine': 'accessibility_new',
    'infirmier': 'local_hospital', 'pharmacien': 'local_pharmacy', 'nutrition': 'restaurant_menu',
    'orthophoniste': 'record_voice_over', 'osteopathe': 'self_improvement', 'chirurgien': 'healing',
    'radiologue': 'biotech', 'biologiste': 'science', 'autre': 'health_and_safety',
}

MODE_CABINET, MODE_VISIO, MODE_DOMICILE = 'cabinet', 'visio', 'domicile'
MODE_CHOICES = [
    (MODE_CABINET,  _('Au cabinet')),
    (MODE_VISIO,    _('À distance')),
    (MODE_DOMICILE, _('À domicile')),
]
MODE_ICONS = {MODE_CABINET: 'meeting_room', MODE_VISIO: 'videocam', MODE_DOMICILE: 'home'}

SLOT_CHOICES = [(10, '10 min'), (15, '15 min'), (20, '20 min'), (30, '30 min'), (45, '45 min'), (60, '60 min')]

WEEKDAYS = [
    (0, _('Lundi')), (1, _('Mardi')), (2, _('Mercredi')), (3, _('Jeudi')),
    (4, _('Vendredi')), (5, _('Samedi')), (6, _('Dimanche')),
]


def _private_path(folder, filename):
    """Chemin impossible à deviner : même si le seau n'était pas privé, le lien ne se trouve pas."""
    ext = ('.' + filename.rsplit('.', 1)[-1].lower()) if '.' in filename else ''
    return f'sante/{folder}/{uuid.uuid4().hex}{uuid.uuid4().hex}{ext[:6]}'


def licence_path(instance, filename):
    return _private_path('justificatifs', filename)


def document_path(instance, filename):
    return _private_path('documents', filename)


class Practitioner(models.Model):
    """La fiche d'un professionnel de santé. Publique (annuaire, rendez-vous en ligne) une fois
    vérifiée par l'administration ; l'espace de travail, lui, s'utilise dès l'inscription."""
    user          = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                         related_name='sante_profile', verbose_name=_('Membre'))
    display_name  = models.CharField(max_length=120, verbose_name=_("Nom d'exercice"))
    speciality    = models.CharField(max_length=20, choices=SPECIALITY_CHOICES, default='generaliste',
                                     verbose_name=_('Spécialité'), db_index=True)
    speciality_detail = models.CharField(max_length=120, blank=True, default='',
                                         verbose_name=_('Précision'))
    licence_number = models.CharField(max_length=60, blank=True, default='',
                                      verbose_name=_("Numéro d'inscription professionnelle"))
    licence_document = models.FileField(upload_to=licence_path, storage=private_storage, max_length=255,
                                        null=True, blank=True, verbose_name=_('Justificatif'))
    bio           = models.TextField(blank=True, default='', verbose_name=_('Présentation'))
    languages     = models.CharField(max_length=250, blank=True, default='', verbose_name=_('Langues parlées'))
    country       = models.CharField(max_length=30, choices=COUNTRIES, blank=True, default='',
                                     verbose_name=_('Pays'), db_index=True)
    city          = models.CharField(max_length=100, blank=True, default='', verbose_name=_('Ville'))
    address       = models.CharField(max_length=250, blank=True, default='', verbose_name=_('Adresse du cabinet'))
    phone         = models.CharField(max_length=30, blank=True, default='', verbose_name=_('Téléphone du cabinet'))
    # Repère du cabinet sur la carte, posé par le professionnel (facultatif)
    latitude      = models.FloatField(null=True, blank=True, verbose_name=_('Latitude'))
    longitude     = models.FloatField(null=True, blank=True, verbose_name=_('Longitude'))

    @property
    def has_position(self):
        return self.latitude is not None and self.longitude is not None

    photo         = models.ImageField(upload_to='sante/photos/%Y/%m/', null=True, blank=True, verbose_name=_('Photo'))
    at_office     = models.BooleanField(default=True, verbose_name=_('Consulte au cabinet'))
    remote        = models.BooleanField(default=False, verbose_name=_('Consulte à distance'))
    home_visits   = models.BooleanField(default=False, verbose_name=_('Se déplace à domicile'))
    fee           = models.DecimalField(max_digits=10, decimal_places=0, null=True, blank=True,
                                        verbose_name=_('Tarif indicatif'))
    currency      = models.CharField(max_length=3, choices=CURRENCY_CHOICES, default=DEFAULT_CURRENCY,
                                     verbose_name=_('Devise'))
    # Les horaires s'entendent dans ce fuseau : celui du cabinet, pas celui de qui regarde.
    timezone      = models.CharField(max_length=64, default='UTC', verbose_name=_('Fuseau horaire du cabinet'))
    slot_minutes  = models.PositiveSmallIntegerField(choices=SLOT_CHOICES, default=30,
                                                     verbose_name=_("Durée d'un rendez-vous"))
    horizon_days  = models.PositiveSmallIntegerField(default=30, verbose_name=_('Réservation ouverte sur (jours)'))
    auto_confirm  = models.BooleanField(default=True, verbose_name=_('Confirmer automatiquement'))
    accepts_new   = models.BooleanField(default=True, verbose_name=_('Accepte de nouveaux patients'))
    is_verified   = models.BooleanField(default=False, verbose_name=_('Vérifié'), db_index=True)
    is_active     = models.BooleanField(default=True, verbose_name=_('Visible et réservable'), db_index=True)
    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_name']
        verbose_name = _('Professionnel de santé')
        verbose_name_plural = _('Professionnels de santé')

    def __str__(self):
        return self.display_name

    @property
    def get_cname(self):
        return 'Restaurant'      # rendu générique des notifications (verbe + lien)

    def get_absolute_url(self):
        return reverse('sante:pro', args=[self.pk])

    @property
    def initial(self):
        """Initiale affichée à défaut de photo : celle du nom, pas celle du titre (« Dr »)."""
        words = [w for w in self.display_name.replace('.', ' ').split()
                 if w.lower() not in ('dr', 'docteur', 'pr', 'prof', 'professeur', 'm', 'mme', 'mlle', 'mr', 'mrs', 'ms')]
        return (words[0] if words else self.display_name or '?')[:1].upper()

    @property
    def is_public(self):
        return self.is_verified and self.is_active

    @property
    def tz(self):
        try:
            return zoneinfo.ZoneInfo(self.timezone)
        except Exception:
            return zoneinfo.ZoneInfo('UTC')

    @property
    def speciality_label(self):
        label = self.get_speciality_display()
        if self.speciality == 'autre' and self.speciality_detail:
            return self.speciality_detail
        return label

    @property
    def speciality_icon(self):
        return SPECIALITY_ICONS.get(self.speciality, 'health_and_safety')

    @property
    def modes(self):
        """Les façons de consulter proposées : [(code, libellé, icône)]."""
        flags = {MODE_CABINET: self.at_office, MODE_VISIO: self.remote, MODE_DOMICILE: self.home_visits}
        return [(code, label, MODE_ICONS[code]) for code, label in MODE_CHOICES if flags[code]]

    @property
    def mode_codes(self):
        return [code for code, _label, _icon in self.modes]

    @property
    def formatted_fee(self):
        return format_money(self.fee, self.currency) if self.fee else ''

    @property
    def place(self):
        return ', '.join(x for x in (self.city, self.get_country_display() if self.country else '') if x)

    @property
    def language_list(self):
        return [x.strip() for x in self.languages.split(',') if x.strip()]


class WeeklyHours(models.Model):
    """Une plage d'ouverture hebdomadaire (plusieurs par jour possibles : matin, après-midi)."""
    practitioner = models.ForeignKey(Practitioner, on_delete=models.CASCADE, related_name='hours')
    weekday      = models.PositiveSmallIntegerField(choices=WEEKDAYS)
    start        = models.TimeField()
    end          = models.TimeField()

    class Meta:
        ordering = ['weekday', 'start']


class TimeOff(models.Model):
    """Congé ou absence : aucun créneau proposé du premier au dernier jour inclus."""
    practitioner = models.ForeignKey(Practitioner, on_delete=models.CASCADE, related_name='time_off')
    first_day    = models.DateField()
    last_day     = models.DateField()
    label        = models.CharField(max_length=80, blank=True, default='')

    class Meta:
        ordering = ['first_day']


class Patient(models.Model):
    """Le dossier d'un patient chez un professionnel. Lié à un compte Vazimba quand le patient
    a pris rendez-vous en ligne ; sinon créé à la main par le professionnel."""
    SEX_CHOICES = [('', '—'), ('f', _('Femme')), ('m', _('Homme')), ('x', _('Autre'))]
    BLOOD_CHOICES = [('', '—')] + [(g, g) for g in ('A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-')]

    practitioner = models.ForeignKey(Practitioner, on_delete=models.CASCADE, related_name='patients')
    # Compte supprimé : le dossier reste chez le professionnel (il doit le conserver), sans lien.
    account      = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='sante_dossiers')
    first_name   = models.CharField(max_length=80, verbose_name=_('Prénom'))
    last_name    = models.CharField(max_length=80, blank=True, default='', verbose_name=_('Nom'))
    birth_date   = models.DateField(null=True, blank=True, verbose_name=_('Date de naissance'))
    sex          = models.CharField(max_length=1, choices=SEX_CHOICES, blank=True, default='', verbose_name=_('Sexe'))
    phone        = models.CharField(max_length=30, blank=True, default='', verbose_name=_('Téléphone'))
    email        = models.EmailField(max_length=120, blank=True, default='', verbose_name=_('E-mail'))
    address      = models.CharField(max_length=250, blank=True, default='', verbose_name=_('Adresse'))
    emergency_contact = models.CharField(max_length=160, blank=True, default='',
                                         verbose_name=_("Personne à prévenir"))
    blood_group  = models.CharField(max_length=3, choices=BLOOD_CHOICES, blank=True, default='',
                                    verbose_name=_('Groupe sanguin'))
    allergies    = EncryptedTextField(blank=True, default='', verbose_name=_('Allergies'))
    history      = EncryptedTextField(blank=True, default='', verbose_name=_('Antécédents'))
    treatments   = EncryptedTextField(blank=True, default='', verbose_name=_('Traitements en cours'))
    notes        = EncryptedTextField(blank=True, default='', verbose_name=_('Notes'))
    is_archived  = models.BooleanField(default=False, db_index=True)
    created_at   = models.DateTimeField(auto_now_add=True)
    updated_at   = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['last_name', 'first_name']
        constraints = [
            models.UniqueConstraint(fields=['practitioner', 'account'], condition=Q(account__isnull=False),
                                    name='sante_un_dossier_par_compte'),
        ]

    def __str__(self):
        return self.full_name

    @property
    def full_name(self):
        return ' '.join(x for x in (self.first_name, self.last_name) if x)

    @property
    def initial(self):
        return (self.first_name or self.last_name or '?')[:1].upper()

    @property
    def age(self):
        if not self.birth_date:
            return None
        today = timezone.localdate()
        years = today.year - self.birth_date.year - ((today.month, today.day) < (self.birth_date.month, self.birth_date.day))
        return max(0, years)

    def get_absolute_url(self):
        return reverse('sante:patient', args=[self.pk])


class Appointment(models.Model):
    PENDING, CONFIRMED, DONE, CANCELLED, NOSHOW = 'pending', 'confirmed', 'done', 'cancelled', 'noshow'
    STATUS_CHOICES = [
        (PENDING,   _('En attente')),
        (CONFIRMED, _('Confirmé')),
        (DONE,      _('Terminé')),
        (CANCELLED, _('Annulé')),
        (NOSHOW,    _('Absent')),
    ]
    ACTIVE = (PENDING, CONFIRMED)
    BY_PATIENT, BY_PRO = 'patient', 'pro'

    practitioner = models.ForeignKey(Practitioner, on_delete=models.CASCADE, related_name='appointments')
    patient      = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name='appointments')
    start        = models.DateTimeField(db_index=True)
    end          = models.DateTimeField()
    mode         = models.CharField(max_length=10, choices=MODE_CHOICES, default=MODE_CABINET)
    reason       = EncryptedTextField(blank=True, default='')       # motif donné par le patient
    status       = models.CharField(max_length=10, choices=STATUS_CHOICES, default=CONFIRMED, db_index=True)
    created_by   = models.CharField(max_length=8, default=BY_PATIENT)
    cancelled_by = models.CharField(max_length=8, blank=True, default='')
    reminder_sent = models.BooleanField(default=False)
    created_at   = models.DateTimeField(auto_now_add=True)
    updated_at   = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['start']
        constraints = [
            # Deux rendez-vous en cours ne commencent jamais à la même heure chez un professionnel :
            # la base tranche quand deux personnes valident le même créneau au même instant.
            models.UniqueConstraint(fields=['practitioner', 'start'],
                                    condition=Q(status__in=['pending', 'confirmed']),
                                    name='sante_creneau_unique'),
        ]
        indexes = [models.Index(fields=['practitioner', 'start'], name='sante_rdv_pro_debut')]

    def __str__(self):
        return f'RDV {self.pk}'

    @property
    def get_cname(self):
        return 'Restaurant'

    @property
    def is_active(self):
        return self.status in self.ACTIVE

    @property
    def is_past(self):
        return self.end <= timezone.now()

    @property
    def can_cancel(self):
        return self.is_active and self.start > timezone.now()

    @property
    def mode_icon(self):
        return MODE_ICONS.get(self.mode, 'event')

    @property
    def duration(self):
        return int((self.end - self.start).total_seconds() // 60)

    @classmethod
    def overlapping(cls, practitioner, start, end, exclude_pk=None):
        qs = cls.objects.filter(practitioner=practitioner, status__in=cls.ACTIVE, start__lt=end, end__gt=start)
        return qs.exclude(pk=exclude_pk) if exclude_pk else qs


class Consultation(models.Model):
    """Le compte rendu d'une consultation, dans le dossier du patient."""
    patient      = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name='consultations')
    appointment  = models.OneToOneField(Appointment, on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name='consultation')
    date         = models.DateField(default=datetime.date.today)
    reason       = EncryptedTextField(blank=True, default='')
    observations = EncryptedTextField(blank=True, default='')
    diagnosis    = EncryptedTextField(blank=True, default='')
    prescription = EncryptedTextField(blank=True, default='')
    # Constantes (toutes facultatives)
    weight_kg    = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    height_cm    = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    temperature  = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    bp_systolic  = models.PositiveSmallIntegerField(null=True, blank=True)
    bp_diastolic = models.PositiveSmallIntegerField(null=True, blank=True)
    heart_rate   = models.PositiveSmallIntegerField(null=True, blank=True)
    # L'ordonnance (PDF fabriqué à la demande, sante/pdf.py) est-elle visible du patient dans
    # « Mes rendez-vous santé » ? Seul le texte « prescription » y figure, jamais le reste.
    prescription_shared = models.BooleanField(default=False)
    created_at   = models.DateTimeField(auto_now_add=True)
    updated_at   = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date', '-created_at']

    @property
    def bmi(self):
        if self.weight_kg and self.height_cm:
            m = float(self.height_cm) / 100
            return round(float(self.weight_kg) / (m * m), 1) if m else None
        return None

    @property
    def has_vitals(self):
        return any(v is not None for v in (self.weight_kg, self.height_cm, self.temperature,
                                           self.bp_systolic, self.heart_rate))


class PatientDocument(models.Model):
    KIND_CHOICES = [
        ('ordonnance', _('Ordonnance')),
        ('resultat',   _("Résultat d'analyse")),
        ('imagerie',   _('Imagerie')),
        ('certificat', _('Certificat')),
        ('courrier',   _('Courrier')),
        ('autre',      _('Autre')),
    ]
    patient    = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name='documents')
    title      = models.CharField(max_length=120)
    kind       = models.CharField(max_length=12, choices=KIND_CHOICES, default='autre')
    file       = models.FileField(upload_to=document_path, storage=private_storage, max_length=255)
    # Visible par le patient dans « Mes rendez-vous » (ordonnance, certificat…) : choix du professionnel.
    shared     = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def is_pdf(self):
        return self.file.name.lower().endswith('.pdf')


class AccessLog(models.Model):
    """Journal d'accès à un dossier : qui, quand, quoi. Jamais le contenu."""
    VIEW, CREATE, UPDATE, CONSULT, DOC_ADD, DOC_OPEN, DOC_DELETE, DOC_SHARE, EXPORT, RX_OPEN, RX_SHARE = (
        'view', 'create', 'update', 'consult', 'doc_add', 'doc_open', 'doc_delete', 'doc_share', 'export',
        'rx_open', 'rx_share')
    ACTION_CHOICES = [
        (VIEW,       _('Dossier ouvert')),
        (CREATE,     _('Dossier créé')),
        (UPDATE,     _('Dossier modifié')),
        (CONSULT,    _('Consultation enregistrée')),
        (DOC_ADD,    _('Document ajouté')),
        (DOC_OPEN,   _('Document ouvert')),
        (DOC_DELETE, _('Document supprimé')),
        (DOC_SHARE,  _('Partage du document modifié')),
        (EXPORT,     _('Dossier imprimé')),
        (RX_OPEN,    _('Ordonnance ouverte')),
        (RX_SHARE,   _("Partage de l'ordonnance modifié")),
    ]
    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name='access_logs')
    actor   = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    action  = models.CharField(max_length=12, choices=ACTION_CHOICES)
    at      = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-at']


class Consent(models.Model):
    """Acceptation des Conditions et de la Politique de confidentialité de la section Santé.
    Une ligne par membre et par version des textes (sante/terms.py) : la preuve de la date
    reste, et une nouvelle version redemande l'accord."""
    user        = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='sante_consents')
    version     = models.CharField(max_length=20)
    accepted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'version'], name='sante_accord_unique')]


# ── Fichiers : un document ou un justificatif supprimé (directement, ou parce que le dossier ou
#    le compte du professionnel l'est) ne laisse pas son fichier dans le stockage. ──
def _remove_file(fieldfile):
    try:
        if fieldfile and fieldfile.name:
            fieldfile.storage.delete(fieldfile.name)
    except Exception:
        pass


@receiver(post_delete, sender=PatientDocument)
def _document_deleted(sender, instance, **kwargs):
    _remove_file(instance.file)


@receiver(post_delete, sender=Practitioner)
def _practitioner_deleted(sender, instance, **kwargs):
    _remove_file(instance.licence_document)
    _remove_file(instance.photo)
