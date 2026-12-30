"""Partager dans son fil une fiche du site (boutique, rayon, article, restaurant, plat,
professionnel de santé) : une publication au nom du membre, avec un lien vers la fiche."""
import logging
import os

from django.core.files.base import ContentFile
from django.utils import timezone
from django.utils.html import escape
from django.utils.translation import gettext as _

logger = logging.getLogger(__name__)


def share_in_feed(user, url, text, image=None, **links):
    """Crée la publication. `links` : shop_product=…, menu_item=… ou annonce=… pour que la
    publication porte la carte de l'article. Rend (post, None) ou (None, message d'erreur).
    Une même fiche ne se partage qu'une fois par jour et par membre."""
    from .models import Post, PostMedia
    marker = 'href="%s"' % escape(url)
    if Post.objects.filter(author=user, post_date=timezone.localdate(), body__contains=marker).exists():
        return None, _('Vous l’avez déjà partagé aujourd’hui.')
    body = '%s\n<a %s>%s</a>' % (escape(text), marker, escape(_('Voir sur Vazimba')))
    post = Post.objects.create(title='', body=body, author=user, **links)
    if image:
        # Copie : supprimer la publication ou la fiche ne casse pas l'autre
        try:
            with image.open('rb') as fh:
                data = fh.read()
            media = PostMedia(post=post, media_type='image', order=0)
            media.file.save('partage-%d%s' % (post.pk, os.path.splitext(image.name)[1] or '.jpg'),
                            ContentFile(data), save=True)
        except Exception:
            logger.exception('partage : photo non copiée')
    return post, None


def share_response(post, error):
    from django.http import JsonResponse
    if error:
        return JsonResponse({'ok': False, 'error': error}, status=400)
    return JsonResponse({'ok': True, 'url': post.get_absolute_url(), 'message': _('Partagé dans votre fil.')})
