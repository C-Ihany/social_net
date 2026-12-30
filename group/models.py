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
    RESERVED_SLUGS = {'pages', 'create'}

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
        (CAT_AUTRE,      'Autre'),
    ]
    CATEGORY_ICONS = {
        CAT_SPORT: 'directions_run', CAT_MUSIQUE: 'music_note', CAT_CUISINE: 'restaurant',
        CAT_TECH: 'computer', CAT_ART: 'palette', CAT_EDUCATION: 'school', CAT_VOYAGE: 'flight',
        CAT_BUSINESS: 'work', CAT_GAMING: 'sports_esports', CAT_BIENETRE: 'self_improvement',
        CAT_NATURE: 'eco', CAT_HUMOUR: 'mood', CAT_MADAGASCAR: 'public', CAT_FAMILLE: 'family_restroom',
        CAT_RELIGION: 'volunteer_activism', CAT_AUTRE: 'forum',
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
