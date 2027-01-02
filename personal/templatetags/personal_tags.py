import re

from django import template
from django.db.models import Q
from django.utils import timezone
from django.utils.html import escape
from django.utils.safestring import mark_safe
from personal.models import Announcement

register = template.Library()


# Un mot encadré d'astérisques dans le titre du Hero : *tout le monde*
_ACCENT = re.compile(r'\*([^*]+)\*')


@register.filter(name='hero_accent')
def hero_accent(value):
    """Met en valeur les portions encadrées d'astérisques du titre du Hero.

    Le titre reste modifiable depuis l'admin, tout en gardant l'accent
    typographique de la maquette : `ouvert à *tout le monde*.` rend « tout le monde »
    dans le serif italique de la charte.

    Le texte est échappé AVANT toute insertion de balise : la valeur vient de
    l'admin, elle ne doit jamais pouvoir injecter du HTML.
    """
    if not value:
        return ''

    texte = escape(str(value))

    def remplacer(m):
        return (
            '<span style="font-family:\'Instrument Serif\',Georgia,serif;'
            'font-weight:400;font-style:italic;letter-spacing:-1.5px;'
            'color:var(--lp-accent);">' + m.group(1) + '</span>'
        )

    # Les sauts de ligne saisis dans l'admin restent des sauts de ligne.
    return mark_safe(_ACCENT.sub(remplacer, texte).replace('\n', '<br>'))


@register.simple_tag
def get_active_announcements(count=5):
    """Retourne les annonces actives et dans leur période de diffusion."""
    now = timezone.now()
    return (
        Announcement.objects
        .filter(is_active=True, start_date__lte=now)
        .filter(Q(end_date__isnull=True) | Q(end_date__gte=now))
        .order_by('-start_date')[:count]
    )


@register.simple_tag(takes_context=True)
def vz_admin_dashboard(context):
    """Chiffres du tableau de bord de l'administration (voir personal/admin_dashboard.py).

    Renvoie None en cas d'erreur : la page d'accueil de l'administration doit
    rester utilisable même si un calcul échoue.
    """
    import logging
    from personal import admin_dashboard

    request = context.get('request')
    days, refresh = admin_dashboard.DEFAULT_PERIOD, False
    if request is not None:
        try:
            days = int(request.GET.get('jours', days))
        except (TypeError, ValueError):
            pass
        refresh = request.GET.get('actualiser') == '1'
    try:
        return admin_dashboard.build(days, refresh=refresh)
    except Exception:
        logging.getLogger(__name__).exception('Tableau de bord admin : calcul impossible')
        return None


# Menu de l'administration : ordre des rubriques (les plus utilisées d'abord) et leur icône.
_ADMIN_NAV = (
    ('account', 'people'), ('post', 'article'), ('stories', 'auto_stories'), ('video', 'videocam'),
    ('group', 'groups'), ('friend', 'handshake'), ('chat', 'forum'), ('public_chat', 'campaign'),
    ('notification', 'notifications'), ('bazar', 'storefront'), ('resto', 'restaurant'),
    ('tourisme', 'travel_explore'), ('personal', 'home'), ('e2ee', 'lock'),
    ('auth', 'admin_panel_settings'), ('sites', 'language'),
)


@register.simple_tag(takes_context=True)
def vz_admin_nav(context):
    """Rubriques du menu latéral de l'administration : triées, avec icône, et
    la rubrique de la page en cours marquée (elle s'affiche dépliée)."""
    request = context.get('request')
    path = request.path if request is not None else ''
    order = {label: i for i, (label, _icon) in enumerate(_ADMIN_NAV)}
    icons = dict(_ADMIN_NAV)
    nav = []
    for app in context.get('available_apps') or []:
        models = []
        for m in app.get('models', []):
            url = m.get('admin_url')
            if not url:
                continue
            models.append({
                'name': str(m['name'])[:1].upper() + str(m['name'])[1:],
                'url': url,
                'current': path.startswith(url),
            })
        if not models:
            continue
        label = app.get('app_label', '')
        nav.append({
            'label': label,
            'name': str(app.get('name', label)),
            'icon': icons.get(label, 'folder'),
            'models': models,
            'current': any(m['current'] for m in models) or path == app.get('app_url'),
            '_rank': order.get(label, len(order)),
        })
    # Les pages partagent la table des groupes, mais on les cherche sous « Pages » :
    # elles ont leur propre rubrique, juste après « Groupes ».
    for app in list(nav):
        if app['label'] != 'group':
            continue
        pages = [m for m in app['models'] if '/group/page/' in m['url']]
        if pages:
            app['models'] = [m for m in app['models'] if m not in pages]
            app['current'] = any(m['current'] for m in app['models'])
            nav.append({'label': 'pages', 'name': 'Pages', 'icon': 'menu_book', 'models': pages,
                        'current': any(m['current'] for m in pages), '_rank': app['_rank'] + 0.5})
    nav.sort(key=lambda a: (a['_rank'], a['name'].lower()))
    return nav
