"""
Filtres partagés par tout le site (chargés comme « builtins », pas de {% load %}).

`vz_since` : date relative compacte, comme sur les réseaux modernes
    à l'instant · 5 min · 3 h · 2 j · 8 nov. · 8 nov. 2025
Rend un <time datetime="ISO" title="date complète"> que vz-core.js rafraîchit
toutes les minutes (data-vz-since) sans recharger la page.

`vz_ariary` : prix en Ariary avec séparateur de milliers (12 500 Ar).
"""
from datetime import date, datetime, time as dtime

from django import template
from django.utils import timezone, formats
from django.utils.html import format_html
from django.utils.translation import gettext as _

register = template.Library()


def _to_datetime(value):
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime.combine(value, dtime.min)
    else:
        return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_default_timezone())
    return dt


def relative_label(value, now=None):
    """Libellé court et traduit ; chaîne vide si la valeur n'est pas une date."""
    dt = _to_datetime(value)
    if dt is None:
        return ''
    now = now or timezone.now()
    seconds = int((now - dt).total_seconds())
    if seconds < 45:
        return _("à l'instant")
    minutes = seconds // 60
    if minutes < 60:
        return _('%(n)d min') % {'n': max(minutes, 1)}
    hours = minutes // 60
    if hours < 24:
        return _('%(n)d h') % {'n': hours}
    days = hours // 24
    if days < 7:
        return _('%(n)d j') % {'n': days}
    local = timezone.localtime(dt)
    if local.year == timezone.localtime(now).year:
        return formats.date_format(local, 'j b')
    return formats.date_format(local, 'j b Y')


@register.filter(name='vz_since')
def vz_since(value):
    """<time> relatif, rafraîchi côté client. Usage : {{ post.created_at|vz_since }}."""
    dt = _to_datetime(value)
    if dt is None:
        return ''
    local = timezone.localtime(dt)
    return format_html(
        '<time class="vz-time" datetime="{}" data-vz-since title="{}">{}</time>',
        local.isoformat(timespec='seconds'),
        formats.date_format(local, 'DATETIME_FORMAT'),
        relative_label(dt),
    )


@register.filter(name='vz_since_text')
def vz_since_text(value):
    """Variante texte brut (attributs, JSON)."""
    return relative_label(value)


@register.filter(name='vz_ariary')
def vz_ariary(value):
    """12500 → « 12 500 Ar » (espace insécable fine comme séparateur)."""
    try:
        amount = int(round(float(value)))
    except (TypeError, ValueError):
        return ''
    return f"{amount:,}".replace(',', ' ') + ' Ar'


@register.filter(name='vz_money')
def vz_money(value, currency=''):
    """{{ prix|vz_money:objet.currency }} → « 12 500 FCFA ». Sans devise : la devise historique (Ar)."""
    from regions import format_money, DEFAULT_CURRENCY
    return format_money(value, currency or DEFAULT_CURRENCY)


@register.filter(name='vz_notif_verb')
def vz_notif_verb(value):
    """Libellé de notification dans la langue active (voir notification/verbs.py)."""
    from notification.verbs import localize_verb
    return localize_verb(value)


@register.filter(name='vz_group_icon')
def vz_group_icon(category):
    """Nom de Material Icon d'une catégorie de groupe (remplace l'emoji du libellé)."""
    from group.models import Group
    return Group.CATEGORY_ICONS.get(category, 'forum')



@register.inclusion_tag('snippets/og_meta.html', takes_context=True)
def vz_og(context, title, description='', image=None, kind='website'):
    """Balises d'aperçu (Open Graph / X) d'une page partageable : ce que montrent
    Facebook, WhatsApp, Messenger… quand on y colle le lien.

    `image` : un champ image, une URL, ou rien (le logo sert alors d'image).
    """
    from django.templatetags.static import static
    from django.utils.html import strip_tags

    request = context.get('request')

    def absolute(url):
        if not url:
            return ''
        if url.startswith(('http://', 'https://')) or request is None:
            return url
        return request.build_absolute_uri(url)

    image_url = ''
    if image:
        try:
            image_url = image if isinstance(image, str) else (image.url if getattr(image, 'name', '') else '')
        except Exception:
            image_url = ''
    return {
        'og_title': ' '.join(strip_tags(str(title or 'Vazimba')).split()),
        'og_description': ' '.join(strip_tags(str(description or '')).split()),
        'og_image': absolute(image_url),
        'og_fallback_image': absolute(static('logo/pwa-512.png')),
        'og_url': request.build_absolute_uri(request.path) if request is not None else '',
        'og_kind': kind,
    }


@register.simple_tag(takes_context=True)
def vz_poll(context, post):
    """Le sondage d'une publication, prêt à afficher (voir post.models.poll_state)."""
    from post.models import poll_state
    request = context.get('request')
    return poll_state(post, getattr(request, 'user', None))


@register.simple_tag(takes_context=True)
def vz_muted_threads(context):
    """Les conversations en sourdine du membre, en JSON (['room:3', 'group:8'])."""
    import json
    from django.utils.safestring import mark_safe
    request = context.get('request')
    user = getattr(request, 'user', None)
    if not getattr(user, 'is_authenticated', False):
        return '[]'
    from notification.models import MutedThread
    keys = [k for k in MutedThread.objects.filter(user=user).values_list('key', flat=True)
            if k.replace(':', '').isalnum()]
    return mark_safe(json.dumps(keys))


@register.filter(name='vz_compact')
def vz_compact(value):
    """1234 → « 1,2 k », 2500000 → « 2,5 M » : compteurs courts sur les cartes."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return ''
    for limit, suffix in ((1_000_000, 'M'), (1_000, 'k')):
        if n >= limit:
            txt = ('%.1f' % (n / limit)).rstrip('0').rstrip('.').replace('.', ',')
            return f'{txt}\u00a0{suffix}'
    return str(n)


@register.inclusion_tag('post/_page_signature.html', takes_context=True)
def vz_page_signature(context, post):
    """Signature de la page sous ses publications ; badges des applications pour la page officielle."""
    group = getattr(post, 'group', None)
    signature = group.signature_for(post.body) if group is not None else ''
    return {
        'signature': signature,
        'group': group,
        'badges': bool(signature) and group.is_official and not context.get('vz_native'),
    }
