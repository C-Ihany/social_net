"""
boutique/models.py — les boutiques du Bazar : un commerçant ouvre sa boutique, y range ses
articles par rayon, et reçoit des commandes (panier, livraison ou retrait).

    Shop ─┬─ Section (rayon) ─ Product
          └─ Order ─┬─ OrderLine     (photo figée du panier + quantité que la boutique peut fournir)
                    └─ OrderEvent    (historique)
    Cart (un par membre et par boutique) ─ CartLine

Ce qui distingue une commande de boutique d'une commande de restaurant : la boutique
vérifie d'abord ses rayons. S'il manque quelque chose, c'est l'acheteur qui décide :
prendre ce qui est disponible, attendre que tout soit là, ou annuler (voir Order).

Les annonces du Bazar (un objet, un vendeur) restent à part : bazar.Annonce.
Toutes les sommes sont dans la devise de la boutique, sans décimales (comme le Bazar).
"""
import re
import secrets

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _

DAYS = [_('Lundi'), _('Mardi'), _('Mercredi'), _('Jeudi'), _('Vendredi'), _('Samedi'), _('Dimanche')]
DAYS_SHORT = [_('Lun'), _('Mar'), _('Mer'), _('Jeu'), _('Ven'), _('Sam'), _('Dim')]


def _clock(value):
    """'07:30' → « 7h30 » (« 7:30 » en anglais)."""
    from django.utils.translation import get_language
    h, m = value.split(':')
    if (get_language() or 'fr').startswith('en'):
        return f'{int(h)}:{m}'
    return f'{int(h)}h' + (m if m != '00' else '')


def hours_runs(hours):
    """Les jours qui se suivent avec les mêmes heures, regroupés :
    [('Lun–Sam', '7h', '19h'), ('Dim', '8h', '12h')]."""
    days = []
    for i in range(7):
        slot = (hours or {}).get(str(i))
        if isinstance(slot, (list, tuple)) and len(slot) == 2:
            days.append((i, tuple(slot)))
    runs = []
    for i, slot in days:
        if runs and runs[-1][1] == i - 1 and runs[-1][2] == slot:
            runs[-1][1] = i
        else:
            runs.append([i, i, slot])
    out = []
    for first, last, (start, end) in runs:
        if first == 0 and last == 6:
            label = str(_('Tous les jours'))
        elif first == last:
            label = str(DAYS_SHORT[first])
        else:
            label = f'{DAYS_SHORT[first]}–{DAYS_SHORT[last]}'
        out.append((label, _clock(start), _clock(end)))
    return out


def hours_summary(hours):
    """Résumé sur une ligne (« Lun–Sam 7h–19h · Dim 8h–12h »)."""
    return ' · '.join(f'{label} {start}–{end}' for label, start, end in hours_runs(hours))


_LEGACY_TIME = re.compile(r'(?<!\d)(\d{1,2})\s?(?:[hH]\s?(\d{2})?|:(\d{2}))(?![\dA-Za-zÀ-ÿ])')
_LEGACY_RANGE = re.compile(r'^\s*(\S+)\s*(?:-|–|—|à|a|to)\s*(\S+)\s*$')


def tidy_hours_text(text):
    """L'ancien texte libre, remis au propre quand on y reconnaît des heures :
    « 07H00 - 20H00 » → « 7h – 20h ». Le reste du texte n'est pas touché."""
    def clock(match):
        hour, minute = int(match.group(1)), match.group(2) or match.group(3) or '00'
        if hour > 24 or int(minute) > 59:
            return match.group(0)
        return _clock(f'{hour}:{minute}')
    text = _LEGACY_TIME.sub(clock, (text or '').strip())
    only_two = _LEGACY_RANGE.match(text)
    if only_two and all(part[0].isdigit() for part in only_two.groups()):
        return f'{only_two.group(1)} – {only_two.group(2)}'
    return text


from regions import CURRENCY_CHOICES, DEFAULT_CURRENCY, REGION_CHOICES, currency_symbol, format_money


def _fmt(value, currency):
    return '' if value is None else format_money(value, currency)


class Shop(models.Model):
    CATEGORY_CHOICES = [
        ('alimentation', _('Alimentation & Boissons')),
        ('mode',         _('Mode & Vêtements')),
        ('beaute',       _('Beauté & Soins')),
        ('electronique', _('Électronique & Informatique')),
        ('maison',       _('Maison & Mobilier')),
        ('materiaux',    _('Matériaux & Bricolage')),
        ('agriculture',  _('Agriculture & Élevage')),
        ('artisanat',    _('Artisanat & Art')),
        ('librairie',    _('Livres & Papeterie')),
        ('enfants',      _('Bébé & Enfants')),
        ('sports',       _('Sports & Loisirs')),
        ('auto',         _('Automobile & Moto')),
        ('autre',        _('Autre')),
    ]
    CATEGORY_ICONS = {
        'alimentation': 'local_grocery_store', 'mode': 'checkroom', 'beaute': 'spa',
        'electronique': 'devices', 'maison': 'chair', 'materiaux': 'construction',
        'agriculture': 'agriculture', 'artisanat': 'palette', 'librairie': 'menu_book',
        'enfants': 'child_friendly', 'sports': 'sports_soccer', 'auto': 'directions_car',
        'autre': 'storefront',
    }

    @property
    def has_position(self):
        return self.latitude is not None and self.longitude is not None

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                              related_name='shops', verbose_name=_('Propriétaire'))
    name        = models.CharField(max_length=120, verbose_name=_('Nom de la boutique'))
    slug        = models.SlugField(max_length=140, unique=True, blank=True)
    description = models.TextField(blank=True, default='', verbose_name=_('Présentation'))
    category    = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default='autre',
                                   verbose_name=_('Catégorie'), db_index=True)
    logo   = models.ImageField(upload_to='boutique/logos/%Y/%m/', null=True, blank=True, verbose_name=_('Logo'))
    banner = models.ImageField(upload_to='boutique/bannieres/%Y/%m/', null=True, blank=True, verbose_name=_('Bannière'))

    phone   = models.CharField(max_length=30, blank=True, default='', verbose_name=_('Téléphone / WhatsApp'))
    address = models.CharField(max_length=250, verbose_name=_('Adresse'),
                               help_text=_('Ville, quartier, rue, repère'))
    region  = models.CharField(max_length=30, choices=REGION_CHOICES, blank=True, default='',
                               verbose_name=_('Pays'), db_index=True)
    # Repère sur la carte, posé par le commerçant (facultatif)
    latitude  = models.FloatField(null=True, blank=True, verbose_name=_('Latitude'),
                                  validators=[MinValueValidator(-90), MaxValueValidator(90)])
    longitude = models.FloatField(null=True, blank=True, verbose_name=_('Longitude'),
                                  validators=[MinValueValidator(-180), MaxValueValidator(180)])
    opening_hours = models.CharField(max_length=250, blank=True, default='', verbose_name=_('Horaires'),
                                     help_text=_('Ex : Lun–Sam 8h–18h'))

    # Horaires choisis jour par jour : {"0": ["08:00", "18:00"], …}, 0 = lundi ; un jour absent est fermé.
    # `opening_hours` reste le texte libre des boutiques créées avant ce choix.
    hours = models.JSONField(default=dict, blank=True, verbose_name=_('Jours et heures d\'ouverture'))

    is_open = models.BooleanField(default=True, verbose_name=_('Ouverte (accepte les commandes)'), db_index=True)
    offers_delivery = models.BooleanField(default=True, verbose_name=_('Propose la livraison'))
    offers_pickup   = models.BooleanField(default=True, verbose_name=_('Propose le retrait en boutique'))
    delivery_fee = models.DecimalField(max_digits=12, decimal_places=0, default=0, verbose_name=_('Frais de livraison'))
    delivery_zones = models.CharField(max_length=250, blank=True, default='', verbose_name=_('Zones livrées'),
                                      help_text=_('Les villes ou quartiers où vous livrez'))
    delivery_delay = models.CharField(max_length=120, blank=True, default='', verbose_name=_('Délai de livraison'),
                                      help_text=_('Ex : le jour même, sous 48 h'))
    min_order = models.DecimalField(max_digits=12, decimal_places=0, default=0, verbose_name=_('Commande minimum'))
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES, default=DEFAULT_CURRENCY,
                                verbose_name=_('Devise'))

    is_approved = models.BooleanField(default=False, verbose_name=_('Approuvée par Vazimba'), db_index=True)
    is_active   = models.BooleanField(default=True, verbose_name=_('Active'), db_index=True)
    views_count = models.PositiveIntegerField(default=0, verbose_name=_('Vues'))
    created_at  = models.DateTimeField(auto_now_add=True)
    updated_at  = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = _('Boutique')
        verbose_name_plural = _('Boutiques')
        indexes = [models.Index(fields=['region', 'is_approved', 'is_active'], name='boutique_shop_region_idx')]

    @property
    def hours_display(self):
        """Les horaires à afficher : ceux choisis jour par jour, sinon l'ancien texte libre."""
        return hours_summary(self.hours) or tidy_hours_text(self.opening_hours)

    @property
    def hours_lines(self):
        """Les horaires ligne par ligne pour l'affichage : [{'days': 'Lun–Sam', 'times': '7h – 19h'}].
        L'ancien texte libre tient sur une seule ligne, sans jours."""
        runs = hours_runs(self.hours)
        if runs:
            return [{'days': label, 'times': f'{start} – {end}'} for label, start, end in runs]
        legacy = tidy_hours_text(self.opening_hours)
        return [{'days': '', 'times': legacy}] if legacy else []

    def __str__(self):
        return self.name

    @property
    def get_cname(self):
        return 'Restaurant'      # rendu générique des notifications (verbe + lien)

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name)[:120] or 'boutique'
            # Mots pris par les adresses de la section (boutique/urls.py)
            if base in ('mes-commandes', 'ma-boutique', 'commande', 'ouvrir'):
                base += '-shop'
            slug, n = base, 1
            while Shop.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f'{base}-{n}'
                n += 1
            self.slug = slug
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse('boutique:shop', args=[self.slug])

    @property
    def is_visible(self):
        return self.is_approved and self.is_active

    @property
    def can_order(self):
        return self.is_visible and self.is_open and (self.offers_delivery or self.offers_pickup)

    @property
    def icon(self):
        return self.CATEGORY_ICONS.get(self.category, 'storefront')

    @property
    def currency_symbol(self):
        return currency_symbol(self.currency)

    @property
    def formatted_delivery_fee(self):
        return _('Livraison gratuite') if not self.delivery_fee else _fmt(self.delivery_fee, self.currency)

    @property
    def formatted_min_order(self):
        return _fmt(self.min_order, self.currency) if self.min_order else ''

    @property
    def whatsapp_number(self):
        from bazar.models import whatsapp_digits
        return whatsapp_digits(self.phone)

    def increment_views(self):
        Shop.objects.filter(pk=self.pk).update(views_count=models.F('views_count') + 1)

    @property
    def rating(self):
        """Note moyenne et nombre d'avis visibles : {'avg': 4.6, 'count': 12} (avg None sans avis)."""
        if not hasattr(self, '_rating'):
            data = self.reviews.filter(is_hidden=False, product__isnull=True).aggregate(avg=models.Avg('rating'), count=models.Count('id'))
            self._rating = {'avg': round(data['avg'], 1) if data['avg'] is not None else None, 'count': data['count']}
        return self._rating


class Section(models.Model):
    """Un rayon de la boutique : « Épicerie », « Chaussures », « Nouveautés »…"""
    shop  = models.ForeignKey(Shop, on_delete=models.CASCADE, related_name='sections', verbose_name=_('Boutique'))
    name  = models.CharField(max_length=80, verbose_name=_('Nom du rayon'))
    order = models.PositiveSmallIntegerField(default=0, verbose_name=_('Ordre'))

    class Meta:
        ordering = ['order', 'id']
        verbose_name = _('Rayon')
        verbose_name_plural = _('Rayons')

    def __str__(self):
        return f'{self.shop.name} › {self.name}'


class Product(models.Model):
    # Un article se met au panier et se commande. Un service se prend sur place, à la
    # boutique (jeu à la minute, impression, connexion…) : ni panier ni stock, mais un
    # tarif à l'unité et, au besoin, une liste de ce qui est proposé.
    ARTICLE = 'article'
    SERVICE = 'service'
    KIND_CHOICES = [(ARTICLE, _('Article à vendre')), (SERVICE, _('Service sur place'))]

    shop    = models.ForeignKey(Shop, on_delete=models.CASCADE, related_name='products', verbose_name=_('Boutique'))
    kind    = models.CharField(max_length=10, choices=KIND_CHOICES, default=ARTICLE, verbose_name=_('Type'))
    section = models.ForeignKey(Section, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='products', verbose_name=_('Rayon'))
    name        = models.CharField(max_length=140, verbose_name=_("Nom de l'article"))
    description = models.TextField(blank=True, default='', verbose_name=_('Description'),
                                   help_text=_('Taille, couleur, poids, matière, conditionnement…'))
    price = models.DecimalField(max_digits=12, decimal_places=0, verbose_name=_('Prix'))
    price_unit = models.CharField(max_length=40, blank=True, default='', verbose_name=_('Pour'),
                                  help_text=_('Ce que couvre ce prix : 15 min, l’heure, la page, le kg… Laissez vide pour un prix à la pièce.'))
    options_title = models.CharField(max_length=60, blank=True, default='', verbose_name=_('Titre de la liste'),
                                     help_text=_('Ex : Jeux disponibles, Formats, Parfums'))
    image = models.ImageField(upload_to='boutique/articles/%Y/%m/', null=True, blank=True, verbose_name=_('Photo'))
    # Vide = stock non suivi (l'article reste commandable tant qu'il est « en vente »)
    stock = models.PositiveIntegerField(null=True, blank=True, verbose_name=_('Quantité en stock'),
                                        help_text=_('Laissez vide si vous ne comptez pas votre stock.'))
    is_available = models.BooleanField(default=True, verbose_name=_('En vente'), db_index=True)
    order = models.PositiveSmallIntegerField(default=0, verbose_name=_('Ordre'))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['section__order', 'order', '-id']
        verbose_name = _('Article')
        verbose_name_plural = _('Articles')
        indexes = [models.Index(fields=['shop', 'is_available'], name='boutique_product_shop_idx')]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('boutique:product', args=[self.shop.slug, self.pk])

    @property
    def formatted_price(self):
        return _fmt(self.price, self.shop.currency)

    @property
    def rating(self):
        """Note moyenne et nombre d'avis visibles sur cet article (comme Shop.rating)."""
        if not hasattr(self, '_rating'):
            data = self.reviews.filter(is_hidden=False).aggregate(avg=models.Avg('rating'), count=models.Count('id'))
            self._rating = {'avg': round(data['avg'], 1) if data['avg'] is not None else None, 'count': data['count']}
        return self._rating

    @property
    def is_service(self):
        return self.kind == self.SERVICE

    @property
    def price_label(self):
        """Prix affiché : « 1 000 Ar / 15 min » quand une unité est donnée."""
        return f'{self.formatted_price} / {self.price_unit}' if self.price_unit else self.formatted_price

    @property
    def gallery(self):
        """Toutes les photos de l'article, la principale d'abord."""
        images = [self.image] if self.image else []
        return images + [p.image for p in self.photos.all() if p.image]

    @property
    def option_list(self):
        """Les éléments de la liste au choix (nom, image facultative), dans l'ordre de saisie."""
        return list(self.choices.all())

    @property
    def orderable(self):
        """Peut aller au panier : un article en vente et en stock (jamais un service)."""
        return not self.is_service and self.in_stock

    @property
    def in_stock(self):
        if self.is_service:
            return self.is_available
        return self.is_available and (self.stock is None or self.stock > 0)

    @property
    def max_quantity(self):
        """Ce qu'un acheteur peut mettre au panier d'un coup."""
        return 99 if self.stock is None else min(99, self.stock)

    @property
    def low_stock(self):
        return not self.is_service and self.stock is not None and 0 < self.stock <= 3


# ═══════════════════════════════════════════════════════════════════════════════
# Panier : un par membre et par boutique (on peut préparer plusieurs boutiques)
# ═══════════════════════════════════════════════════════════════════════════════

class Cart(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='shop_carts')
    shop = models.ForeignKey(Shop, on_delete=models.CASCADE, related_name='carts')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'shop'], name='boutique_cart_unique')]
        verbose_name = _('Panier')
        verbose_name_plural = _('Paniers')

    def __str__(self):
        return f'Panier {self.user_id} @ {self.shop.name}'


class CartLine(models.Model):
    cart = models.ForeignKey(Cart, on_delete=models.CASCADE, related_name='lines')
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='cart_lines')
    quantity = models.PositiveSmallIntegerField(default=1)
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['added_at', 'id']
        constraints = [models.UniqueConstraint(fields=['cart', 'product'], name='boutique_cartline_unique')]

    @property
    def line_total(self):
        return self.product.price * self.quantity


class ShopFollow(models.Model):
    """Un membre suit une boutique : les articles qu'elle annonce arrivent dans son fil."""
    shop    = models.ForeignKey(Shop, on_delete=models.CASCADE, related_name='followers', verbose_name=_('boutique'))
    user    = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='shop_follows',
                                verbose_name=_('abonné'))
    created = models.DateTimeField(_('depuis le'), default=timezone.now)

    class Meta:
        verbose_name = _('abonné de boutique')
        verbose_name_plural = _('abonnés de boutique')
        constraints = [models.UniqueConstraint(fields=['shop', 'user'], name='shopfollow_unique')]

    def __str__(self):
        return f'{self.user} suit {self.shop}'


# ═══════════════════════════════════════════════════════════════════════════════
# Commandes
# ═══════════════════════════════════════════════════════════════════════════════

class OrderError(Exception):
    """Action impossible dans l'état actuel de la commande (message montrable à l'utilisateur)."""


class Order(models.Model):
    """
    Parcours :
        pending ──(tout est là)────────────────────────► confirmed ─► ready ─► shipping ─► delivered
           │                                                 ▲           └──(retrait)──────────┘
           ├─(il manque des articles)─► partial ─┬─ l'acheteur prend ce qu'il y a ─┘
           │                               ▲     ├─ l'acheteur attend ─► waiting ──(tout est arrivé)─► confirmed
           │                               └─────┼──(la boutique met à jour ce qu'elle a)──┘
           └─(rien / refus)─► refused            └─ l'acheteur annule ─► cancelled
    """
    PENDING, PARTIAL, WAITING, CONFIRMED = 'pending', 'partial', 'waiting', 'confirmed'
    READY, SHIPPING, DELIVERED, CANCELLED, REFUSED = 'ready', 'shipping', 'delivered', 'cancelled', 'refused'

    STATUS_CHOICES = [
        (PENDING,   _('En attente de la boutique')),
        (PARTIAL,   _('Disponibilité partielle')),
        (WAITING,   _('En attente des articles manquants')),
        (CONFIRMED, _('Confirmée')),
        (READY,     _('Prête')),
        (SHIPPING,  _('En cours de livraison')),
        (DELIVERED, _('Remise au client')),
        (CANCELLED, _('Annulée')),
        (REFUSED,   _('Refusée par la boutique')),
    ]
    FINAL = {DELIVERED, CANCELLED, REFUSED}
    # Tant que la boutique n'a pas commencé à préparer, l'acheteur peut se retirer
    CUSTOMER_CANCEL = {PENDING, PARTIAL, WAITING, CONFIRMED}
    SHOP_REVIEW = {PENDING, WAITING, PARTIAL}

    MODE_DELIVERY, MODE_PICKUP = 'delivery', 'pickup'
    MODE_CHOICES = [(MODE_DELIVERY, _('Livraison')), (MODE_PICKUP, _('Retrait en boutique'))]

    PAYMENT_CHOICES = [
        ('cash',   _('Espèces à la réception')),
        ('mobile', _('Mobile money')),
        ('autre',  _("À convenir avec la boutique")),
    ]

    number   = models.CharField(max_length=12, unique=True, editable=False, verbose_name=_('N° de commande'))
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                 related_name='shop_orders', verbose_name=_('Client'))
    shop     = models.ForeignKey(Shop, on_delete=models.PROTECT, related_name='orders', verbose_name=_('Boutique'))
    status   = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING,
                                verbose_name=_('Statut'), db_index=True)
    mode     = models.CharField(max_length=10, choices=MODE_CHOICES, default=MODE_DELIVERY, verbose_name=_('Mode'))
    payment_method = models.CharField(max_length=10, choices=PAYMENT_CHOICES, default='cash', verbose_name=_('Paiement'))

    customer_name    = models.CharField(max_length=80, verbose_name=_('Nom du client'))
    customer_phone   = models.CharField(max_length=30, verbose_name=_('Téléphone du client'))
    delivery_address = models.CharField(max_length=250, blank=True, default='', verbose_name=_('Adresse de livraison'))
    note      = models.TextField(blank=True, default='', verbose_name=_('Message à la boutique'))
    # Ce que la boutique répond quand il manque des articles (« le reste arrive vendredi »)
    shop_note = models.CharField(max_length=300, blank=True, default='', verbose_name=_('Message de la boutique'))
    refusal_reason = models.CharField(max_length=200, blank=True, default='', verbose_name=_('Motif'))

    subtotal     = models.DecimalField(max_digits=12, decimal_places=0, default=0)
    delivery_fee = models.DecimalField(max_digits=12, decimal_places=0, default=0)
    total        = models.DecimalField(max_digits=12, decimal_places=0, default=0)
    currency     = models.CharField(max_length=3, choices=CURRENCY_CHOICES, default=DEFAULT_CURRENCY,
                                    verbose_name=_('Devise'))
    stock_taken  = models.BooleanField(default=False, editable=False)   # le stock a été décompté à la confirmation

    created_at   = models.DateTimeField(auto_now_add=True, db_index=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    ready_at     = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    closed_at    = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = _('Commande')
        verbose_name_plural = _('Commandes')
        indexes = [
            models.Index(fields=['shop', 'status', '-created_at'], name='boutique_order_shop_idx'),
            models.Index(fields=['customer', '-created_at'],       name='boutique_order_customer_idx'),
        ]

    def __str__(self):
        return f'Commande {self.number} — {self.shop.name}'

    @property
    def get_cname(self):
        return 'Order'           # rendu générique des notifications

    def save(self, *args, **kwargs):
        if not self.number:
            while True:
                candidate = 'BQ-' + secrets.token_hex(3).upper()
                if not Order.objects.filter(number=candidate).exists():
                    self.number = candidate
                    break
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse('boutique:order', args=[self.number])

    # ── Lecture ───────────────────────────────────────────────────────────────
    @property
    def is_delivery(self):
        return self.mode == self.MODE_DELIVERY

    @property
    def is_final(self):
        return self.status in self.FINAL

    @property
    def is_cancelled(self):
        return self.status in (self.CANCELLED, self.REFUSED)

    @property
    def needs_shop(self):
        """La boutique a quelque chose à faire."""
        return self.status in (self.PENDING, self.WAITING, self.CONFIRMED, self.READY, self.SHIPPING)

    @property
    def needs_customer(self):
        return self.status == self.PARTIAL

    @property
    def formatted_total(self):
        return _fmt(self.total, self.currency)

    @property
    def formatted_subtotal(self):
        return _fmt(self.subtotal, self.currency)

    @property
    def formatted_delivery_fee(self):
        return _('Gratuite') if not self.delivery_fee else _fmt(self.delivery_fee, self.currency)

    @property
    def status_label(self):
        if self.status == self.DELIVERED and self.is_delivery:
            return _('Livrée')
        return self.get_status_display()

    @property
    def status_tone(self):
        return {self.PARTIAL: 'warning', self.WAITING: 'warning', self.DELIVERED: 'success',
                self.CANCELLED: 'danger', self.REFUSED: 'danger', self.PENDING: 'soft'}.get(self.status, 'accent')

    @property
    def progress_steps(self):
        flow = [self.PENDING, self.CONFIRMED, self.READY]
        labels = {self.PENDING: _('Envoyée'), self.CONFIRMED: _('Confirmée'), self.READY: _('Prête'),
                  self.SHIPPING: _('En livraison'),
                  self.DELIVERED: _('Livrée') if self.is_delivery else _('Remise')}
        if self.is_delivery:
            flow.append(self.SHIPPING)
        flow.append(self.DELIVERED)
        position = {self.PARTIAL: 0, self.WAITING: 0}.get(
            self.status, flow.index(self.status) if self.status in flow else -1)
        return [{'label': labels[s], 'done': i <= position, 'current': i == position} for i, s in enumerate(flow)]

    def partial_summary(self):
        """Ce que vaudrait la commande réduite à ce que la boutique peut fournir."""
        lines = list(self.lines.all())
        subtotal = sum((l.unit_price * (l.available or 0) for l in lines), 0)
        return {'subtotal': subtotal, 'total': subtotal + self.delivery_fee,
                'formatted_total': _fmt(subtotal + self.delivery_fee, self.currency),
                'missing': [l for l in lines if l.available is not None and l.available < l.ordered_quantity],
                'kept': sum(1 for l in lines if (l.available or 0) > 0)}

    # ── Écriture : chaque méthode vérifie l'état, jamais les droits (voir les vues) ──
    def _log(self, by, note=''):
        OrderEvent.objects.create(order=self, status=self.status, by=by, note=(note or '')[:300])

    def _recompute(self):
        self.subtotal = sum((l.line_total for l in self.lines.all()), 0)
        self.total = self.subtotal + self.delivery_fee

    def _take_stock(self):
        if self.stock_taken:
            return
        for line in self.lines.select_related('product'):
            p = line.product
            if p is not None and p.stock is not None and line.quantity:
                Product.objects.filter(pk=p.pk).update(stock=max(0, p.stock - line.quantity))
        self.stock_taken = True

    def _give_back_stock(self):
        if not self.stock_taken:
            return
        for line in self.lines.select_related('product'):
            if line.product is not None and line.product.stock is not None and line.quantity:
                Product.objects.filter(pk=line.product_id).update(stock=models.F('stock') + line.quantity)
        self.stock_taken = False

    def _confirm(self, by, note=''):
        self._recompute()
        self._take_stock()
        self.status = self.CONFIRMED
        self.confirmed_at = timezone.now()
        self.save()
        self._log(by, note)

    @transaction.atomic
    def review(self, availability, by=None, note=''):
        """
        La boutique dit ce qu'elle peut fournir : {id de ligne: quantité disponible}.
        Une ligne absente du dictionnaire est entièrement disponible.
        Renvoie le nouveau statut : confirmed (tout est là), partial, ou refused (rien).
        """
        if self.status not in self.SHOP_REVIEW:
            raise OrderError(_('Cette commande ne peut plus être vérifiée.'))
        lines = list(self.lines.all())
        for line in lines:
            wanted = line.ordered_quantity
            try:
                got = int(availability.get(line.pk, wanted))
            except (TypeError, ValueError):
                got = wanted
            line.available = max(0, min(wanted, got))
        self.shop_note = (note or '').strip()[:300]
        if all(l.available == l.ordered_quantity for l in lines):
            for l in lines:
                l.quantity, l.line_total = l.ordered_quantity, l.unit_price * l.ordered_quantity
                l.save(update_fields=['available', 'quantity', 'line_total'])
            self._confirm(by, self.shop_note)
        elif not any(l.available for l in lines):
            for l in lines:
                l.save(update_fields=['available'])
            self.status = self.REFUSED
            self.refusal_reason = self.shop_note[:200] or str(_('Aucun article disponible.'))
            self.closed_at = timezone.now()
            self.save()
            self._log(by, self.refusal_reason)
        else:
            for l in lines:
                l.save(update_fields=['available'])
            self.status = self.PARTIAL
            self.save()
            self._log(by, self.shop_note)
        return self.status

    @transaction.atomic
    def accept_partial(self, by=None):
        """L'acheteur prend ce qui est disponible : la commande est réduite et confirmée."""
        if self.status not in (self.PARTIAL, self.WAITING):
            raise OrderError(_('Cette commande n\'attend plus votre choix.'))
        lines = list(self.lines.all())
        if not any(l.available for l in lines):
            raise OrderError(_('Aucun article n\'est disponible pour le moment.'))
        for l in lines:
            l.quantity = l.available or 0
            l.line_total = l.unit_price * l.quantity
            l.save(update_fields=['quantity', 'line_total'])
        self._confirm(by, str(_('Le client prend les articles disponibles.')))

    @transaction.atomic
    def wait_for_all(self, by=None):
        """L'acheteur préfère attendre que la commande soit complète."""
        if self.status != self.PARTIAL:
            raise OrderError(_('Cette commande n\'attend plus votre choix.'))
        self.status = self.WAITING
        self.save()
        self._log(by, str(_('Le client attend que tout soit disponible.')))

    @transaction.atomic
    def cancel(self, by=None, note='', refused=False):
        """Annulation par l'acheteur, ou refus par la boutique (refused=True)."""
        allowed = (self.SHOP_REVIEW | {self.CONFIRMED, self.READY}) if refused else self.CUSTOMER_CANCEL
        if self.status not in allowed:
            raise OrderError(_('Cette commande ne peut plus être annulée.'))
        self._give_back_stock()
        self.status = self.REFUSED if refused else self.CANCELLED
        self.refusal_reason = (note or '').strip()[:200]
        self.closed_at = timezone.now()
        self.save()
        self._log(by, self.refusal_reason)

    @transaction.atomic
    def advance(self, new_status, by=None):
        """confirmed → ready → (shipping →) delivered."""
        nexts = {
            self.CONFIRMED: [self.READY],
            self.READY:     [self.SHIPPING] if self.is_delivery else [self.DELIVERED],
            self.SHIPPING:  [self.DELIVERED],
        }
        if new_status not in nexts.get(self.status, []):
            raise OrderError(_('Cette étape n\'est pas possible maintenant.'))
        now = timezone.now()
        self.status = new_status
        if new_status == self.READY:
            self.ready_at = now
        elif new_status == self.DELIVERED:
            self.delivered_at = self.closed_at = now
        self.save()
        self._log(by)

    @property
    def next_step(self):
        """(statut, libellé du bouton, icône) de l'étape suivante pour la boutique, ou None."""
        if self.status == self.CONFIRMED:
            return self.READY, _('Commande prête'), 'inventory_2'
        if self.status == self.READY:
            if self.is_delivery:
                return self.SHIPPING, _('Partie en livraison'), 'local_shipping'
            return self.DELIVERED, _('Remise au client'), 'task_alt'
        if self.status == self.SHIPPING:
            return self.DELIVERED, _('Livrée au client'), 'task_alt'
        return None


class OrderLine(models.Model):
    """Une ligne figée : nom et prix au moment de la commande."""
    order   = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='lines')
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name='order_lines')
    name       = models.CharField(max_length=140)
    unit_price = models.DecimalField(max_digits=12, decimal_places=0)
    ordered_quantity = models.PositiveSmallIntegerField(default=1)     # ce que l'acheteur a demandé
    quantity   = models.PositiveSmallIntegerField(default=1)           # ce qui est retenu (peut baisser)
    available  = models.PositiveSmallIntegerField(null=True, blank=True)   # réponse de la boutique ; vide = pas encore vue
    line_total = models.DecimalField(max_digits=12, decimal_places=0)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return f'{self.quantity} × {self.name}'

    @property
    def formatted_unit_price(self):
        return _fmt(self.unit_price, self.order.currency)

    @property
    def formatted_line_total(self):
        return _fmt(self.line_total, self.order.currency)

    @property
    def is_short(self):
        return self.available is not None and self.available < self.ordered_quantity

    @property
    def is_reduced(self):
        return self.quantity < self.ordered_quantity


class OrderEvent(models.Model):
    order  = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='events')
    status = models.CharField(max_length=10, choices=Order.STATUS_CHOICES)
    by     = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='+')
    note   = models.CharField(max_length=300, blank=True, default='')
    at     = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['at', 'id']
        verbose_name = _('Événement de commande')
        verbose_name_plural = _('Événements de commande')


class ProductOption(models.Model):
    """Un élément de la liste au choix d'un article ou d'un service : un jeu, un format, un parfum…
    avec son image, montré en petite carte sous la fiche."""
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='choices')
    name = models.CharField(max_length=80, verbose_name=_('Nom'))
    image = models.ImageField(upload_to='boutique/choix/%Y/%m/', null=True, blank=True, verbose_name=_('Image'))
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['position', 'id']
        verbose_name = _('Élément au choix')
        verbose_name_plural = _('Éléments au choix')

    def __str__(self):
        return self.name


class ProductPhoto(models.Model):
    """Une photo supplémentaire d'un article (la principale reste Product.image)."""
    MAX_PER_PRODUCT = 4

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='photos')
    image = models.ImageField(upload_to='boutique/articles/%Y/%m/', verbose_name=_('Photo'))
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['position', 'id']
        verbose_name = _("Photo d'article")
        verbose_name_plural = _("Photos d'article")

    def __str__(self):
        return f'{self.product} #{self.position}'


# ═══════════════════════════════════════════════════════════════════════════════
# Avis : un par membre et par boutique, modifiable ; la boutique peut répondre
# ═══════════════════════════════════════════════════════════════════════════════

class ShopReview(models.Model):
    RATINGS = (1, 2, 3, 4, 5)
    MAX_LENGTH = 1000

    shop = models.ForeignKey(Shop, on_delete=models.CASCADE, related_name='reviews', verbose_name=_('Boutique'))
    # Vide : avis sur la boutique. Rempli : avis sur cet article (il ne compte pas dans la note de la boutique).
    product = models.ForeignKey('Product', on_delete=models.CASCADE, null=True, blank=True,
                                related_name='reviews', verbose_name=_('Article'))
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                               related_name='shop_reviews', verbose_name=_('Auteur'))
    rating = models.PositiveSmallIntegerField(verbose_name=_('Note'))
    comment = models.TextField(blank=True, default='', max_length=MAX_LENGTH, verbose_name=_('Commentaire'))
    reply = models.TextField(blank=True, default='', max_length=MAX_LENGTH, verbose_name=_('Réponse de la boutique'))
    replied_at = models.DateTimeField(null=True, blank=True)
    # Masqué par la modération : il ne s'affiche plus et ne compte plus dans la note
    is_hidden = models.BooleanField(default=False, verbose_name=_('Masqué'))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']
        verbose_name = _('Avis sur une boutique')
        verbose_name_plural = _('Avis sur les boutiques')
        constraints = [
            models.UniqueConstraint(fields=['shop', 'author'], condition=models.Q(product__isnull=True),
                                    name='boutique_one_review_per_member'),
            models.UniqueConstraint(fields=['product', 'author'], condition=models.Q(product__isnull=False),
                                    name='boutique_one_product_review_per_member'),
        ]

    def __str__(self):
        return f'{self.author} → {self.product or self.shop} : {self.rating}/5'
