from django import forms
from django.utils.translation import gettext_lazy as _

from .models import Group
from regions import apply_region_choices


def _light_image(upload, max_dim):
    """Contrôle une image envoyée (même règle que les photos du Bazar) puis la réduit et la
    passe en WebP : une photo de téléphone de plusieurs Mo n'a pas à être servie telle quelle."""
    from bazar.uploads import clean_image
    from post.media_utils import compress_image
    try:
        checked = clean_image(upload)
    except Exception as exc:
        raise forms.ValidationError(getattr(exc, 'message', None) or str(exc))
    return compress_image(checked, max_dim=max_dim)


class GroupForm(forms.ModelForm):
    """Formulaire de création / édition d'un groupe."""

    class Meta:
        model = Group
        fields = ['name', 'category', 'region', 'description', 'cover', 'privacy']
        widgets = {
            'name': forms.TextInput(attrs={
                'class': 'gp-input',
                'placeholder': _('Nom du groupe'),
                'maxlength': 100,
                'autofocus': True,
            }),
            'description': forms.Textarea(attrs={
                'class': 'gp-input',
                'rows': 4,
                'placeholder': _('Décrivez votre groupe…'),
                'maxlength': 500,
            }),
            'category': forms.Select(attrs={'class': 'gp-input'}),
            'region':   forms.Select(attrs={'class': 'gp-input'}),
            'privacy':  forms.Select(attrs={'class': 'gp-input'}),
        }
        labels = {
            'name':     'Nom',
            'category': _('Catégorie'),
            'region':   _('Pays'),
            'description': _('Description'),
            'cover':    'Image de couverture',
            'privacy':  'Confidentialité',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_region_choices(self)

    def clean_cover(self):
        """Une vraie image, allégée avant d'être rangée (WebP, 1 600 px au plus)."""
        upload = self.cleaned_data.get('cover')
        if upload and hasattr(upload, 'content_type'):       # un nouveau fichier, pas l'image déjà en place
            return _light_image(upload, 1600)
        return upload

    def clean_name(self):
        name = self.cleaned_data['name'].strip()
        if len(name) < 3:
            raise forms.ValidationError(_("Le nom doit contenir au moins 3 caractères."))
        return name


class PageForm(GroupForm):
    """Création / édition d'une page : toujours publique, pas de choix de confidentialité."""

    class Meta(GroupForm.Meta):
        fields = ['name', 'avatar', 'category', 'region', 'description', 'cover', 'comments_open',
                  'post_signature', 'stream_kind', 'stream_url']
        widgets = dict(GroupForm.Meta.widgets, **{
            'name': forms.TextInput(attrs={
                'class': 'gp-input', 'maxlength': 100, 'autofocus': True,
                'placeholder': _('Nom de la page (votre nom d’artiste, votre atelier, votre spécialité…)'),
            }),
            'description': forms.Textarea(attrs={
                'class': 'gp-input', 'rows': 4, 'maxlength': 500,
                'placeholder': _('Présentez-vous et ce que vous publiez ici…'),
            }),
        })
        labels = dict(GroupForm.Meta.labels, **{
            'name': _('Nom de la page'),
            'cover': _('Image de couverture'),
            'avatar': _('Photo de profil de la page'),
            'comments_open': _('Autoriser les commentaires sous mes publications'),
            'post_signature': _('Signature de vos publications (facultatif)'),
            'stream_kind': _('Télévision ou radio : type de direct (facultatif)'),
            'stream_url': _('Adresse de votre direct (facultatif)'),
        })
        widgets['stream_kind'] = forms.Select(attrs={'class': 'gp-input'})
        widgets['post_signature'] = forms.Textarea(attrs={'class': 'gp-input', 'rows': 4, 'maxlength': 300})
        widgets['stream_url'] = forms.URLInput(attrs={'class': 'gp-input', 'placeholder': 'https://…', 'maxlength': 300})
        widgets['avatar'] = forms.ClearableFileInput(attrs={'accept': 'image/*'})
        help_texts = {'post_signature': _('Affichée automatiquement sous chacune de vos publications : inutile de la retaper. Laissez vide pour ne rien afficher.'), 'avatar': _('La photo qui représente la page, à la place de votre photo personnelle. Sans photo, c’est la vôtre qui s’affiche.'), 'region': _('Le pays où vous exercez, pour que l’on vous trouve plus facilement.'), 'comments_open': _('Décochez pour publier au calme : les abonnés peuvent toujours réagir, mais plus commenter.'),
                      'stream_url': _('Pour une chaîne de télévision ou une radio (catégorie « Télévision & Radio ») : l’adresse en https de votre diffusion. Radio : le flux audio, écouté dans la page. Télévision : le lien de votre direct.')}

    def clean_stream_url(self):
        url = (self.cleaned_data.get('stream_url') or '').strip()
        if url and not url.lower().startswith('https://'):
            raise forms.ValidationError(_('L’adresse doit commencer par https://'))
        return url

    def clean(self):
        data = super().clean()
        if data.get('stream_url') and not data.get('stream_kind'):
            self.add_error('stream_kind', _('Indiquez s’il s’agit d’une radio ou d’une télévision.'))
        if not data.get('stream_url'):
            data['stream_kind'] = ''
        return data

    def clean_avatar(self):
        """Une vraie image, de taille raisonnable (même contrôle que les photos du Bazar)."""
        upload = self.cleaned_data.get('avatar')
        if upload and hasattr(upload, 'content_type'):       # un nouveau fichier, pas l'image déjà en place
            return _light_image(upload, 512)
        return upload
