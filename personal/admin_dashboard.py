"""Chiffres du tableau de bord de l'administration (page d'accueil de /admin/).

Les statistiques sont calculées ici, puis gardées cinq minutes en cache : la page
d'accueil de l'administration ne doit jamais ralentir le site. Les compteurs
« À traiter » sont, eux, relus à chaque affichage. `build(days)` renvoie un
dictionnaire prêt à être affiché (tuiles, files d'attente, séries par jour).
"""
from datetime import timedelta

from django.core.cache import cache
from django.db.models import Count
from django.db.models.functions import TruncDate
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

PERIODS = (7, 30, 90)
DEFAULT_PERIOD = 30
CACHE_SECONDS = 300


def _admin_url(name, query=''):
    try:
        return reverse(f'admin:{name}') + query
    except NoReverseMatch:
        return ''


def _daily(queryset, field, start_day, days):
    """Nombre d'objets par jour sur `days` jours à partir de `start_day` (jours vides = 0)."""
    rows = (
        queryset.filter(**{f'{field}__date__gte': start_day})
        .annotate(_d=TruncDate(field))
        .values('_d')
        .annotate(n=Count('pk'))
    )
    by_day = {r['_d']: r['n'] for r in rows}
    return [by_day.get(start_day + timedelta(days=i), 0) for i in range(days)]


def _count_between(queryset, field, start, end):
    return queryset.filter(**{f'{field}__gte': start, f'{field}__lt': end}).count()


def _delta(current, previous):
    """Évolution en % par rapport à la période précédente (None si elle était vide)."""
    if not previous:
        return None
    return round((current - previous) * 100 / previous)


def _active_user_ids(start, end):
    """Membres ayant publié, commenté, réagi, écrit un message ou posté une story."""
    from chat.models import RoomChatMessage
    from post.models import Comment, Post, Reaction
    from stories.models import Story

    ids = set()
    for model, user_field, date_field in (
        (Post, 'author_id', 'created_at'),
        (Comment, 'author_id', 'created_at'),
        (Reaction, 'user_id', 'created_at'),
        (RoomChatMessage, 'user_id', 'timestamp'),
        (Story, 'user_id', 'created_at'),
    ):
        ids.update(
            model.objects.filter(**{f'{date_field}__gte': start, f'{date_field}__lt': end})
            .values_list(user_field, flat=True).distinct()
        )
    ids.discard(None)
    return ids


def _compute(days):
    from account.models import Account
    from bazar.models import Annonce
    from chat.models import RoomChatMessage
    from group.models import Group
    from post.models import Comment, Post, Reaction
    from regions import REGION_LABELS
    from resto.models import Order, Restaurant
    from stories.models import Story
    from tourisme.models import LieuTouristique
    from video.models import LiveRoom

    now = timezone.now()
    today = timezone.localdate()
    start_day = today - timedelta(days=days - 1)
    start = now - timedelta(days=days)
    prev_start = start - timedelta(days=days)

    def flow(queryset, field):
        cur = _count_between(queryset, field, start, now)
        prev = _count_between(queryset, field, prev_start, start)
        return cur, _delta(cur, prev)

    members_total = Account.objects.count()
    new_members, new_members_delta = flow(Account.objects, 'date_joined')
    posts, posts_delta = flow(Post.objects, 'created_at')
    comments, comments_delta = flow(Comment.objects, 'created_at')
    reactions, _unused = flow(Reaction.objects, 'created_at')
    messages, messages_delta = flow(RoomChatMessage.objects, 'timestamp')
    active = len(_active_user_ids(start, now))
    active_prev = len(_active_user_ids(prev_start, start))
    orders, orders_delta = flow(Order.objects, 'created_at')
    annonces, annonces_delta = flow(Annonce.objects, 'created_at')

    from personal.models import DailyCounter
    prev_day = start_day - timedelta(days=days)
    share_views = DailyCounter.total(DailyCounter.SHARE_VIEW, start_day, today)
    share_views_prev = DailyCounter.total(DailyCounter.SHARE_VIEW, prev_day, start_day - timedelta(days=1))
    share_signups = DailyCounter.total(DailyCounter.SHARE_SIGNUP, start_day, today)

    tiles = [
        {'label': 'Membres', 'value': members_total,
         'note': f'+{new_members} sur la période' if new_members else 'aucune inscription sur la période',
         'url': _admin_url('account_account_changelist')},
        {'label': 'Nouveaux membres', 'value': new_members, 'delta': new_members_delta,
         'url': _admin_url('account_account_changelist', '?o=-3')},
        {'label': 'Membres actifs', 'value': active, 'delta': _delta(active, active_prev),
         'hint': 'Ont publié, commenté, réagi, écrit un message ou posté une story.'},
        {'label': 'Publications', 'value': posts, 'delta': posts_delta,
         'url': _admin_url('post_post_changelist')},
        {'label': 'Commentaires', 'value': comments, 'delta': comments_delta,
         'note': f'{reactions} réaction{"s" if reactions != 1 else ""}',
         'url': _admin_url('post_comment_changelist')},
        {'label': 'Messages privés', 'value': messages, 'delta': messages_delta,
         'hint': 'Nombre de messages envoyés ; leur contenu n’est pas compté ni lu.'},
        {'label': 'Commandes Resto', 'value': orders, 'delta': orders_delta,
         'url': _admin_url('resto_order_changelist')},
        {'label': 'Annonces Bazar', 'value': annonces, 'delta': annonces_delta,
         'url': _admin_url('bazar_annonce_changelist')},
        {'label': 'Visites par lien partagé', 'value': share_views, 'delta': _delta(share_views, share_views_prev),
         'hint': 'Visiteurs non connectés ayant ouvert l’aperçu d’une publication partagée '
                 '(Facebook, WhatsApp…). Compté depuis le 21 décembre 2026 ; les robots sont exclus.'},
        {'label': 'Inscriptions après un partage', 'value': share_signups,
         'note': 'visiteurs arrivés par un lien partagé puis inscrits',
         'hint': 'Inscriptions faites dans la même visite qu’un aperçu de publication partagée.'},
    ]

    day_labels = [(start_day + timedelta(days=i)).isoformat() for i in range(days)]
    charts = [
        {'id': 'members', 'title': 'Nouveaux membres', 'unit': 'inscription',
         'values': _daily(Account.objects, 'date_joined', start_day, days)},
        {'id': 'posts', 'title': 'Publications', 'unit': 'publication',
         'values': _daily(Post.objects, 'created_at', start_day, days)},
        {'id': 'comments', 'title': 'Commentaires', 'unit': 'commentaire',
         'values': _daily(Comment.objects, 'created_at', start_day, days)},
        {'id': 'messages', 'title': 'Messages privés', 'unit': 'message',
         'values': _daily(RoomChatMessage.objects, 'timestamp', start_day, days)},
    ]
    for chart in charts:
        chart['total'] = sum(chart['values'])

    by_region = list(
        Account.objects.exclude(region='').values('region')
        .annotate(n=Count('pk')).order_by('-n')[:8]
    )
    regions = [{'label': str(REGION_LABELS.get(r['region'], r['region'])), 'value': r['n']} for r in by_region]
    no_region = Account.objects.filter(region='').count()

    contents = [
        {'label': 'Publications', 'value': Post.objects.count()},
        {'label': 'Commentaires', 'value': Comment.objects.count()},
        {'label': 'Annonces Bazar actives', 'value': Annonce.objects.filter(status='active').count()},
        {'label': 'Stories en ligne', 'value': Story.objects.filter(expires_at__gt=now).count()},
        {'label': 'Groupes', 'value': Group.objects.count()},
        {'label': 'Restaurants approuvés', 'value': Restaurant.objects.filter(is_approved=True).count()},
        {'label': 'Lieux touristiques', 'value': LieuTouristique.objects.filter(is_approved=True).count()},
        {'label': 'Lives', 'value': LiveRoom.objects.count()},
    ]

    latest_members = [
        {'name': a.username, 'date': a.date_joined.isoformat(),
         'url': _admin_url('account_account_changelist') + f'{a.pk}/change/'}
        for a in Account.objects.order_by('-date_joined')[:6]
    ]

    return {
        'days': days,
        'generated_at': now.isoformat(),
        'tiles': tiles,
        'day_labels': day_labels,
        'charts': charts,
        'regions': regions,
        'no_region': no_region,
        'contents': contents,
        'latest_members': latest_members,
    }


def _queue():
    """Ce qui attend une décision. Jamais mis en cache : dès qu'un signalement est
    traité ou supprimé, le compteur doit le montrer au chargement suivant."""
    from bazar.models import SellerVerification
    from post.models import Report
    from resto.models import Courier, Restaurant
    from tourisme.models import GuideTouristique, LieuTouristique
    from sante.models import Practitioner
    from boutique.models import Shop

    queue = [
        {'label': 'Signalements à traiter', 'icon': 'flag', 'urgent': True,
         'count': Report.objects.filter(status='pending').count(),
         'url': _admin_url('post_report_changelist', '?status__exact=pending')},
        {'label': 'Vendeurs à vérifier', 'icon': 'storefront',
         'count': SellerVerification.objects.filter(status='pending').count(),
         'url': _admin_url('bazar_sellerverification_changelist', '?status__exact=pending')},
        {'label': 'Boutiques à valider', 'icon': 'store',
         'count': Shop.objects.filter(is_approved=False, is_active=True).count(),
         'url': _admin_url('boutique_shop_changelist', '?is_approved__exact=0')},
        {'label': 'Restaurants à approuver', 'icon': 'restaurant',
         'count': Restaurant.objects.filter(is_approved=False).count(),
         'url': _admin_url('resto_restaurant_changelist', '?is_approved__exact=0')},
        {'label': 'Livreurs à approuver', 'icon': 'two_wheeler',
         'count': Courier.objects.filter(is_approved=False).count(),
         'url': _admin_url('resto_courier_changelist', '?is_approved__exact=0')},
        {'label': 'Lieux à approuver', 'icon': 'place',
         'count': LieuTouristique.objects.filter(is_approved=False).count(),
         'url': _admin_url('tourisme_lieutouristique_changelist', '?is_approved__exact=0')},
        {'label': 'Guides à vérifier', 'icon': 'hiking',
         'count': GuideTouristique.objects.filter(is_verified=False).count(),
         'url': _admin_url('tourisme_guidetouristique_changelist', '?is_verified__exact=0')},
        {'label': 'Professionnels de santé à vérifier', 'icon': 'medical_services',
         'count': Practitioner.objects.filter(is_verified=False).count(),
         'url': _admin_url('sante_practitioner_changelist', '?is_verified__exact=0')},
    ]
    return queue


def build(days=DEFAULT_PERIOD, refresh=False):
    if days not in PERIODS:
        days = DEFAULT_PERIOD
    key = f'vz-admin-dashboard:{days}'
    data = None if refresh else cache.get(key)
    if data is None:
        data = _compute(days)
        cache.set(key, data, CACHE_SECONDS)
    queue = _queue()
    return {**data, 'queue': queue, 'queue_total': sum(q['count'] for q in queue)}
