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


class PageForm(GroupForm):
    """Création / édition d'une page : toujours publique, pas de choix de confidentialité."""

    class Meta(GroupForm.Meta):
        fields = ['name', 'category', 'region', 'description', 'cover', 'comments_open']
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
            'comments_open': _('Autoriser les commentaires sous mes publications'),
        })
        help_texts = {'region': _('Le pays où vous exercez, pour que l’on vous trouve plus facilement.'), 'comments_open': _('Décochez pour publier au calme : les abonnés peuvent toujours réagir, mais plus commenter.')}
