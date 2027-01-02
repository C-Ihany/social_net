from django.db import models
from django.utils.text import slugify
from account.models import Account


class Group(models.Model):
    PUBLIC  = 'public'
    PRIVATE = 'private'
    PRIVACY_CHOICES = [(PUBLIC, 'Public'), (PRIVATE, 'Privé')]

    # Un groupe est un lieu d'échange : chaque membre publie. Une page est la vitrine
    # d'un artiste, d'un spécialiste, d'une association… : seul son créateur publie,
    # les autres s'abonnent d'un clic. Même moteur (publications, médias, abonnés).
    KIND_GROUP = 'group'
    KIND_PAGE  = 'page'
    KIND_CHOICES = [(KIND_GROUP, 'Groupe'), (KIND_PAGE, 'Page')]
    RESERVED_SLUGS = {'pages', 'create', 'evenements'}

    # ── Catégories thématiques ────────────────────────────────────
    CAT_SPORT      = 'sport'
    CAT_MUSIQUE    = 'musique'
    CAT_CUISINE    = 'cuisine'
    CAT_TECH       = 'tech'
    CAT_ART        = 'art'
    CAT_EDUCATION  = 'education'
    CAT_VOYAGE     = 'voyage'
    CAT_BUSINESS   = 'business'
    CAT_GAMING     = 'gaming'
    CAT_BIENETRE   = 'bienetre'
    CAT_NATURE     = 'nature'
    CAT_HUMOUR     = 'humour'
    CAT_MADAGASCAR = 'madagascar'
    CAT_FAMILLE    = 'famille'
    CAT_RELIGION   = 'religion'
    CAT_MEDIA      = 'media'
    CAT_AUTRE      = 'autre'
    # Libellés sans emoji : l'icône de catégorie vient de CATEGORY_ICONS
    # (Material Icons) et se rend via le filtre `vz_group_icon`.
    CATEGORY_CHOICES = [
        (CAT_SPORT,      'Sport'),
        (CAT_MUSIQUE,    'Musique'),
        (CAT_CUISINE,    'Cuisine'),
        (CAT_TECH,       'Technologie'),
        (CAT_ART,        'Art & Culture'),
        (CAT_EDUCATION,  'Éducation'),
        (CAT_VOYAGE,     'Voyage'),
        (CAT_BUSINESS,   'Business'),
        (CAT_GAMING,     'Gaming'),
        (CAT_BIENETRE,   'Bien-être'),
        (CAT_NATURE,     'Nature'),
        (CAT_HUMOUR,     'Humour'),
        (CAT_MADAGASCAR, 'Vie locale'),
        (CAT_FAMILLE,    'Famille'),
        (CAT_RELIGION,   'Religion & Spiritualité'),
        (CAT_MEDIA,      'Télévision & Radio'),
        (CAT_AUTRE,      'Autre'),
    ]
    CATEGORY_ICONS = {
        CAT_SPORT: 'directions_run', CAT_MUSIQUE: 'music_note', CAT_CUISINE: 'restaurant',
        CAT_TECH: 'computer', CAT_ART: 'palette', CAT_EDUCATION: 'school', CAT_VOYAGE: 'flight',
        CAT_BUSINESS: 'work', CAT_GAMING: 'sports_esports', CAT_BIENETRE: 'self_improvement',
        CAT_NATURE: 'eco', CAT_HUMOUR: 'mood', CAT_MADAGASCAR: 'public', CAT_FAMILLE: 'family_restroom',
        CAT_RELIGION: 'volunteer_activism', CAT_MEDIA: 'live_tv', CAT_AUTRE: 'forum',
    }

    name        = models.CharField(max_length=100)
    slug        = models.SlugField(max_length=110, unique=True, blank=True)
    description = models.TextField(max_length=500, blank=True)
    cover       = models.ImageField(upload_to='group_covers/', blank=True, null=True)
    avatar      = models.ImageField(
        'photo de profil', upload_to='group_avatars/', blank=True, null=True,
        help_text="Page seulement : sa propre photo de profil. Vide, c'est celle de son créateur qui s'affiche.",
    )
    creator     = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='created_groups')
    members     = models.ManyToManyField(Account, through='GroupMembership', related_name='joined_groups', blank=True)
    privacy     = models.CharField(max_length=10, choices=PRIVACY_CHOICES, default=PUBLIC)
    kind        = models.CharField('type', max_length=10, choices=KIND_CHOICES, default=KIND_GROUP, db_index=True)
    comments_open = models.BooleanField(
        'commentaires ouverts', default=True,
        help_text="Page seulement : décoché, personne d'autre que vous ne peut commenter vos publications.",
    )
    category    = models.CharField(
        max_length=20, choices=CATEGORY_CHOICES, blank=True, default='',
        verbose_name='Catégorie', db_index=True,
    )
    region      = models.CharField(
        max_length=30, blank=True, default='',
        verbose_name='Pays',
        help_text='Pays (pour le filtre "Groupes locaux")',
        db_index=True,
    )
    # ── Page d'une chaîne de télévision ou d'une radio (catégorie « Télévision & Radio ») ──
    STREAM_AUDIO, STREAM_VIDEO = 'audio', 'video'
    STREAM_CHOICES = [(STREAM_AUDIO, 'Radio (son) : lecteur dans la page'),
                      (STREAM_VIDEO, 'Télévision (vidéo) : bouton vers le direct')]
    # Page officielle du réseau : ses publications arrivent dans le fil de tous les membres.
    is_official = models.BooleanField(
        'page officielle', default=False, db_index=True,
        help_text="Ses publications s'affichent dans le fil d'actualité de tous les membres.")
    # Signature affichée sous chaque publication de la page (bloc à part, pas recopiée dans le texte)
    post_signature = models.TextField('signature des publications', max_length=300, blank=True, default='')

    def signature_for(self, body):
        """La signature à afficher sous une publication de la page ; rien si l'auteur
        l'a déjà écrite à la main dans son texte (anciennes publications)."""
        signature = (self.post_signature or '').strip()
        if not self.is_page or not signature:
            return ''
        last_line = signature.splitlines()[-1].strip()
        if last_line and last_line in (body or ''):
            return ''
        return signature

    stream_url  = models.URLField(
        'adresse du direct', max_length=300, blank=True, default='',
        help_text="Chaîne de télévision ou radio : l'adresse (https) de votre diffusion en direct.")
    stream_kind = models.CharField('type de direct', max_length=10, choices=STREAM_CHOICES, blank=True, default='')
    # Fuseau horaire de la grille des programmes (les heures sont celles de la chaîne)
    tz          = models.CharField('fuseau horaire', max_length=64, blank=True, default='')
    created_at  = models.DateTimeField(auto_now_add=True)
    dina        = models.TextField(
        blank=True, default='',
        verbose_name='Charte du groupe (fonction retirée)',
        help_text='Charte communautaire du groupe (règles, engagements, traditions)',
    )

    class Meta:
        verbose_name = 'Groupe'
        verbose_name_plural = 'Groupes'
        ordering = ['-created_at']

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name) or 'group'
            slug = base
            i = 1
            while slug in self.RESERVED_SLUGS or Group.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base}-{i}"
                i += 1
            self.slug = slug
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        from django.urls import reverse
        return reverse('group:detail', args=[self.slug])

    @property
    def is_page(self):
        return self.kind == self.KIND_PAGE

    @property
    def is_media(self):
        """Page d'une chaîne de télévision ou d'une radio : elle a une grille des programmes."""
        return self.kind == self.KIND_PAGE and self.category == self.CAT_MEDIA

    @property
    def zone(self):
        """Le fuseau horaire de la grille (celui de la chaîne), sinon celui du site."""
        import zoneinfo
        from django.conf import settings
        try:
            return zoneinfo.ZoneInfo(self.tz or settings.TIME_ZONE)
        except Exception:  # noqa: BLE001 - fuseau inconnu
            return zoneinfo.ZoneInfo(settings.TIME_ZONE)

    def can_publish(self, user, membership=None):
        """Groupe : tout membre publie. Page : son créateur et ses administrateurs seulement."""
        if not getattr(user, 'is_authenticated', False):
            return False
        if membership is None:
            membership = self.memberships.filter(user=user).first()
        if membership is None:
            return False
        return membership.role == GroupMembership.ADMIN if self.is_page else True

    def can_comment(self, user):
        """Sur une page aux commentaires fermés, seuls ses administrateurs commentent."""
        if not self.is_page or self.comments_open:
            return True
        return self.can_publish(user)

    @property
    def member_count(self):
        return self.members.count()

    def _image_url(self, field):
        if not field or not field.name:
            return None
        try:
            from django.core.files.storage import FileSystemStorage
            if isinstance(field.storage, FileSystemStorage):
                import os
                if not os.path.exists(field.storage.path(field.name)):
                    return None
            return field.url
        except Exception:
            return None

    @property
    def cover_url(self):
        return self._image_url(self.cover)

    @property
    def get_cname(self):
        return 'Group'

    @property
    def avatar_url(self):
        """La photo de profil propre à la page ; None si elle n'en a pas."""
        return self._image_url(self.avatar)


class Page(Group):
    """Les pages (artistes, marques, associations) : même table que les groupes,
    présentées à part dans l'administration."""

    class Meta:
        proxy = True
        verbose_name = 'Page'
        verbose_name_plural = 'Pages'


class GroupMembership(models.Model):
    ADMIN     = 'admin'
    MODERATOR = 'moderator'
    MEMBER    = 'member'
    ROLE_CHOICES = [
        (ADMIN,     'Admin'),
        (MODERATOR, 'Modérateur'),
        (MEMBER,    'Membre'),
    ]

    user       = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='group_memberships')
    group      = models.ForeignKey(Group, on_delete=models.CASCADE, related_name='memberships')
    role       = models.CharField(max_length=12, choices=ROLE_CHOICES, default=MEMBER)
    joined_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Membre de groupe'
        verbose_name_plural = 'Membres de groupe'
        unique_together = ('user', 'group')
        ordering = ['-joined_at']

    def __str__(self):
        return f"{self.user} — {self.group} ({self.role})"

    @property
    def is_admin(self):
        return self.role == self.ADMIN

    @property
    def is_moderator(self):
        return self.role in (self.ADMIN, self.MODERATOR)


class GroupEvent(models.Model):
    group       = models.ForeignKey(Group, on_delete=models.CASCADE, related_name='events')
    organizer   = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='organized_events')
    title       = models.CharField(max_length=150, verbose_name='Titre')
    description = models.TextField(max_length=1000, blank=True, verbose_name='Description')
    location    = models.CharField(max_length=200, blank=True, verbose_name='Lieu')
    event_date  = models.DateTimeField(verbose_name="Date de l'événement")
    created_at  = models.DateTimeField(auto_now_add=True)
    attendees   = models.ManyToManyField(Account, blank=True, related_name='attending_events')

    class Meta:
        verbose_name = 'Événement de groupe'
        verbose_name_plural = 'Événements de groupe'
        ordering = ['event_date']

    def __str__(self):
        return f"{self.title} — {self.group.name}"


class GroupJoinRequest(models.Model):
    """Demande d'adhésion à un groupe privé, en attente de validation par un modérateur."""
    group      = models.ForeignKey(Group, on_delete=models.CASCADE, related_name='join_requests')
    user       = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='group_join_requests')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'group')
        ordering = ['created_at']

    def __str__(self):
        return f"{self.user} → {self.group}"


class PageProgram(models.Model):
    """Une émission de la grille hebdomadaire d'une chaîne (page « Télévision & Radio »).
    Les heures sont celles du fuseau de la page (`Group.tz`). Une émission qui finit après
    minuit a une heure de fin plus petite que son heure de début."""
    DAYS = [(0, 'Lundi'), (1, 'Mardi'), (2, 'Mercredi'), (3, 'Jeudi'), (4, 'Vendredi'), (5, 'Samedi'), (6, 'Dimanche')]
    MAX_PER_PAGE = 400
    group       = models.ForeignKey(Group, on_delete=models.CASCADE, related_name='programs')
    weekday     = models.PositiveSmallIntegerField('jour', choices=DAYS)
    start       = models.TimeField('début')
    end         = models.TimeField('fin', null=True, blank=True)
    title       = models.CharField('émission', max_length=120)
    description = models.CharField('en bref', max_length=300, blank=True, default='')

    class Meta:
        ordering = ['weekday', 'start', 'id']
        indexes = [models.Index(fields=['group', 'weekday', 'start'], name='pageprogram_grid_idx')]
        verbose_name = 'Émission'
        verbose_name_plural = 'Grille des programmes'

    def __str__(self):
        return f'{self.get_weekday_display()} {self.start:%H:%M} — {self.title}'


def program_grid(group, now=None):
    """La grille d'une chaîne, prête à afficher :
    {'days': [{'index', 'label', 'today', 'slots': [émissions]}], 'now': émission en cours ou None,
     'next': la suivante ou None, 'today': 0-6}. « En cours » : commencée, et pas finie (sans heure
    de fin : jusqu'au début de la suivante du même jour)."""
    from django.utils import timezone
    now = (now or timezone.now()).astimezone(group.zone)
    today, clock = now.weekday(), now.time()
    by_day = {i: [] for i in range(7)}
    for slot in group.programs.all():
        by_day[slot.weekday].append(slot)
    current = upcoming = None
    slots = by_day[today]
    for i, slot in enumerate(slots):
        end = slot.end or (slots[i + 1].start if i + 1 < len(slots) else None)
        if slot.start <= clock:
            if end is None or clock < end or end <= slot.start:      # (fin après minuit : encore en cours)
                current = slot
        elif upcoming is None:
            upcoming = slot
    if current is None:          # émission de la veille qui déborde après minuit
        for slot in by_day[(today - 1) % 7]:
            if slot.end and slot.end <= slot.start and clock < slot.end:
                current = slot
    if upcoming is None:
        for offset in range(1, 8):
            later = by_day[(today + offset) % 7]
            if later:
                upcoming = later[0]
                break
    for slot in slots:
        slot.is_now = slot is current
    days = [{'index': i, 'label': label, 'today': i == today, 'slots': by_day[i]} for i, label in PageProgram.DAYS]
    return {'days': days, 'now': current, 'next': upcoming, 'today': today,
            'has_any': any(by_day.values())}
