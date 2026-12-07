from django import forms
from django.utils.translation import gettext_lazy as _

from .models import Group
from regions import apply_region_choices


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

    def clean_name(self):
        name = self.cleaned_data['name'].strip()
        if len(name) < 3:
            raise forms.ValidationError(_("Le nom doit contenir au moins 3 caractères."))
        return name
