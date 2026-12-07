from django.db import models
from django.conf import settings
from django.utils.translation import gettext_lazy as _


from regions import COUNTRIES, CURRENCY_CHOICES, DEFAULT_CURRENCY, currency_symbol, format_money

# Les lieux se rangent par pays. Codes de région historiques : des lieux déjà publiés
# les portent ; ils restent valides mais ne sont plus proposés (voir REGION_SELECT).
_LEGACY_REGIONS = [
    ('analamanga',      'Analamanga'),
    ('vakinankaratra',  'Vakinankaratra'),
    ('itasy',           'Itasy'),
    ('bongolava',       'Bongolava'),
    ('haute_matsiatra', 'Haute Matsiatra'),
    ('amoron_maniana',  "Amoron'i Mania"),
    ('vatovavy',        'Vatovavy'),
    ('fitovinany',      'Fitovinany'),
    ('atsimo_atsinanana','Atsimo-Atsinanana'),
    ('atsinanana',      'Atsinanana'),
    ('analanjirofo',    'Analanjirofo'),
    ('alaotra_mangoro', 'Alaotra Mangoro'),
    ('boeny',           'Boeny'),
    ('sofia',           'Sofia'),
    ('betsiboka',       'Betsiboka'),
    ('melaky',          'Melaky'),
    ('atsimo_andrefana','Atsimo-Andrefana'),
    ('androy',          'Androy'),
    ('anosy',           'Anosy'),
    ('menabe',          'Menabe'),
    ('diana',           'Diana'),
    ('sava',            'SAVA'),
]
REGION_SELECT = list(COUNTRIES)                                  # proposé dans les listes
REGION_CHOICES = REGION_SELECT + list(_LEGACY_REGIONS)           # tous les codes valides
_LEGACY_CODES = [code for code, _label in _LEGACY_REGIONS]


def region_filter_codes(region):
    """Codes à chercher pour ce lieu : le pays des codes historiques les ramène aussi."""
    return [region] + _LEGACY_CODES if region == 'mg' else [region]


def region_select_for(current=''):
    """Liste proposée, plus le code historique que porte déjà la fiche."""
    extra = [(current, REGION_LABELS[current])] if current in _LEGACY_CODES else []
    return REGION_SELECT + extra
REGION_LABELS = dict(REGION_CHOICES)
REGION_CODES = set(REGION_LABELS)


def region_search_terms(code):
    """
    Ce qu'il faut chercher dans un texte libre (« régions couvertes » d'un guide)
    pour un lieu choisi dans la liste : son libellé (et, pour un code historique,
    sa clé avec ou sans tirets/underscores).
    """
    # Un code de pays (« fr ») n'est pas cherché tel quel : il se trouverait dans n'importe quel mot.
    terms = [] if len(code) <= 2 else [code, code.replace('_', ' '), code.replace('_', '-')]
    label = REGION_LABELS.get(code)
    if label:
        terms.append(label)
        short = label.split(' — ', 1)[-1]
        terms += [short, short.replace('-', ' ')]
    seen, out = set(), []
    for t in terms:
        t = (t or '').strip()
        if len(t) >= 2 and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out

LIEU_CATEGORY_ICONS = {
    'nature': 'forest', 'plage': 'waves', 'histoire': 'museum', 'faune': 'pets',
    'montagne': 'landscape', 'circuit': 'route', 'ville': 'location_city', 'aventure': 'sports',
}

LIEU_CATEGORY_CHOICES = [
    ('nature',     _('Nature & Paysages')),
    ('plage',      _('Plages & Côtes')),
    ('histoire',   _('Histoire & Culture')),
    ('faune',      _('Faune & Parcs naturels')),
    ('montagne',   _('Montagnes & Randonnées')),
    ('circuit',    _('Circuits & Routes')),
    ('ville',      _('Villes & Villages')),
    ('aventure',   _('Aventure & Sport')),
]

TRANSPORT_CHOICES = [
    ('voiture',    _('Voiture')),
    ('moto',       _('Moto')),
    ('4x4',        _('4×4 / Tout-terrain')),
    ('bateau',     _('Bateau / Pirogue')),
    ('velo',       _('Vélo')),
    ('pieds',      _('À pied')),
    ('taxi_brousse',_('Taxi collectif')),
    ('avion',      _('Avion')),
]


class LieuTouristique(models.Model):
    name        = models.CharField(max_length=200, verbose_name=_('Nom du lieu'))
    slug        = models.SlugField(max_length=220, unique=True, blank=True)
    description = models.TextField(verbose_name=_('Description'))
    category    = models.CharField(max_length=20, choices=LIEU_CATEGORY_CHOICES,
                                   default='nature', verbose_name=_('Catégorie'))
    region      = models.CharField(max_length=30, choices=REGION_CHOICES,
                                   blank=True, default='', verbose_name=_('Région'), db_index=True)
    address     = models.CharField(max_length=250, blank=True, default='',
                                   verbose_name=_('Adresse / GPS'))
    best_period = models.CharField(max_length=120, blank=True, default='',
                                   verbose_name=_('Meilleure période pour visiter'))
    entry_fee   = models.CharField(max_length=80, blank=True, default='',
                                   verbose_name=_('Entrée / Tarif'))
    tips        = models.TextField(blank=True, default='', verbose_name=_('Conseils pratiques'))
    added_by    = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name='lieux_ajoutes')
    is_approved = models.BooleanField(default=False, verbose_name=_('Approuvé'), db_index=True)
    views_count = models.PositiveIntegerField(default=0)
    created_at  = models.DateTimeField(auto_now_add=True)
    updated_at  = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = _('Lieu touristique')
        verbose_name_plural = _('Lieux touristiques')

    def __str__(self):
        return self.name

    @property
    def get_cname(self):
        # Type lu par notification.utils.LazyNotificationEncoder : « Restaurant » est son
        # rendu générique (verbe + lien), utilisé ici pour « votre lieu est approuvé ».
        return 'Restaurant'

    def get_primary_image(self):
        """Photo principale ou None. Lit self.images.all() pour profiter du cache de
        prefetch_related('images') (l'ordre du modèle met déjà la principale en tête)."""
        images = list(self.images.all())
        if not images:
            return None
        return next((img for img in images if img.is_primary), images[0])

    def save(self, *args, **kwargs):
        if not self.slug:
            from django.utils.text import slugify
            # Le convertisseur d'URL <slug:> n'accepte que l'ASCII : un nom sans lettre
            # latine (arabe, amharique, « !!! ») donnerait un slug vide → repli « lieu ».
            base = slugify(self.name)[:200] or 'lieu'
            slug = base
            n = 1
            while LieuTouristique.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f'{base}-{n}'; n += 1
            self.slug = slug
        super().save(*args, **kwargs)


class LieuImage(models.Model):
    lieu       = models.ForeignKey(LieuTouristique, on_delete=models.CASCADE,
                                   related_name='images')
    image      = models.ImageField(upload_to='tourisme/lieux/%Y/%m/')
    caption    = models.CharField(max_length=200, blank=True, default='')
    is_primary = models.BooleanField(default=False)
    order      = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['-is_primary', 'order']


class GuideTouristique(models.Model):
    user        = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                        related_name='guide_profile',
                                        verbose_name=_('Utilisateur'))
    bio         = models.TextField(verbose_name=_('Présentation / Bio'))
    languages   = models.CharField(max_length=250, blank=True, default='',
                                   verbose_name=_('Langues parlées'),
                                   help_text=_('Ex : Français, Anglais, Swahili'))
    regions_covered = models.TextField(blank=True, default='',
                                       verbose_name=_('Régions couvertes'))
    transport_modes = models.CharField(max_length=250, blank=True, default='',
                                       verbose_name=_('Moyens de déplacement'),
                                       help_text=_('Ex: Voiture, 4×4, Pirogue'))
    specialities = models.CharField(max_length=250, blank=True, default='',
                                    verbose_name=_('Spécialités / Types de circuit'),
                                    help_text=_('Ex: Faune, Randonnée, Culturel'))
    conditions  = models.TextField(blank=True, default='',
                                   verbose_name=_('Conditions & Tarifs'),
                                   help_text=_('Prix journalier, inclusions, exclusions…'))
    prix_jour   = models.DecimalField(max_digits=10, decimal_places=0,
                                      null=True, blank=True,
                                      verbose_name=_('Prix indicatif / jour'))
    # Devise du tarif journalier (proposée d'après le pays du guide ; l'existant reste en MGA)
    currency    = models.CharField(max_length=3, choices=CURRENCY_CHOICES, default=DEFAULT_CURRENCY,
                                   verbose_name=_('Devise'))
    phone       = models.CharField(max_length=30, blank=True, default='',
                                   verbose_name=_('Téléphone / WhatsApp'))
    years_experience = models.PositiveSmallIntegerField(default=0,
                                                         verbose_name=_('Années d\'expérience'))
    max_group_size   = models.PositiveSmallIntegerField(default=10,
                                                         verbose_name=_('Taille max du groupe'))
    photo       = models.ImageField(upload_to='tourisme/guides/%Y/%m/',
                                    null=True, blank=True, verbose_name=_('Photo'))
    is_verified = models.BooleanField(default=False, verbose_name=_('Guide vérifié'), db_index=True)
    is_active   = models.BooleanField(default=True, verbose_name=_('Disponible'), db_index=True)
    lieux_favoris = models.ManyToManyField(LieuTouristique, blank=True,
                                            related_name='guides',
                                            verbose_name=_('Lieux couverts'))
    created_at  = models.DateTimeField(auto_now_add=True)
    updated_at  = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-is_verified', '-created_at']
        verbose_name = _('Guide touristique')
        verbose_name_plural = _('Guides touristiques')

    def __str__(self):
        # Account étend AbstractBaseUser (pas AbstractUser) → pas de get_full_name()
        return f'Guide: {self.user.username}'

    @property
    def formatted_prix_jour(self):
        return format_money(self.prix_jour, self.currency) if self.prix_jour else ''

    @property
    def currency_symbol(self):
        return currency_symbol(self.currency)

    @property
    def display_name(self):
        # Account n'a pas first_name/last_name — on utilise uniquement username
        return self.user.username

    @property
    def whatsapp_number(self):
        """Numéro au format attendu par wa.me (chiffres, indicatif pays compris), ou ''
        si le numéro saisi est local (« 034… ») : le lien serait faux."""
        raw = (self.phone or '').strip()
        digits = ''.join(c for c in raw if c.isdigit())
        if raw.startswith('+'):
            pass
        elif digits.startswith('00'):
            digits = digits[2:]
        elif digits.startswith('0'):
            return ''
        return digits if 8 <= len(digits) <= 15 else ''

    @property
    def transport_list(self):
        return [t.strip() for t in self.transport_modes.split(',') if t.strip()]

    @property
    def language_list(self):
        return [l.strip() for l in self.languages.split(',') if l.strip()]


class LieuAvis(models.Model):
    """Avis / note laissé par un utilisateur sur un lieu touristique."""
    RATING_CHOICES = [(i, str(i)) for i in range(1, 6)]

    lieu      = models.ForeignKey(LieuTouristique, on_delete=models.CASCADE,
                                  related_name='avis', verbose_name=_('Lieu'))
    author    = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                  related_name='avis_tourisme', verbose_name=_('Auteur'))
    rating    = models.PositiveSmallIntegerField(choices=RATING_CHOICES, default=5,
                                                  verbose_name=_('Note (1-5)'))
    comment   = models.TextField(verbose_name=_('Commentaire'))
    visited_at = models.DateField(null=True, blank=True, verbose_name=_('Date de visite'))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        unique_together = [('lieu', 'author')]   # 1 avis par utilisateur par lieu
        verbose_name = _('Avis')
        verbose_name_plural = _('Avis')

    def __str__(self):
        return f'{self.author.username} → {self.lieu.name} ({self.rating}★)'

