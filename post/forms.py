from django import forms
from django.utils.translation import gettext_lazy as _
from .models import Post, Comment
from .moderation import find_blocked

BLOCKED_MESSAGE = _(
    'Ce texte contient des termes interdits par les règles de Vazimba '
    '(injure, haine ou contenu sexuel). Modifiez-le pour continuer.'
)


class ModeratedTextMixin:
    """Refuse à l'écriture les termes interdits (voir post/moderation.py)."""
    moderated_fields = ('body',)

    def clean(self):
        cleaned = super().clean()
        if find_blocked(*(cleaned.get(f) for f in self.moderated_fields)):
            raise forms.ValidationError(BLOCKED_MESSAGE, code='blocked')
        return cleaned

ACCEPTED_IMAGES = (
    'image/jpeg,image/jpg,image/png,image/gif,image/webp,'
    'image/bmp,image/tiff,image/heic,image/heif,'
    '.jpg,.jpeg,.png,.gif,.webp,.bmp,.tiff,.tif,.heic,.heif'
)

ACCEPTED_VIDEOS = (
    'video/mp4,video/webm,video/ogg,video/quicktime,'
    'video/x-msvideo,video/x-matroska,'
    '.mp4,.webm,.ogg,.mov,.mkv,.avi,.m4v,.3gp'
)


class PostForm(ModeratedTextMixin, forms.ModelForm):
    moderated_fields = ('title', 'body')
    class Meta:
        model = Post
        fields = ('title', 'body', 'header_image', 'video', 'file', 'audience')
        widgets = {
            'title':        forms.TextInput(attrs={'class': 'form-control', 'placeholder': _('Titre (facultatif)')}),
            'body':         forms.Textarea(attrs={'class': 'form-control'}),
            'header_image': forms.FileInput(attrs={'class': 'form-control', 'accept': ACCEPTED_IMAGES}),
            'video':        forms.FileInput(attrs={'class': 'form-control', 'accept': ACCEPTED_VIDEOS}),
            'file':         forms.FileInput(attrs={'class': 'form-control'}),
            'audience':     forms.Select(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Champ absent de l'envoi (ancienne application, boîte rapide) : réglage inchangé.
        self.fields['audience'].required = False
        # Publication de groupe ou de page : ce sont les règles du groupe qui s'appliquent.
        if self.instance.pk and self.instance.group_id:
            del self.fields['audience']

    def clean_audience(self):
        return self.cleaned_data.get('audience') or self.instance.audience or Post.AUDIENCE_PUBLIC


class CommentForm(ModeratedTextMixin, forms.ModelForm):
    class Meta:
        model = Comment
        fields = ('body',)
        widgets = {
            'body': forms.Textarea(attrs={
                'class':       'form-control',
                'placeholder': _('Écrire un commentaire…'),
                'rows':        2,
                'maxlength':   1000,
            }),
        }


class EditForm(ModeratedTextMixin, forms.ModelForm):
    moderated_fields = ('title', 'body')
    class Meta:
        model = Post
        fields = ('title', 'body', 'header_image', 'video', 'file', 'audience')
        widgets = {
            'title':        forms.TextInput(attrs={'class': 'form-control', 'placeholder': _('Titre (facultatif)')}),
            'body':         forms.Textarea(attrs={'class': 'form-control'}),
            'header_image': forms.FileInput(attrs={'class': 'form-control', 'accept': ACCEPTED_IMAGES}),
            'video':        forms.FileInput(attrs={'class': 'form-control', 'accept': ACCEPTED_VIDEOS}),
            'file':         forms.FileInput(attrs={'class': 'form-control'}),
            'audience':     forms.Select(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Champ absent de l'envoi (ancienne application, boîte rapide) : réglage inchangé.
        self.fields['audience'].required = False
        # Publication de groupe ou de page : ce sont les règles du groupe qui s'appliquent.
        if self.instance.pk and self.instance.group_id:
            del self.fields['audience']

    def clean_audience(self):
        return self.cleaned_data.get('audience') or self.instance.audience or Post.AUDIENCE_PUBLIC
