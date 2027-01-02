from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from bazar.uploads import clean_image
from regions import apply_region_choices

import re

from .models import DAYS, Order, Product, Section, Shop

_TIME = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')

_IMG = {'accept': 'image/jpeg,image/png,image/webp,image/heic,image/heif,.heic,.heif', 'class': 'bq-file'}


class _ImagesMixin:
    """Contrôle le contenu des photos envoyées (pas seulement leur nom) et convertit le HEIC."""
    image_fields = ()

    def _clean_images(self):
        for name in self.image_fields:
            upload = self.files.get(name)
            if upload:
                try:
                    self.cleaned_data[name] = clean_image(upload)
                except ValidationError as e:
                    self.add_error(name, e.messages[0])


class ShopForm(_ImagesMixin, forms.ModelForm):
    image_fields = ('logo', 'banner')

    class Meta:
        model = Shop
        fields = ['name', 'category', 'description', 'logo', 'banner', 'phone', 'address', 'region',
                  'currency', 'offers_pickup', 'offers_delivery', 'delivery_fee',
                  'delivery_zones', 'delivery_delay', 'min_order']
        widgets = {
            'name':        forms.TextInput(attrs={'placeholder': _('Le nom de votre commerce')}),
            'description': forms.Textarea(attrs={'rows': 3, 'placeholder': _('Ce que vous vendez, ce qui vous distingue')}),
            'logo':        forms.FileInput(attrs=_IMG),
            'banner':      forms.FileInput(attrs=_IMG),
            'phone':       forms.TextInput(attrs={'placeholder': _('+… (indicatif du pays)'), 'inputmode': 'tel'}),
            'address':     forms.TextInput(attrs={'placeholder': _('Ville, quartier, rue, repère')}),
            'delivery_fee':   forms.NumberInput(attrs={'min': 0, 'inputmode': 'numeric'}),
            'min_order':      forms.NumberInput(attrs={'min': 0, 'inputmode': 'numeric'}),
            'delivery_zones': forms.TextInput(attrs={'placeholder': _('Ex : centre-ville et quartiers voisins')}),
            'delivery_delay': forms.TextInput(attrs={'placeholder': _('Ex : le jour même, sous 48 h')}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_region_choices(self)

    # ── Horaires : pour chaque jour, une case « ouvert » et deux heures (champs day_N, open_N, close_N) ──
    def hours_rows(self):
        """Les sept lignes du formulaire, avec ce qui a été saisi ou ce qui est enregistré."""
        saved = (self.instance.hours or {}) if self.instance and self.instance.pk else {}
        rows = []
        for i, label in enumerate(DAYS):
            if self.is_bound:
                on = bool(self.data.get(f'day_{i}'))
                start, end = self.data.get(f'open_{i}', ''), self.data.get(f'close_{i}', '')
            else:
                slot = saved.get(str(i))
                on = bool(slot)
                start, end = slot if slot else ('', '')
            rows.append({'i': i, 'label': label, 'on': on, 'open': start or '08:00', 'close': end or '18:00'})
        return rows

    def _clean_hours(self):
        hours = {}
        for i, label in enumerate(DAYS):
            if not self.data.get(f'day_{i}'):
                continue
            start, end = self.data.get(f'open_{i}', '').strip()[:5], self.data.get(f'close_{i}', '').strip()[:5]
            if not _TIME.match(start) or not _TIME.match(end):
                self.hours_error = _('%(day)s : indiquez l\'heure d\'ouverture et l\'heure de fermeture.') % {'day': label}
                raise ValidationError(self.hours_error)
            if start == end:
                self.hours_error = _('%(day)s : l\'heure de fermeture doit être différente de l\'heure d\'ouverture.') % {'day': label}
                raise ValidationError(self.hours_error)
            hours[str(i)] = [start, end]
        return hours

    def clean(self):
        data = super().clean()
        self._clean_images()
        self.hours_error = ''
        self.cleaned_hours = self._clean_hours()
        # Le repère sur la carte arrive par deux champs cachés : les deux, ou rien.
        from ZOOT.geo import parse_point
        self.map_point = parse_point(self.data)
        if not data.get('offers_delivery') and not data.get('offers_pickup'):
            self.add_error('offers_pickup', _('Choisissez au moins la livraison ou le retrait en boutique.'))
        for name in ('delivery_fee', 'min_order'):
            if data.get(name) is not None and data[name] < 0:
                self.add_error(name, _('Le montant ne peut pas être négatif.'))
        return data

    def save(self, commit=True):
        shop = super().save(commit=False)
        if self.cleaned_hours:          # des horaires choisis remplacent l'ancien texte libre
            shop.hours = self.cleaned_hours
            shop.opening_hours = ''
        elif shop.hours:                # tous les jours décochés
            shop.hours = {}
        shop.latitude, shop.longitude = self.map_point
        if commit:
            shop.save()
        return shop


class ProductForm(_ImagesMixin, forms.ModelForm):
    image_fields = ('image',)

    class Meta:
        model = Product
        fields = ['kind', 'name', 'section', 'price', 'price_unit', 'stock', 'options_title',
                  'description', 'image', 'is_available']
        widgets = {
            'kind':        forms.RadioSelect(),
            'price_unit':  forms.TextInput(attrs={'placeholder': _('Ex : 15 min, l’heure, la page')}),
            'options_title': forms.TextInput(attrs={'placeholder': _('Ex : Jeux disponibles')}),
            'name':        forms.TextInput(attrs={'placeholder': _('Ex : Riz parfumé 5 kg')}),
            'price':       forms.NumberInput(attrs={'min': 0, 'inputmode': 'numeric'}),
            'stock':       forms.NumberInput(attrs={'min': 0, 'inputmode': 'numeric', 'placeholder': _('Non suivi')}),
            'description': forms.Textarea(attrs={'rows': 3}),
            'image':       forms.FileInput(attrs=_IMG),
        }

    def __init__(self, *args, shop=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['section'].queryset = Section.objects.filter(shop=shop)
        self.fields['section'].empty_label = _('Sans rayon')
        self.fields['kind'].required = False      # absent = article à vendre

    def clean_kind(self):
        return self.cleaned_data.get('kind') or Product.ARTICLE

    def clean_price(self):
        price = self.cleaned_data['price']
        if price is None or price < 0:
            raise ValidationError(_('Indiquez un prix.'))
        return price

    def clean(self):
        data = super().clean()
        self._clean_images()
        if self.files.get('image') and 'image' not in self.errors:
            # Une photo de téléphone pèse plusieurs Mo : on la sert en WebP, 1 600 px au plus
            from post.media_utils import compress_image
            data['image'] = self.cleaned_data['image'] = compress_image(self.cleaned_data['image'], max_dim=1600)
        if data.get('kind') == Product.SERVICE:
            data['stock'] = None          # un service n'a pas de stock
        return data


class CheckoutForm(forms.ModelForm):
    class Meta:
        model = Order
        fields = ['mode', 'customer_name', 'customer_phone', 'delivery_address', 'payment_method', 'note']
        widgets = {
            'mode':             forms.RadioSelect(),
            'payment_method':   forms.RadioSelect(),
            'customer_name':    forms.TextInput(attrs={'placeholder': _('Votre nom'), 'autocomplete': 'name'}),
            'customer_phone':   forms.TextInput(attrs={'placeholder': _('+… (indicatif du pays)'), 'inputmode': 'tel', 'autocomplete': 'tel'}),
            'delivery_address': forms.TextInput(attrs={'placeholder': _('Ville, quartier, rue, porte, repère')}),
            'note':             forms.Textarea(attrs={'rows': 2, 'placeholder': _('Une précision pour la boutique (facultatif)')}),
        }

    def __init__(self, *args, shop=None, **kwargs):
        super().__init__(*args, **kwargs)
        modes = []
        if shop is None or shop.offers_delivery:
            modes.append((Order.MODE_DELIVERY, _('Livraison')))
        if shop is None or shop.offers_pickup:
            modes.append((Order.MODE_PICKUP, _('Retrait en boutique')))
        self.fields['mode'].choices = modes
        self.fields['mode'].label = _('Comment recevoir votre commande ?')
        self.fields['payment_method'].label = _('Comment réglerez-vous ?')
        self.fields['customer_name'].label = _('Votre nom')
        self.fields['customer_phone'].label = _('Votre téléphone')
        self.fields['payment_method'].choices = Order.PAYMENT_CHOICES
        if modes and not self.initial.get('mode'):
            self.initial['mode'] = modes[0][0]
        self.initial.setdefault('payment_method', 'cash')

    def clean(self):
        data = super().clean()
        if data.get('mode') == Order.MODE_DELIVERY and not (data.get('delivery_address') or '').strip():
            self.add_error('delivery_address', _('Indiquez où livrer.'))
        return data
