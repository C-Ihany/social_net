import logging
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.utils.html import escape
from django.utils.translation import gettext as _
from django.http import HttpResponse, Http404
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.views.generic import DeleteView, UpdateView, CreateView
from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.urls import reverse_lazy, reverse
from django.utils.decorators import method_decorator
from django.template.loader import render_to_string
from channels.layers import get_channel_layer
from asgiref.sync import async_to_sync

_logger = logging.getLogger(__name__)

User = get_user_model()

from account.models import Account
from django.http import JsonResponse
from .forms import PostForm, EditForm, CommentForm
from .templatetags.vz_tags import relative_label
from .models import Post, Repost, Continent, Country, Follow, Comment, Reaction, PostMedia
from friend.models import FriendList
from personal.models import HeroSettings
from .media_utils import store_post_media
from .visibility import get_visible_post_or_404, visible_posts, unsealed, can_manage_post
from .products import attach_products, apply_product_ref, user_products

# Import différé pour éviter les imports circulaires
try:
    from group.models import Group as Group_model
except ImportError:
    Group_model = None


# ──────────────────────────────────────────────────────────────
# Trending hashtags (cached, recalculé toutes les 30 min)
# ──────────────────────────────────────────────────────────────
def get_trending_hashtags(limit=10, days=7, hours=None, with_preview=False):
    """
    Extrait et classe les hashtags les plus utilisés dans les posts récents.
    - hours  : fenêtre en heures (prioritaire sur days si fourni)
    - days   : fenêtre en jours (défaut 7)
    - limit  : nombre de hashtags retournés
    - with_preview : si True, ajoute 'preview' (texte du post le plus récent)
    Résultat mis en cache 15 min (LocMemCache).
    """
    import re
    from datetime import timedelta
    from django.utils import timezone
    from django.core.cache import cache
    import html

    eff_hours = hours if hours is not None else days * 24
    cache_key = f'trending_hashtags_{limit}_{eff_hours}_{"p" if with_preview else "n"}'
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    cutoff = timezone.now() - timedelta(hours=eff_hours)

    # Récupérer les posts récents avec leur id pour les previews
    # Post utilise post_date (DateField), pas created_at
    # Uniquement ce que tout le monde peut voir : ni brouillon, ni post de
    # groupe privé, ni capsule temporelle encore scellée (l'extrait affiché sur
    # la page Tendances en divulguait le contenu).
    from django.contrib.auth.models import AnonymousUser
    posts_qs = unsealed(visible_posts(
        Post.objects.filter(post_date__gte=cutoff.date()), AnonymousUser()
    )).values_list('id', 'body', 'title', 'author__username', 'post_date')

    counts  = {}   # tag → count
    post_by_tag = {}   # tag → (id, preview_text, author, date) du post le plus récent

    pattern = re.compile(r'#([a-zA-ZÀ-ÿ0-9_]{2,30})')
    strip_html = re.compile(r'<[^>]+>')

    for post_id, body, title, author, created_at in posts_qs:
        raw = (body or '') + ' ' + (title or '')
        text = html.unescape(strip_html.sub(' ', raw))
        found = set()
        for tag in pattern.findall(text):
            t = tag.lower()
            counts[t] = counts.get(t, 0) + 1
            if t not in found:
                found.add(t)
                # Garder le post le plus récent pour le preview (post_qs est non-ordonné,
                # on garde celui dont created_at est le plus grand)
                prev = post_by_tag.get(t)
                if prev is None or created_at > prev[3]:
                    # Extraire un extrait de texte propre (max 90 chars)
                    snippet = re.sub(r'\s+', ' ', text).strip()
                    if len(snippet) > 90:
                        snippet = snippet[:87] + '…'
                    post_by_tag[t] = (post_id, snippet, author, created_at)

    top = sorted(counts.items(), key=lambda x: -x[1])[:limit]

    result = []
    for tag, cnt in top:
        item = {'tag': '#' + tag, 'slug': tag, 'count': cnt}
        if with_preview and tag in post_by_tag:
            pid, snippet, author, date = post_by_tag[tag]
            item['preview_text']   = snippet
            item['preview_author'] = author
            item['preview_post_id'] = pid
        result.append(item)

    cache.set(cache_key, result, 900)  # 15 min
    return result


# ──────────────────────────────────────────────
# Tendances — page dédiée
# ──────────────────────────────────────────────
@login_required(login_url='login')
def tendances_view(request):
    """Page /tendances/ — top hashtags sur 24h / 7j / 30j."""
    valid_hours = {24: _('24 h'), 168: _('7 jours'), 720: _('30 jours')}
    try:
        hours = int(request.GET.get('h', 24))
        if hours not in valid_hours:
            hours = 24
    except (TypeError, ValueError):
        hours = 24

    hashtags = get_trending_hashtags(limit=25, hours=hours, with_preview=True)

    return render(request, 'post/tendances.html', {
        'hashtags':    hashtags,
        'hours':       hours,
        'hours_label': valid_hours[hours],
        'valid_hours': valid_hours,
        'trending_hashtags': get_trending_hashtags(limit=10),  # sidebar
    })


# ──────────────────────────────────────────────
# Index — page Explore publique (feed/index/)
# ──────────────────────────────────────────────
def Index(request):
    from django.db.models import Count

    # ── Tri dynamique ─────────────────────────────────────────────────────────
    # ?sort=popular → classés par nombre de likes
    # ?sort=recent  → classés par date (défaut)
    sort = request.GET.get('sort', 'recent')

    # Même règle de visibilité que le fil : publiés, groupes accessibles, comptes non bloqués
    posts_qs = visible_posts(Post.objects.select_related("author"), request.user)
    if sort == 'popular':
        # annotate évite le N+1 de total_likes() en template
        posts_qs = posts_qs.annotate(like_count=Count('likes', distinct=True)).order_by("-like_count", "-id")
    else:
        posts_qs = posts_qs.order_by("-id")

    recent_posts = list(posts_qs[:12])
    _attach_media(recent_posts, [p.id for p in recent_posts])

    # ── Sidebar : continents avec compte de pays en une seule requête ─────────
    # FIX N+1 : on annotate au lieu de c.country_set.count dans le template
    continent = Continent.objects.annotate(country_count=Count('country')).order_by('name')
    countries = Country.objects.select_related('continent').order_by('name')

    # ── Stats globales ────────────────────────────────────────────────────────
    from django.core.cache import cache
    total_post_count = cache.get_or_set('explore:total_posts', Post.objects.count, 600)
    total_user_count = cache.get_or_set('explore:total_users', User.objects.count, 600)

    hero = HeroSettings.get()          # singleton — crée l'instance si absente

    context = {
        "continent":        continent,
        "countries":        countries,
        "recent_posts":     recent_posts,
        "hero":             hero,
        "sort":             sort,
        "total_post_count": total_post_count,
        "total_user_count": total_user_count,
    }
    return render(request, "post/index.html", context)


# ──────────────────────────────────────────────
def _attach_media(posts, post_ids):
    """Attache post.media_list à chaque post (liste de PostMedia)."""
    try:
        media_qs = PostMedia.objects.filter(post_id__in=post_ids).order_by('order')
        media_map = {}
        for m in media_qs:
            media_map.setdefault(m.post_id, []).append(m)
        for post in posts:
            post.media_list = media_map.get(post.id, [])
        _logger.debug("_attach_media: %d PostMedia pour %d posts",
                      sum(len(v) for v in media_map.values()), len(post_ids))
    except Exception as e:
        _logger.exception("_attach_media ERREUR (post_ids=%s): %s", post_ids, e)
        for post in posts:
            post.media_list = []
    # Carte produit (annonce Bazar / plat Resto lié) — achat depuis le post
    try:
        attach_products(posts)
    except Exception as e:
        _logger.exception("attach_products ERREUR: %s", e)
        for post in posts:
            post.product = None




def _attach_reposts(posts, post_ids, user):
    """Attache post.repost_count et post.user_reposted à chaque post."""
    try:
        from django.db.models import Count
        counts_qs = Repost.objects.filter(post_id__in=post_ids).values('post_id').annotate(c=Count('id'))
        count_map = {row['post_id']: row['c'] for row in counts_qs}
        user_reposts = set(
            Repost.objects.filter(post_id__in=post_ids, user=user).values_list('post_id', flat=True)
        ) if user.is_authenticated else set()
        for post in posts:
            post.repost_count   = count_map.get(post.id, 0)
            post.user_reposted  = post.id in user_reposts
    except Exception:
        for post in posts:
            post.repost_count  = 0
            post.user_reposted = False

# ──────────────────────────────────────────────────────────────
# Suggestions de profils (carrousel du fil d'actualité)
# ──────────────────────────────────────────────────────────────
def get_profile_suggestions(user, limit=12):
    """Profils à suggérer dans le fil.

    Priorité aux amis d'amis (triés par nombre d'amis en commun), puis
    complément avec des comptes de la même région, puis les plus récents.
    Exclut soi-même, ses amis et toute demande d'ami déjà en cours.
    """
    from django.db.models import Count, Q
    from friend.models import FriendRequest

    try:
        friend_ids = set(
            FriendList.objects.get(user=user).friends.values_list('id', flat=True)
        )
    except FriendList.DoesNotExist:
        friend_ids = set()

    pending = (
        FriendRequest.objects.filter(is_active=True)
        .filter(Q(sender=user) | Q(receiver=user))
        .values_list('sender_id', 'receiver_id')
    )
    excluded = {user.id} | friend_ids | {uid for pair in pending for uid in pair}

    suggestions = []

    # 1. Amis d'amis, triés par amis en commun
    if friend_ids:
        # `friends` est la relation inverse Account → FriendList : filtrer sur
        # friends__user_id, c'est « figure dans la liste d'amis de X ».
        suggestions = list(
            Account.objects.filter(is_active=True, friends__user_id__in=friend_ids)
            .exclude(id__in=excluded).exclude(pola_mode=Account.POLA_ONLY)
            .annotate(mutuals=Count('friends__user_id', distinct=True))
            .order_by('-mutuals', '-date_joined')[:limit]
        )

    # 2. Complément : même région, puis comptes les plus récents
    if len(suggestions) < limit:
        taken = excluded | {a.id for a in suggestions}
        # Même lieu de vie, ou même pays d'origine
        from django.db.models import Q as _Q
        from regions import OTHER as _OTHER
        region = getattr(user, 'region', '') or ''
        origin = getattr(user, 'origin_country', '') or ''
        near = _Q()
        if region and region != _OTHER[0]:
            near |= _Q(region=region)
        if origin:
            near |= _Q(origin_country=origin) | _Q(region=origin)
        if near:
            fill = (
                Account.objects.filter(is_active=True).filter(near)
                .exclude(id__in=taken).exclude(pola_mode=Account.POLA_ONLY)
                .order_by('-date_joined')[:limit - len(suggestions)]
            )
            for account in fill:
                account.mutuals = 0
                suggestions.append(account)
                taken.add(account.id)

    if len(suggestions) < limit:
        taken = excluded | {a.id for a in suggestions}
        fill = (
            Account.objects.filter(is_active=True)
            .exclude(id__in=taken).exclude(pola_mode=Account.POLA_ONLY)
            .order_by('-date_joined')[:limit - len(suggestions)]
        )
        for account in fill:
            account.mutuals = 0
            suggestions.append(account)

    from regions import REGION_LABELS
    for account in suggestions:
        if not hasattr(account, 'mutuals'):
            account.mutuals = 0
        account.region_label = REGION_LABELS.get(account.region, '') if account.region else ''

    return suggestions


# Feed
# ──────────────────────────────────────────────
def _friends_of(user):
    """Amis de `user` (crée la FriendList si absente)."""
    friend_list, _created = FriendList.objects.get_or_create(user=user)
    return friend_list.friends.all()


def _feed_page(user, tab, page_number, friends):
    """
    Page de posts pour l'onglet demandé :
      - 'feed'   : soi + amis + membres suivis, chronologique
      - 'region' : posts de la région de l'utilisateur
      - 'foryou' : recommandation (post/foryou.py)
    Renvoie (page, tab_normalisé). Toutes les listes passent par visible_posts().
    """
    from .foryou import foryou_page
    # « Près de chez moi » : pays où l'on vit, et pays d'origine s'il diffère
    from regions import nearby_q
    near = nearby_q(user, 'region', 'author')
    if tab == 'region' and near is not None:
        qs = visible_posts(
            Post.objects.filter(near).select_related('author', 'group').order_by('-id'),
            user,
        )
        return Paginator(qs, 5).get_page(page_number), 'region'
    if tab == 'foryou':
        return foryou_page(user, page_number), 'foryou'
    authors = {f.pk for f in friends} | Follow.followed_ids(user) | {user.pk}
    # … et les pages auxquelles on est abonné
    my_pages = list(Group_model.objects.filter(kind='page', memberships__user=user).values_list('id', flat=True)) \
        if Group_model is not None else []
    # … et les articles annoncés par les boutiques que l'on suit
    from boutique.models import ShopFollow
    my_shops = list(ShopFollow.objects.filter(user=user, shop__is_active=True, shop__is_approved=True)
                    .values_list('shop_id', flat=True))
    from django.db.models import Q
    # … et le réseau lui-même : la ou les pages officielles, et ce que le compte
    # administrateur publie en son nom (hors groupe), pour tous les membres.
    official = (Q(group__is_official=True, group__kind='page')
                | Q(author__is_superuser=True, group__isnull=True))
    qs = visible_posts(
        Post.objects.filter(Q(author_id__in=authors) | Q(group_id__in=my_pages)
                            | Q(shop_product__shop_id__in=my_shops) | official)
        .select_related('author', 'group').order_by('-id'),
        user,
    )
    return Paginator(qs, 5).get_page(page_number), 'feed'


def _decorate_feed_posts(posts, user):
    """Commentaires, réactions, favoris et médias de chaque post, en requêtes groupées."""
    from django.db.models import Count
    from .models import PostBookmark
    from .comments_utils import load_comments_grouped
    posts = list(posts)
    post_ids = [p.id for p in posts]

    top_by_post, comment_totals = load_comments_grouped(post_ids, viewer=user)

    reactions_by_post = {}
    for row in (Reaction.objects.filter(post_id__in=post_ids)
                .values('post_id', 'reaction_type').annotate(c=Count('id'))):
        reactions_by_post.setdefault(row['post_id'], {})[row['reaction_type']] = row['c']
    user_reaction_by_post = dict(Reaction.objects.filter(post_id__in=post_ids, user=user)
                                 .values_list('post_id', 'reaction_type'))
    bookmarked_ids = set(PostBookmark.objects.filter(user=user, post_id__in=post_ids)
                         .values_list('post_id', flat=True))

    for post in posts:
        top = top_by_post.get(post.id, [])
        post.page_comments   = top
        post.total_comments  = comment_totals.get(post.id, 0)
        post.reaction_counts = reactions_by_post.get(post.id, {})
        post.user_reaction   = user_reaction_by_post.get(post.id)
        post.total_reactions = sum(post.reaction_counts.values())
        post.is_bookmarked   = post.id in bookmarked_ids
    _attach_media(posts, post_ids)
    _attach_reposts(posts, post_ids, user)
    return posts


@login_required(login_url="login")
def post_feed_view(request):
    """Fil d'actualité : Mon fil (amis), Pour toi (recommandation), Ma région."""
    user = request.user
    friends = _friends_of(user)
    user_region = getattr(user, 'region', '') or ''

    # Onglet par défaut : « Pour toi » tant que l'utilisateur n'a pas d'amis,
    # pour qu'un nouveau compte ne tombe jamais sur un fil vide.
    friends_count = friends.count()
    tab = request.GET.get('tab') or ('foryou' if friends_count == 0 else 'feed')
    posts_of_the_page, tab = _feed_page(user, tab, request.GET.get("page"), friends)
    _decorate_feed_posts(posts_of_the_page, user)

    my_post_count = Post.objects.filter(author=user).count()

    # Groupes de l'utilisateur (raccourci sidebar droite)
    my_groups = []
    if Group_model is not None:
        my_groups = list(
            Group_model.objects.filter(memberships__user=user, kind='group')
            .select_related('creator')
            .distinct()[:6]
        )

    from regions import nearby_q, nearby_label
    from video.models import LiveRoom
    active_lives = LiveRoom.objects.visible_to(user).filter(
        host__in=list(friends) + [user],
        status=LiveRoom.STATUS_ACTIVE,
    ).select_related('host').order_by('-created_at')

    # Annonces Bazar récentes pour le sidebar droit
    from bazar.models import Annonce as BazarAnnonce
    recent_bazar = list(
        BazarAnnonce.objects.filter(status='active')
        .order_by('-bumped_at', '-created_at')
        .prefetch_related('images')[:4]
    )

    context = {
        "friends":            friends,
        "friends_count":      friends_count,
        "posts_of_the_page":  posts_of_the_page,
        "post_form":          PostForm(),
        "my_post_count":      my_post_count,
        "trending_hashtags":  get_trending_hashtags(),
        "my_groups":          my_groups,
        "recent_bazar":       recent_bazar,
        # onglets
        "active_tab":         tab,
        # onglet « près de chez moi » : affiché dès qu'un filtre est possible
        "user_region":        nearby_q(user, 'region', 'author') is not None,
        "user_region_label":  nearby_label(user),
        # lives actifs des amis/soi
        "active_lives":       active_lives,
        # carrousel « Suggestions pour vous »
        "profile_suggestions": get_profile_suggestions(user),
    }
    return render(request, "post/post_view.html", context)


# ──────────────────────────────────────────────
# Feed — Infinite Scroll (AJAX fragment)
# ──────────────────────────────────────────────
@login_required(login_url="login")
def post_feed_more(request):
    """Fragment HTML de la page suivante, pour l'onglet courant (feed / region / foryou)."""
    if request.headers.get('X-Requested-With') != 'XMLHttpRequest':
        return redirect('post:post-view')

    user = request.user
    friends = _friends_of(user)
    posts_page, _tab = _feed_page(user, request.GET.get('tab', 'feed'), request.GET.get("page", 1), friends)
    _decorate_feed_posts(posts_page, user)

    html = render_to_string(
        'post/post_cards_fragment.html',
        {'posts_of_the_page': posts_page, 'request': request},
        request=request,
    )
    return JsonResponse({
        'html':      html,
        'has_next':  posts_page.has_next(),
        'next_page': posts_page.next_page_number() if posts_page.has_next() else None,
    })


# ──────────────────────────────────────────────
# Add Post
# ──────────────────────────────────────────────
@method_decorator(login_required(login_url="login"), name="dispatch")
class AddPostView(LoginRequiredMixin, CreateView):
    # Sans LoginRequiredMixin, un visiteur anonyme accédait au formulaire puis
    # provoquait une 500 à la soumission (author = AnonymousUser).
    login_url = 'login'
    model = Post
    form_class = PostForm
    template_name = "post/add_post.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['my_products'] = user_products(self.request.user)
        ctx['want_video'] = self.request.GET.get('video') == '1'
        return ctx

    def form_valid(self, form):
        form.instance.author = self.request.user
        form.instance.region = getattr(self.request.user, 'region', '') or ''

        # ── Statut : brouillon / programmé / publié ───────────────────────
        action = self.request.POST.get('action', 'publish')
        if action == 'draft':
            form.instance.status = Post.STATUS_DRAFT
        elif action == 'schedule':
            scheduled_str = self.request.POST.get('scheduled_at', '').strip()
            if scheduled_str:
                try:
                    from django.utils.dateparse import parse_datetime
                    from django.utils import timezone as _tz
                    dt = parse_datetime(scheduled_str)
                    if dt:
                        if _tz.is_naive(dt):
                            dt = _tz.make_aware(dt)
                        form.instance.status       = Post.STATUS_SCHEDULED
                        form.instance.scheduled_at = dt
                    else:
                        form.instance.status = Post.STATUS_DRAFT
                except Exception:
                    form.instance.status = Post.STATUS_DRAFT
            else:
                form.instance.status = Post.STATUS_DRAFT
        else:
            form.instance.status = Post.STATUS_PUBLISHED

        # Sauvegarder le post (sans passer par super().form_valid pour éviter
        # les problèmes de redirect via reverse_lazy)
        self.object = form.save()
        post = self.object

        # ── Lier un lieu touristique ──────────────────────────────────────
        lieu_id = self.request.POST.get('lieu_id', '').strip()
        if lieu_id:
            try:
                from tourisme.models import LieuTouristique
                post.lieu = LieuTouristique.objects.get(id=int(lieu_id), is_approved=True)
                post.save(update_fields=['lieu'])
            except Exception:
                pass

        # ── Lier un produit (annonce Bazar / plat Resto de l'auteur) ─────
        apply_product_ref(post, self.request.user, self.request.POST.get('product'))

        # ── Sondage : 2 à 4 réponses proposées ───────────────────────────
        from .models import PollOption
        answers = [a.strip()[:80] for a in self.request.POST.getlist('poll_option') if a.strip()][:PollOption.MAX]
        if len(answers) >= PollOption.MIN:
            PollOption.objects.bulk_create([PollOption(post=post, text=a, order=i) for i, a in enumerate(answers)])
            post.has_poll = True
            post.save(update_fields=['has_poll'])

        # ── Enregistrer les fichiers média ───────────────────────────────
        files = self.request.FILES.getlist('media_files')
        _logger.info("AddPostView: %d fichier(s) reçu(s) post #%s", len(files), post.pk)
        saved = 0
        for i, f in enumerate(files):
            try:
                store_post_media(post, f, order=i)
                saved += 1
            except Exception as e:
                _logger.exception("PostMedia FAILED (fichier=%s): %s", f.name, e)
        if saved:
            pass
        elif files:
            messages.warning(self.request, _("Les fichiers joints n'ont pas pu être enregistrés."))

        # Notifier amis et abonnés seulement si le post est publié immédiatement
        if post.status == Post.STATUS_PUBLISHED:
            try:
                author = self.request.user
                try:
                    friend_list = FriendList.objects.get(user=author)
                    friends = list(friend_list.friends.all())
                except Exception:
                    friends = []
                # … et les abonnés, qui voient aussi ce post dans leur fil
                seen = {f.pk for f in friends}
                if post.audience == Post.AUDIENCE_PUBLIC:
                    friends += list(Account.objects.filter(following_links__followed=author, is_active=True)
                                    .exclude(pk__in=seen))
                elif post.audience == Post.AUDIENCE_PRIVATE:
                    friends = []
                channel_layer = get_channel_layer()
                if channel_layer and friends:
                    for friend in friends:
                        try:
                            async_to_sync(channel_layer.group_send)(
                                f"user_{friend.id}",
                                {
                                    "type": "new_post_notification",
                                    "from_username": author.username,
                                    "from_image":    author.profile_image.url,
                                    "post_title":    post.title,
                                    "post_id":       post.id,
                                }
                            )
                        except Exception:
                            pass
            except Exception:
                pass

        # Redirection explicite — évite tout problème de résolution d'URL lazy
        if post.status in (Post.STATUS_DRAFT, Post.STATUS_SCHEDULED):
            redirect_url = reverse('post:mes-brouillons')
        else:
            redirect_url = reverse('post:post-view')

        # Détection AJAX via le champ 'ajax=1' dans le corps (plus fiable que
        # X-Requested-With qui peut être bloqué par Capacitor / Android WebView)
        is_ajax = (
            self.request.POST.get('ajax') == '1'
            or self.request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        )
        _logger.info("AddPostView: ajax=%s files_received=%d files_saved=%d post=#%s",
                     is_ajax, len(files), saved, post.pk)
        if is_ajax:
            # Rendre la carte du nouveau post pour injection immédiate dans le feed
            card_html = ''
            if post.status == Post.STATUS_PUBLISHED:
                try:
                    post.page_comments  = []
                    post.total_comments = 0
                    post.reaction_counts = {}
                    post.user_reaction  = None
                    post.total_reactions = 0
                    post.repost_count   = 0
                    post.user_reposted  = False
                    _attach_media([post], [post.id])
                    card_html = render_to_string(
                        'post/post_cards_fragment.html',
                        {'posts_of_the_page': [post], 'request': self.request},
                        request=self.request,
                    )
                except Exception as e:
                    _logger.exception("AddPostView AJAX card render error: %s", e)
            return JsonResponse({
                'ok': True,
                'html': card_html,
                'post_id': post.id,
                # La page « Créer un post » attend l'adresse de retour : sans elle,
                # son script affichait « Erreur 200 » alors que le post était créé.
                'redirect': redirect_url,
                'received': len(files),
                'saved': saved,
            })
        return redirect(redirect_url)

    def form_invalid(self, form):
        """Affiche les erreurs de formulaire de façon lisible."""
        _logger.warning("AddPostView form_invalid: %s", form.errors)
        is_ajax = (
            self.request.POST.get('ajax') == '1'
            or self.request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        )
        if is_ajax:
            return JsonResponse({'ok': False, 'errors': form.errors.as_json()}, status=400)
        return self.render_to_response(self.get_context_data(form=form))


# ──────────────────────────────────────────────
# Edit Post
# ──────────────────────────────────────────────
@method_decorator(login_required(login_url="login"), name="dispatch")
class UpdatePostView(LoginRequiredMixin, UpdateView):
    login_url = 'login'
    model = Post
    form_class = EditForm
    template_name = "post/update_post.html"

    def dispatch(self, request, *args, **kwargs):
        post = get_object_or_404(Post, pk=kwargs["pk"])
        if not can_manage_post(request.user, post):
            return HttpResponse(_("Vous ne pouvez pas modifier ce post."), status=403)
        self._was_published = post.status == Post.STATUS_PUBLISHED
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        try:
            ctx['existing_media'] = list(PostMedia.objects.filter(post=self.object).order_by('order'))
        except Exception:
            ctx['existing_media'] = []
        ctx['my_products'] = user_products(self.object.author)
        post = self.object
        ctx['current_product'] = ('boutique:%d' % post.shop_product_id if post.shop_product_id
                                  else 'bazar:%d' % post.annonce_id if post.annonce_id
                                  else 'resto:%d' % post.menu_item_id if post.menu_item_id else '')
        return ctx

    def form_valid(self, form):
        # Un brouillon édité peut être publié depuis le formulaire (action=publish).
        if self.request.POST.get('action') == 'publish' and form.instance.status == Post.STATUS_DRAFT:
            form.instance.status = Post.STATUS_PUBLISHED
        # Changer seulement « Visible par » n'est pas une correction du contenu.
        changed = bool([f for f in form.changed_data if f != 'audience'])
        response = super().form_valid(form)
        post = self.object
        apply_product_ref(post, post.author, self.request.POST.get('product'), clear_if_empty=True)
        if (self.request.POST.getlist('delete_media') or self.request.FILES.getlist('media_files')):
            changed = True
        # « Modifié » : seulement pour un post déjà publié avant cette correction.
        if changed and self._was_published:
            post.edited_at = timezone.now()
            post.save(update_fields=['edited_at'])

        # Supprimer les médias cochés
        delete_ids = self.request.POST.getlist('delete_media')
        if delete_ids:
            try:
                PostMedia.objects.filter(post=post, id__in=delete_ids).delete()
            except Exception as e:
                _logger.error("delete_media failed: %s", e)

        # Ajouter les nouveaux fichiers
        files = self.request.FILES.getlist('media_files')
        try:
            start_order = (PostMedia.objects.filter(post=post)
                           .order_by('-order').values_list('order', flat=True).first() or -1) + 1
        except Exception:
            start_order = 0
        for i, f in enumerate(files):
            try:
                store_post_media(post, f, order=start_order + i)
            except Exception as e:
                _logger.exception("UpdatePost: PostMedia FAILED (fichier=%s): %s", f.name, e)

        return response

    def get_success_url(self):
        if self.object.status in (Post.STATUS_DRAFT, Post.STATUS_SCHEDULED):
            return reverse("post:mes-brouillons")
        return reverse("post:post-detail", args=[self.object.pk])


@login_required(login_url="login")
@require_POST
def publish_draft(request, pk):
    """Publie un brouillon (ou un post programmé) de l'utilisateur, tel quel.

    « Publier maintenant » postait auparavant sur la vue d'édition, qui
    ignorait l'action et vidait le corps du brouillon (formulaire sans champs).
    Ici on ne touche qu'au statut.
    """
    post = get_object_or_404(Post, pk=pk, author=request.user)
    if post.status in (Post.STATUS_DRAFT, Post.STATUS_SCHEDULED):
        post.status = Post.STATUS_PUBLISHED
        post.scheduled_at = None
        post.save(update_fields=['status', 'scheduled_at'])
        messages.success(request, _("Votre post est publié."))
    return redirect('post:post-detail', post_id=post.pk)


@login_required(login_url="login")
@require_POST
def record_post_views(request):
    """Les cartes restées à l'écran (vz-post-card.js) : une vue par membre et par publication."""
    from .models import record_views
    ids = []
    for part in (request.POST.get('ids') or '').split(','):
        if part.strip().isdigit():
            ids.append(int(part))
    return JsonResponse({'ok': True, 'counts': record_views(request.user, ids) if ids else {}})


@login_required(login_url="login")
@require_POST
def set_audience(request, pk):
    """Change « Visible par » d'une publication personnelle (menu ⋯ de la carte)."""
    post = get_object_or_404(Post, pk=pk)
    if not can_manage_post(request.user, post) or post.group_id:
        raise Http404
    value = request.POST.get('audience')
    if value not in dict(Post.AUDIENCE_CHOICES):
        return JsonResponse({'error': 'audience'}, status=400)
    post.audience = value
    post.save(update_fields=['audience'])
    return JsonResponse({'ok': True, 'audience': value, 'icon': post.audience_icon,
                         'label': str(post.get_audience_display())})


@login_required(login_url="login")
@require_POST
def delete_post_now(request, pk):
    """Supprime un post de l'utilisateur (POST, après confirmation côté client)."""
    post = get_object_or_404(Post, pk=pk)
    if not can_manage_post(request.user, post):
        raise Http404
    was_draft = post.status in (Post.STATUS_DRAFT, Post.STATUS_SCHEDULED)
    post.delete()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'ok': True})
    messages.success(request, _("Post supprimé."))
    return redirect('post:mes-brouillons' if was_draft else 'post:post-view')


# ──────────────────────────────────────────────
# Delete Post
# ──────────────────────────────────────────────
@method_decorator(login_required(login_url="login"), name="dispatch")
class DeletePostView(LoginRequiredMixin, DeleteView):
    login_url = 'login'
    model = Post
    template_name = "post/delete_post.html"
    success_url = reverse_lazy("post:post-view")

    def dispatch(self, request, *args, **kwargs):
        post = get_object_or_404(Post, pk=kwargs["pk"])
        if not can_manage_post(request.user, post):
            return HttpResponse(_("Vous ne pouvez pas supprimer ce post."), status=403)
        return super().dispatch(request, *args, **kwargs)


# ──────────────────────────────────────────────
# Like / Unlike
# ──────────────────────────────────────────────
@login_required(login_url="login")
@require_POST
def like_post(request):
    """Ajoute/retire un like. POST uniquement.

    La vue acceptait le GET : un simple <img src="/feed/like/?post_id=1">
    sur un site tiers faisait liker le post par tout visiteur connecté
    (le middleware CSRF ne protège pas les requêtes GET).
    """
    post_id = request.POST.get("post_id") or request.GET.get("post_id")
    post    = get_visible_post_or_404(request.user, post_id)

    if post.likes.filter(id=request.user.id).exists():
        post.likes.remove(request.user)
        liked = False
    else:
        post.likes.add(request.user)
        liked = True

    # ── Requête AJAX → JSON (pas de rechargement, pas de scroll to top) ───────
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({
            'liked':       liked,
            'total_likes': post.likes.count(),
        })

    # ── Requête classique (fallback sans JS) → redirection ────────────────────
    # Redirection ouverte : ?next= (ou le Referer) était suivi sans contrôle,
    # ce qui permettait d'envoyer l'utilisateur vers un domaine tiers.
    next_url = request.POST.get("next") or request.GET.get("next") or request.META.get("HTTP_REFERER")
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(next_url)
    return redirect("post:post-view")


# ──────────────────────────────────────────────
# Follow / Unfollow
# ──────────────────────────────────────────────
def _follow_notify(follower, followed, link):
    """Prévient le membre suivi (cloche + push), une fois par jour au plus pour une même paire."""
    try:
        from datetime import timedelta
        from django.contrib.contenttypes.models import ContentType
        from notification.models import Notification, PushSubscription
        ct = ContentType.objects.get_for_model(Follow)
        recent = Notification.objects.filter(
            target=followed, from_user=follower, content_type=ct,
            timestamp__gte=timezone.now() - timedelta(days=1))
        if recent.exists():
            return
        url = reverse('account:view', kwargs={'user_id': follower.pk})
        Notification.objects.create(
            target=followed, from_user=follower, redirect_url=url,
            verb=f"{follower.username} started following you.",
            content_type=ct, object_id=link.pk)
        PushSubscription.send_notification(
            followed, 'Vazimba',
            _("%(name)s s’est abonné(e) à vous") % {'name': follower.username}, url)
    except Exception:
        _logger.exception("follow : notification")


@require_POST
def follow_toggle(request, user_id):
    """POST /post/follow/<id>/ — s'abonne ou se désabonne ; renvoie {ok, following, followers}.
    Suivre ne demande aucun accord : les publications visibles le sont déjà pour tous."""
    if not request.user.is_authenticated:
        return JsonResponse({'ok': False, 'error': 'auth'}, status=401)
    other = Account.objects.filter(pk=user_id, is_active=True).first()
    if other is None or not other.visible_to(request.user):
        return JsonResponse({'ok': False, 'error': 'introuvable'}, status=404)
    if other.pk == request.user.pk:
        return JsonResponse({'ok': False, 'error': 'self'}, status=400)
    existing = Follow.objects.filter(follower=request.user, followed=other)
    if existing.exists():
        existing.delete()
        following = False
    else:
        from account.models import UserBlock
        if other.pk in UserBlock.hidden_user_ids(request.user):
            return JsonResponse({'ok': False, 'error': 'bloque'}, status=403)
        link, created = Follow.objects.get_or_create(follower=request.user, followed=other)
        if created:
            _follow_notify(request.user, other, link)
        following = True
    return JsonResponse({'ok': True, 'following': following,
                         'followers': Follow.objects.filter(followed=other).count()})


@login_required(login_url="login")
def follow_lists(request):
    """Mes abonnés / mes abonnements. Listes personnelles : seul le nombre d'abonnés est public."""
    tab = 'abonnements' if request.GET.get('tab') == 'abonnements' else 'abonnes'
    if tab == 'abonnes':
        qs = Account.objects.filter(following_links__followed=request.user, is_active=True)\
            .order_by('-following_links__id')
    else:
        qs = Account.objects.filter(follower_links__follower=request.user, is_active=True)\
            .order_by('-follower_links__id')
    page = Paginator(qs, 30).get_page(request.GET.get('page'))
    mine = Follow.followed_ids(request.user)
    from django.db.models import Count
    counts = dict(Follow.objects.filter(followed_id__in=[m.pk for m in page], follower__is_active=True)
                  .values_list('followed_id').annotate(n=Count('id')))
    return render(request, 'post/follow_lists.html', {
        'tab': tab, 'page_obj': page,
        'filters_qs': 'tab=abonnements' if tab == 'abonnements' else '',
        'members': [(m, m.pk in mine, counts.get(m.pk, 0)) for m in page],
        'followers_count': Follow.objects.filter(followed=request.user, follower__is_active=True).count(),
        'following_count': Follow.objects.filter(follower=request.user, followed__is_active=True).count(),
    })


# ──────────────────────────────────────────────
# Comments
# ──────────────────────────────────────────────
def _broadcast_comment(post, comment):
    """Pousse le commentaire aux lecteurs du post abonnés via le WebSocket
    de notifications (groupe post_<id>, voir NotificationConsumer.subscribe_post).
    Le client calcule lui-même can_delete à partir de author_id / post_author_id."""
    try:
        from channels.layers import get_channel_layer
        from asgiref.sync import async_to_sync
        channel_layer = get_channel_layer()
        if not channel_layer:
            return
        try:
            avatar = comment.author.profile_image.url
        except Exception:
            avatar = '/static/images/default_profile_image.png'
        async_to_sync(channel_layer.group_send)(f"post_{post.id}", {
            "type": "post_comment",
            "post_id": post.id,
            "comment": {
                "id":             comment.id,
                "author":         comment.author.username,
                "author_id":      comment.author.id,
                "post_author_id": post.author_id,
                "avatar":         avatar,
                "body":           comment.body,
                "created_at":     relative_label(comment.created_at),
                "parent_id":      comment.parent_id,
            },
        })
    except Exception:
        _logger.exception("Diffusion WebSocket du commentaire %s impossible", comment.pk)


@login_required(login_url="login")
def add_comment(request, post_id):
    """Ajoute un commentaire via POST (AJAX ou classique)."""
    post = get_visible_post_or_404(request.user, post_id)
    if request.method != "POST":
        return JsonResponse({"error": "Méthode non autorisée."}, status=405)
    # Page dont le créateur a fermé les commentaires
    if post.group_id and not post.group.can_comment(request.user):
        return JsonResponse({"error": _("Les commentaires sont fermés sur cette page.")}, status=403)

    form = CommentForm(request.POST)
    if form.is_valid():
        comment = form.save(commit=False)
        comment.post   = post
        comment.author = request.user
        # Support threaded replies
        parent_id = request.POST.get('parent_id')
        if parent_id:
            try:
                from .models import Comment as CommentModel
                parent_comment = CommentModel.objects.get(id=int(parent_id), post=post)
                comment.parent = parent_comment
            except (ValueError, CommentModel.DoesNotExist):
                pass
        comment.save()
        _broadcast_comment(post, comment)

        # Notification au propriétaire du post — uniquement pour les commentaires racine
        # (les réponses à des commentaires ont leur propre notification ci-dessous)
        if post.author != request.user and not comment.parent:
            try:
                from django.urls import reverse
                from notification.models import Notification
                from django.contrib.contenttypes.models import ContentType
                from post.models import Post as PostModel
                from channels.layers import get_channel_layer
                from asgiref.sync import async_to_sync
                from django.contrib.humanize.templatetags.humanize import naturaltime

                post_ct = ContentType.objects.get_for_model(PostModel)
                post_url = request.build_absolute_uri(reverse('post:post-detail', args=[post.id]))
                notif = Notification.objects.create(
                    target=post.author,
                    from_user=request.user,
                    redirect_url=post_url,
                    verb=f"{request.user.username} a commenté votre post",
                    content_type=post_ct,
                    object_id=post.id,
                    read=False,
                )
                # Also keep VAPID push
                from notification.models import PushSubscription
                PushSubscription.send_notification(
                    user=post.author,
                    title='VAZIMBA — Commentaire',
                    body=f"{request.user.username} a commenté votre post : {comment.body[:60]}",
                    url=post_url,
                )
                # Diffusion temps réel : signal post_save de Notification (notification/signals.py)
            except Exception as e:
                import traceback; traceback.print_exc()

        # Notification à l'auteur du commentaire parent (réponse à un commentaire)
        # On notifie même si c'est le propriétaire du post — la réponse à son commentaire
        # est plus spécifique que "quelqu'un a commenté votre post".
        if comment.parent and comment.parent.author != request.user:
            try:
                from django.urls import reverse
                from notification.models import Notification, PushSubscription
                from django.contrib.contenttypes.models import ContentType
                from post.models import Post as PostModel
                from channels.layers import get_channel_layer
                from asgiref.sync import async_to_sync
                from django.contrib.humanize.templatetags.humanize import naturaltime

                post_ct  = ContentType.objects.get_for_model(PostModel)
                post_url = request.build_absolute_uri(reverse('post:post-detail', args=[post.id]))
                reply_target = comment.parent.author
                notif = Notification.objects.create(
                    target=reply_target,
                    from_user=request.user,
                    redirect_url=post_url,
                    verb=f"{request.user.username} a répondu à votre commentaire",
                    content_type=post_ct,
                    object_id=post.id,
                    read=False,
                )
                PushSubscription.send_notification(
                    user=reply_target,
                    title='VAZIMBA — Réponse',
                    body=f"{request.user.username} a répondu : {comment.body[:70]}",
                    url=post_url,
                )
                # Diffusion temps réel : signal post_save de Notification (notification/signals.py)
            except Exception:
                pass

        # ── Notifications aux utilisateurs mentionnés dans le commentaire ─
        import re as _re
        mentioned = set(_re.findall(r'@([a-zA-Z0-9_]{2,30})', comment.body))
        already_notified = {request.user.username.lower(), post.author.username.lower()}
        if comment.parent:
            already_notified.add(comment.parent.author.username.lower())
        for uname in mentioned:
            if uname.lower() in already_notified:
                continue
            try:
                from account.models import Account as _Acc
                from django.urls import reverse as _rev
                from notification.models import Notification as _Notif, PushSubscription as _Push
                from django.contrib.contenttypes.models import ContentType as _CT
                from channels.layers import get_channel_layer as _gcl
                from asgiref.sync import async_to_sync as _a2s
                from django.contrib.humanize.templatetags.humanize import naturaltime as _nt
                mentioned_user = _Acc.objects.get(username__iexact=uname)
                _post_ct  = _CT.objects.get_for_model(Post)
                _post_url = request.build_absolute_uri(_rev('post:post-detail', args=[post.id]))
                _notif = _Notif.objects.create(
                    target=mentioned_user, from_user=request.user,
                    redirect_url=_post_url,
                    verb=f"{request.user.username} vous a mentionné dans un commentaire",
                    content_type=_post_ct, object_id=post.id, read=False,
                )
                _Push.send_notification(
                    user=mentioned_user, title='VAZIMBA — Mention',
                    body=f"{request.user.username} vous a mentionné : {comment.body[:70]}",
                    url=_post_url,
                )
                _cl = _gcl()
                if _cl:
                    _a2s(_cl.group_send)(f"user_{mentioned_user.id}", {
                        "type": "post_action_notification",
                        "notification": {
                            "notification_type": "Post",
                            "notification_id":   str(_notif.pk),
                            "verb":              _notif.verb,
                            "natural_timestamp": str(_nt(_notif.timestamp)),
                            "timestamp":         str(_notif.timestamp),
                            "is_read":           "False",
                            "actions":           {"redirect_url": _post_url},
                            "from":              {"image_url": request.user.profile_image.url},
                        }
                    })
            except Exception:
                pass

        # Réponse JSON pour AJAX
        return JsonResponse({
            "ok":         True,
            "id":         comment.id,
            "author":     comment.author.username,
            "avatar":     comment.author.profile_image.url,
            "author_id":  comment.author.id,
            "body":       comment.body,
            "created_at": relative_label(comment.created_at),
            "can_delete": True,
            "parent_id":  comment.parent_id,
            "like_count": 0,
            "liked":      False,
        })

    blocked = form.non_field_errors()
    return JsonResponse({"error": str(blocked[0]) if blocked else "Commentaire invalide."}, status=400)


@login_required(login_url="login")
def new_comments(request, post_id):
    """
    Retourne les commentaires créés après `since` (ISO timestamp ou comment id).
    GET /post/<id>/comments/new/?since=<comment_id>
    """
    from django.views.decorators.http import require_GET
    post = get_visible_post_or_404(request.user, post_id)
    since_id = request.GET.get('since', 0)
    try:
        since_id = int(since_id)
    except (ValueError, TypeError):
        since_id = 0

    from .comments_utils import with_like_info, comment_like_payload
    qs = with_like_info(
        Comment.objects.filter(post=post, id__gt=since_id, parent__isnull=True), request.user
    ).select_related('author').order_by('id')
    comments = []
    for c in qs:
        can_delete = (request.user == c.author or request.user == post.author)
        comments.append({
            "id":        c.id,
            "author":    c.author.username,
            "author_id": c.author.id,
            "avatar":    c.author.profile_image.url,
            "body":      c.body,
            "created_at": relative_label(c.created_at),
            "can_delete": can_delete,
            "parent_id": c.parent_id,
            **comment_like_payload(c),
        })
    return JsonResponse({"comments": comments})


@login_required(login_url="login")
@require_POST
def delete_comment(request, comment_id):
    """Supprime un commentaire (auteur ou auteur du post uniquement).

    POST obligatoire : en GET, la suppression était déclenchable depuis un
    site tiers sans jeton CSRF.
    """
    comment = get_object_or_404(Comment, id=comment_id)
    if request.user != comment.author and request.user != comment.post.author:
        return JsonResponse({"error": "Non autorisé."}, status=403)
    comment.delete()
    return JsonResponse({"ok": True})


@login_required(login_url="login")
@require_POST
def like_comment(request, comment_id):
    """Bascule le « j'aime » de l'utilisateur sur un commentaire. Retourne JSON.

    Mêmes règles que le reste des commentaires : le post doit être visible
    (brouillon, groupe privé, post masqué, auteur bloqué → 404) et l'auteur
    du commentaire ne doit être ni bloqué par moi ni m'avoir bloqué.
    """
    from django.db import IntegrityError, transaction
    from account.models import UserBlock
    from .models import CommentLike

    comment = get_object_or_404(Comment.objects.select_related('author'), id=comment_id)
    post = get_visible_post_or_404(request.user, comment.post_id)
    if comment.author_id in UserBlock.hidden_user_ids(request.user):
        raise Http404("Commentaire introuvable.")

    deleted, _ = CommentLike.objects.filter(comment=comment, user=request.user).delete()
    liked = not deleted
    if liked:
        try:
            with transaction.atomic():
                CommentLike.objects.create(comment=comment, user=request.user)
        except IntegrityError:
            pass        # double clic simultané : le like existe déjà

    if liked and comment.author_id != request.user.id:
        _notify_comment_like(request, post, comment)

    return JsonResponse({
        "liked": liked,
        "count": CommentLike.objects.filter(comment=comment).count(),
    })


def _notify_comment_like(request, post, comment):
    """Notification à l'auteur du commentaire (une seule par membre et par post :
    aimer, retirer puis aimer de nouveau ne fait que la rafraîchir)."""
    try:
        from django.urls import reverse
        from django.contrib.contenttypes.models import ContentType
        from notification.models import Notification

        post_ct = ContentType.objects.get_for_model(Post)
        verb = f"{request.user.username} a aimé votre commentaire"
        notif = Notification.objects.filter(
            target=comment.author, from_user=request.user,
            content_type=post_ct, object_id=post.id, verb=verb,
        ).first()
        if notif is None:
            Notification.objects.create(
                target=comment.author, from_user=request.user,
                redirect_url=request.build_absolute_uri(reverse('post:post-detail', args=[post.id])),
                verb=verb, content_type=post_ct, object_id=post.id, read=False,
            )
        else:
            notif.read = False
            notif.timestamp = timezone.now()
            notif.save(update_fields=['read', 'timestamp'])
        # Diffusion temps réel : signal post_save de Notification (notification/signals.py)
    except Exception:
        _logger.exception("Notification « commentaire aimé » impossible (commentaire %s)", comment.pk)


# ──────────────────────────────────────────────
# Reactions
# ──────────────────────────────────────────────
@login_required(login_url="login")
def react_post(request):
    """Ajoute, change ou supprime une réaction (toggle). Retourne JSON."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST only'}, status=405)

    post_id       = request.POST.get('post_id')
    reaction_type = request.POST.get('reaction', 'like')
    post          = get_visible_post_or_404(request.user, post_id)

    VALID = {'like', 'heart', 'laugh', 'wow', 'sad'}
    if reaction_type not in VALID:
        return JsonResponse({'error': 'Invalid reaction'}, status=400)

    try:
        existing = Reaction.objects.get(post=post, user=request.user)
        if existing.reaction_type == reaction_type:
            # Même réaction → suppression (toggle off)
            existing.delete()
            user_reaction = None
        else:
            # Réaction différente → mise à jour
            existing.reaction_type = reaction_type
            existing.save(update_fields=['reaction_type'])
            user_reaction = reaction_type
    except Reaction.DoesNotExist:
        # Double appui : deux requêtes arrivent ensemble et créent chacune la réaction. La
        # seconde bute sur la contrainte d'unicité : la réaction existe déjà, on la garde.
        from django.db import IntegrityError, transaction
        try:
            with transaction.atomic():
                Reaction.objects.create(post=post, user=request.user, reaction_type=reaction_type)
        except IntegrityError:
            Reaction.objects.filter(post=post, user=request.user).update(reaction_type=reaction_type)
        user_reaction = reaction_type

    # Compte par type
    from django.db.models import Count
    counts_qs = (
        Reaction.objects.filter(post=post)
        .values('reaction_type')
        .annotate(c=Count('id'))
    )
    counts = {row['reaction_type']: row['c'] for row in counts_qs}
    total  = sum(counts.values())

    # Notification au propriétaire du post (only for new reactions, not toggling off)
    if user_reaction and post.author != request.user:
        try:
            from django.urls import reverse
            from notification.models import Notification
            from django.contrib.contenttypes.models import ContentType
            from post.models import Post as PostModel
            from channels.layers import get_channel_layer
            from asgiref.sync import async_to_sync
            from django.contrib.humanize.templatetags.humanize import naturaltime

            EMOJI = {'like': '👍', 'heart': '❤️', 'laugh': '😂', 'wow': '😮', 'sad': '😢'}
            emoji = EMOJI.get(user_reaction, '👍')
            post_ct = ContentType.objects.get_for_model(PostModel)
            post_url = request.build_absolute_uri(reverse('post:post-detail', args=[post.id]))

            # Only create notification if one doesn't already exist for this user+post (avoid spam)
            notif, created = Notification.objects.get_or_create(
                target=post.author,
                from_user=request.user,
                content_type=post_ct,
                object_id=post.id,
                defaults={
                    'redirect_url': post_url,
                    'verb': f"{request.user.username} a réagi {emoji} à votre post",
                    'read': False,
                }
            )
            if not created:
                notif.verb = f"{request.user.username} a réagi {emoji} à votre post"
                notif.read = False
                notif.timestamp = timezone.now()
                notif.save(update_fields=['verb', 'read', 'timestamp'])

            # Also keep VAPID push
            from notification.models import PushSubscription
            PushSubscription.send_notification(
                user=post.author,
                title='VAZIMBA — Réaction',
                body=f"{request.user.username} a réagi {emoji} à votre post",
                url=post_url,
            )
            # Diffusion temps réel : signal post_save de Notification (notification/signals.py)
        except Exception as e:
            import traceback; traceback.print_exc()

    return JsonResponse({
        'user_reaction': user_reaction,
        'counts':        counts,
        'total':         total,
    })


# ──────────────────────────────────────────────
# Hashtag Search
# ──────────────────────────────────────────────
@login_required(login_url="login")
def hashtag_view(request, tag):
    """Affiche les posts contenant un hashtag donné."""
    from django.db.models import Q, Count
    tag_clean = tag.lstrip('#').lower()
    posts = unsealed(visible_posts(
        Post.objects.filter(
            Q(body__icontains='#' + tag_clean) | Q(title__icontains='#' + tag_clean)
        ).select_related('author', 'group').order_by('-id'),
        request.user,
    ))

    paginator = Paginator(posts, 10)
    page_number = request.GET.get('page')
    posts_page = paginator.get_page(page_number)

    # Même carte que le fil (réactions, commentaires, favoris, menu ⋯)
    _decorate_feed_posts(posts_page, request.user)

    return render(request, 'post/hashtag.html', {
        'tag':   '#' + tag_clean,
        'posts': posts_page,
    })


# ──────────────────────────────────────────────
# Mention autocomplete
# ──────────────────────────────────────────────
@login_required(login_url="login")
def mention_autocomplete(request):
    """Retourne les utilisateurs dont le nom commence par 'q' (pour l'autocomplétion)."""
    q = request.GET.get('q', '').strip()
    if not q:
        return JsonResponse({'users': []})
    # Mêmes exclusions que la recherche : ni comptes inactifs, ni « Pola
    # seulement », ni comptes bloqués (dans un sens ou dans l'autre).
    from account.models import UserBlock
    users = (User.objects.filter(username__istartswith=q, is_active=True)
             .exclude(pola_mode=Account.POLA_ONLY)
             .exclude(id__in=UserBlock.hidden_user_ids(request.user))
             .values('id', 'username')[:8])
    result = [
        {'id': u['id'], 'username': u['username']}
        for u in users
    ]
    return JsonResponse({'users': result})




# ──────────────────────────────────────────────
# Repost (toggle)
# ──────────────────────────────────────────────
@login_required(login_url="login")
def repost_post(request):
    """Toggle repost : publie ou annule la republication d'un post."""
    if request.method != "POST":
        return JsonResponse({"error": "POST only"}, status=405)
    post_id = request.POST.get("post_id")
    post = get_visible_post_or_404(request.user, post_id)
    if not post.is_shareable and not Repost.objects.filter(user=request.user, post=post).exists():
        return JsonResponse({"error": _("Cette publication n'est pas publique.")}, status=403)

    repost, created = Repost.objects.get_or_create(user=request.user, post=post)
    if not created:
        repost.delete()
        reposted = False
    else:
        reposted = True

    repost_count = post.reposts.count()

    # Notification à l'auteur du post original (uniquement lors d'un nouveau repost)
    if reposted and post.author != request.user:
        try:
            from django.urls import reverse
            from notification.models import Notification, PushSubscription
            from django.contrib.contenttypes.models import ContentType
            from channels.layers import get_channel_layer
            from asgiref.sync import async_to_sync
            from django.contrib.humanize.templatetags.humanize import naturaltime

            post_ct  = ContentType.objects.get_for_model(Post)
            post_url = request.build_absolute_uri(reverse('post:post-detail', args=[post.id]))

            notif, _created = Notification.objects.get_or_create(
                target=post.author,
                from_user=request.user,
                content_type=post_ct,
                object_id=post.id,
                verb=f"{request.user.username} a reposté votre post",
                defaults={'redirect_url': post_url, 'read': False},
            )
            notif.read = False
            notif.redirect_url = post_url
            notif.timestamp = timezone.now()
            notif.save(update_fields=['read', 'redirect_url', 'timestamp'])

            PushSubscription.send_notification(
                user=post.author,
                title='VAZIMBA — Repost',
                body=f"{request.user.username} a reposté votre post",
                url=post_url,
            )

            # Diffusion temps réel : signal post_save de Notification (notification/signals.py)
        except Exception:
            import traceback; traceback.print_exc()

    return JsonResponse({"reposted": reposted, "repost_count": repost_count})

import re as _re
# Robots qui lisent un lien pour en fabriquer l'aperçu, et robots d'indexation
_PREVIEW_BOTS = _re.compile(
    r'bot|crawl|spider|facebookexternalhit|facebookcatalog|meta-external|whatsapp|telegram|slack|discord|'
    r'linkedin|pinterest|skype|preview|embed|curl|wget|python|headless|lighthouse|monitor', _re.I)


def _post_public_preview(request, post_id):
    """Aperçu public d'une publication, pour un visiteur non connecté.

    C'est ce que lisent Facebook, WhatsApp, X… quand un lien de publication est
    partagé : sans cette page, ils étaient renvoyés vers « Se connecter » et
    l'aperçu montrait le logo au lieu de la publication.

    Seules les publications que tout membre peut voir sont montrées (publiées,
    hors groupe privé, non retirées par la modération, capsule non scellée,
    auteur actif), et seulement un extrait : texte court, première image, nom de
    l'auteur. Commentaires et réactions restent réservés aux membres. Dans tous
    les autres cas on renvoie à la connexion, comme avant.
    """
    from django.contrib.auth.views import redirect_to_login
    from django.utils.html import strip_tags

    try:
        post = get_visible_post_or_404(request.user, post_id, Post.objects.select_related('author', 'group'))
    except Http404:
        post = None
    if post is None or post.is_locked or not post.author.is_active:
        return redirect_to_login(request.get_full_path(), login_url=reverse('login'))

    image_url, has_video = None, False
    for media in PostMedia.objects.filter(post=post).order_by('order', 'id')[:6]:
        if media.media_type == PostMedia.VIDEO:
            has_video = True
            try:
                candidate = media.poster.url if media.poster and media.poster.name else None
            except Exception:
                candidate = None
        else:
            candidate = media.url
        if candidate:
            image_url = candidate
            break
    if not image_url and post.header_image_url and not post.is_video():
        image_url = post.header_image_url
    if image_url:
        image_url = request.build_absolute_uri(image_url)

    # Mesure pour le tableau de bord : un visiteur (pas un robot d'aperçu) est arrivé par un
    # lien partagé. Le repère en session sert à compter son inscription éventuelle.
    if not _PREVIEW_BOTS.search(request.META.get('HTTP_USER_AGENT', '') or 'bot'):
        from personal.models import DailyCounter
        if not request.session.get('vz_share'):
            request.session['vz_share'] = 1
            DailyCounter.bump(DailyCounter.SHARE_VIEW)

    text = ' '.join(strip_tags(post.body or '').split())
    title = (post.title or '').strip()
    return render(request, 'post/post_public.html', {
        'post': post,
        'preview_title': title or _('Publication de %(name)s') % {'name': post.author.username},
        'preview_text': text,
        'preview_image': image_url,
        'preview_has_video': has_video,
        'canonical_url': request.build_absolute_uri(reverse('post:post-detail', args=[post.pk])),
        'next_url': reverse('post:post-detail', args=[post.pk]),
        'android_open_url': _android_open_url(request, post),
    })


def _android_open_url(request, post):
    """Sur un téléphone Android (hors application) : lien « intent » qui ouvre la
    publication dans l'application si elle est installée, sinon sa fiche Google Play."""
    from urllib.parse import quote
    from ZOOT.context_processors import native_platform
    ua = request.META.get('HTTP_USER_AGENT', '') or ''
    if 'Android' not in ua or native_platform(request):
        return ''
    store = 'https://play.google.com/store/apps/details?id=com.vazimba.io'
    path = reverse('post:post-detail', args=[post.pk])
    return (f'intent://{request.get_host()}{path}#Intent;scheme=https;package=com.vazimba.io;'
            f'S.browser_fallback_url={quote(store, safe="")};end')


def post_detail(request, post_id):
    """Page de détail d'un post — toutes les réactions et tous les commentaires.

    Visiteur non connecté : aperçu public (voir _post_public_preview)."""
    if not request.user.is_authenticated:
        return _post_public_preview(request, post_id)

    from django.shortcuts import get_object_or_404
    from django.db.models import Count
    from django.urls import reverse

    post = get_visible_post_or_404(request.user, post_id, Post.objects.select_related('author', 'group'))

    # Même décoration que le fil : la page réutilise la carte commune
    # (réactions, favoris, republications, médias, état « capsule scellée »).
    _decorate_feed_posts([post], request.user)

    # Ici on montre tous les commentaires (le fil n'en charge qu'une fenêtre).
    if not post.is_locked:
        from account.models import UserBlock
        from .comments_utils import with_like_info
        from .moderation import hidden_reported_ids
        hidden = UserBlock.hidden_user_ids(request.user)
        all_comments = [
            c for c in with_like_info(
                Comment.objects.filter(post=post).exclude(id__in=hidden_reported_ids(Comment)), request.user)
            .select_related('author').order_by('created_at', 'id')
            if c.author_id not in hidden
        ]
        top_comments = [c for c in all_comments if c.parent_id is None]
        replies_map = {}
        for c in all_comments:
            if c.parent_id:
                replies_map.setdefault(c.parent_id, []).append(c)
        for c in top_comments:
            c.reply_list = replies_map.get(c.id, [])
        post.page_comments = top_comments
        post.total_comments = len(all_comments)
    else:
        post.page_comments = []

    return render(request, 'post/post_detail.html', {
        'post': post,
        'posts_of_the_page': [post],
    })


# ── Signalement de contenu ────────────────────────────────────────────────────
@login_required(login_url='login')
def report_content(request):
    """AJAX POST — signaler un contenu (post, annonce, profil, ...)."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Méthode non autorisée.'}, status=405)

    from django.contrib.contenttypes.models import ContentType
    from post.models import Report

    ct_name   = request.POST.get('ct')       # ex: 'post', 'annonce', 'account'
    object_id = request.POST.get('object_id')
    reason    = request.POST.get('reason', 'other')
    comment   = request.POST.get('comment', '').strip()

    if not ct_name or not object_id:
        return JsonResponse({'error': 'Paramètres manquants.'}, status=400)

    # Mapping nom simple → app_label.model
    CT_MAP = {
        'post':       ('post',     'post'),
        'annonce':    ('bazar',    'annonce'),
        'account':    ('account',  'account'),
        'comment':    ('post',     'comment'),
        'group':      ('group',    'group'),
        'restaurant': ('resto',    'restaurant'),
        'lieu':       ('tourisme', 'lieutouristique'),
        'story':      ('stories',  'story'),
        'message':    ('chat',     'roomchatmessage'),
        'live':       ('video',    'liveroom'),
        'shop':       ('boutique', 'shop'),
        'shop_review': ('boutique', 'shopreview'),
    }
    mapping = CT_MAP.get(ct_name)
    if not mapping:
        return JsonResponse({'error': 'Type de contenu inconnu.'}, status=400)

    try:
        ct = ContentType.objects.get(app_label=mapping[0], model=mapping[1])
    except ContentType.DoesNotExist:
        return JsonResponse({'error': 'Contenu introuvable.'}, status=404)

    if reason not in dict(Report.REASON_CHOICES):
        reason = Report.REASON_OTHER
    try:
        object_id = int(object_id)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Paramètres manquants.'}, status=400)
    if not ct.model_class().objects.filter(pk=object_id).exists():
        return JsonResponse({'error': 'Contenu introuvable.'}, status=404)

    report, created = Report.objects.get_or_create(
        reporter=request.user,
        content_type=ct,
        object_id=object_id,
        defaults={'reason': reason, 'comment': comment[:2000]},
    )
    if created:
        # Chaque signalement part aussitôt chez les administrateurs :
        # ils s'engagent à le traiter dans les 24 heures.
        from .moderation import notify_admins
        notify_admins(report)

    # Le membre qui signale une publication ne la revoit plus, sans attendre
    # la décision de la modération.
    hidden = False
    if ct_name == 'post':
        from .models import PostHide
        if not Post.objects.filter(pk=object_id, author=request.user).exists():
            PostHide.objects.get_or_create(user=request.user, post_id=object_id)
            from .foryou import invalidate_rank
            invalidate_rank(request.user)
            hidden = True

    return JsonResponse({'ok': True, 'hidden': hidden})


# ── Recherche globale ─────────────────────────────────────────────────────────
def global_search_view(request):
    """Page /recherche/ — posts + annonces + utilisateurs."""
    from django.db.models import Q
    from post.models import Hashtag
    from bazar.models import Annonce

    query    = request.GET.get('q', '').strip()
    context  = {'query': query, 'total': 0}

    if query:
        from friend.models import FriendList

        # Users
        accounts_qs = Account.objects.filter(
            Q(username__icontains=query)
        ).exclude(pola_mode=Account.POLA_ONLY)[:20]

        accounts_with_friend = []
        if request.user.is_authenticated:
            try:
                fl = FriendList.objects.get(user=request.user)
                friend_ids = set(fl.friends.values_list('id', flat=True))
            except Exception:
                friend_ids = set()
            for acc in accounts_qs:
                accounts_with_friend.append((acc, acc.id in friend_ids))
        else:
            accounts_with_friend = [(acc, False) for acc in accounts_qs]

        # Posts — visible_posts() écarte brouillons, posts programmés non
        # échus et posts de groupes privés dont l'utilisateur n'est pas membre.
        posts_qs = unsealed(visible_posts(
            Post.objects.filter(
                Q(title__icontains=query) | Q(body__icontains=query)
            ).select_related('author', 'group'),
            request.user,
        ))[:20]

        # Hashtags
        hashtags_qs = Hashtag.objects.filter(tag__icontains=query)[:10]

        # Annonces bazar
        annonces_qs = Annonce.objects.filter(
            Q(title__icontains=query) | Q(description__icontains=query),
            status='active',
        ).select_related('seller').prefetch_related('images')[:20]

        context['accounts']  = accounts_with_friend
        context['posts']     = posts_qs
        context['hashtags']  = hashtags_qs
        context['annonces']  = annonces_qs
        context['total']     = (
            len(accounts_with_friend) + posts_qs.count()
            + hashtags_qs.count() + annonces_qs.count()
        )

    else:
        context.update(_explore_context(request.user))

    return render(request, 'post/recherche.html', context)


def _explore_context(user, limit=36):
    """Page Explorer (recherche sans requête) : grille des publications avec photo
    ou vidéo, les plus appréciées d'abord parmi les récentes, et hashtags du moment.
    Mêmes règles de visibilité que le fil (brouillons, groupes privés, blocages)."""
    from django.db.models import Count
    recent = unsealed(visible_posts(
        Post.objects.filter(media_files__isnull=False), user,
    )).order_by('-id').values_list('id', flat=True).distinct()[:150]
    posts = list(
        Post.objects.filter(id__in=list(recent))
        .annotate(explore_score=Count('reactions', distinct=True) + Count('comments', distinct=True))
        .order_by('-explore_score', '-id')
        .prefetch_related('media_files')[:limit]
    )
    tiles = []
    for p in posts:
        medias = list(p.media_files.all())
        first = medias[0] if medias else None
        if first is None:
            continue
        thumb = first.url if not first.is_video else (first.poster.url if first.poster else None)
        if not thumb and not first.is_video:
            continue
        tiles.append({'post': p, 'thumb': thumb, 'is_video': first.is_video,
                      'video_url': first.url if first.is_video and not thumb else None,
                      'many': len(medias) > 1, 'score': p.explore_score})
    return {'explore_tiles': tiles, 'explore_hashtags': get_trending_hashtags(limit=12)}


# ──────────────────────────────────────────────
# Bookmark (sauvegarder un post)
# ──────────────────────────────────────────────
@login_required(login_url="login")
@require_POST
def bookmark_post(request):
    """Toggle bookmark AJAX. POST {post_id}. Returns {ok, saved: bool, count: int}."""
    from .models import PostBookmark
    post_id = request.POST.get('post_id')
    post = get_visible_post_or_404(request.user, post_id)
    bk, created = PostBookmark.objects.get_or_create(user=request.user, post=post)
    if not created:
        bk.delete()
    count = post.bookmarks.count()
    return JsonResponse({'ok': True, 'saved': created, 'count': count})


@login_required(login_url="login")
@require_POST
def hide_post(request):
    """Masque un post du fil pour l'utilisateur courant (toggle). POST {post_id}."""
    from .models import PostHide
    post_id = request.POST.get('post_id')
    if not str(post_id or '').isdigit():
        return JsonResponse({'ok': False, 'error': 'bad_id'}, status=400)
    if request.POST.get('undo') == '1':
        # Le post masqué n'est plus « visible » : on ne passe pas par visible_posts()
        PostHide.objects.filter(user=request.user, post_id=post_id).delete()
        return JsonResponse({'ok': True, 'hidden': False})
    post = get_visible_post_or_404(request.user, post_id)
    if post.author_id == request.user.id:
        return JsonResponse({'ok': False, 'error': 'own_post'}, status=400)
    PostHide.objects.get_or_create(user=request.user, post=post)
    from .foryou import invalidate_rank
    invalidate_rank(request.user)
    return JsonResponse({'ok': True, 'hidden': True})


# ──────────────────────────────────────────────
# Mes brouillons & posts programmés
# ──────────────────────────────────────────────
@login_required(login_url="login")
def mes_brouillons(request):
    """Page listant les brouillons et posts programmés de l'utilisateur."""
    from django.utils import timezone as _tz
    from django.db.models import Q
    now = _tz.now()
    posts = Post.objects.filter(
        author=request.user,
    ).filter(
        Q(status='draft') | Q(status='scheduled')
    ).order_by('-id')
    return render(request, 'post/mes_brouillons.html', {'posts': posts, 'now': now})


# ──────────────────────────────────────────────
# Mes posts sauvegardés (bookmarks)
# ──────────────────────────────────────────────
@login_required(login_url="login")
def mes_favoris_posts(request):
    """Page listant les posts que l'utilisateur a sauvegardés."""
    from .models import PostBookmark
    # Une publication sauvegardée puis réservée à d'autres par son auteur disparaît d'ici.
    bookmarks = PostBookmark.objects.filter(
        user=request.user,
        post_id__in=visible_posts(Post.objects.filter(bookmarks__user=request.user), request.user).values('id'),
    ).select_related('post', 'post__author').order_by('-created_at')
    return render(request, 'post/mes_favoris_posts.html', {'bookmarks': bookmarks})


# Conservé comme point d'API (couvert par ZOOT/tests_security.py) ; la modale
# « qui a réagi » qui l'appelait a été retirée du fil.
@login_required(login_url="login")
def reactions_who(request, post_id):
    """GET /post/<id>/reactions/ — liste des utilisateurs qui ont réagi."""
    post = get_visible_post_or_404(request.user, post_id)
    try:
        filter_type = request.GET.get('type', '')  # '' = tous
        qs = Reaction.objects.filter(post=post, user__is_active=True).select_related('user')
        if request.user.is_authenticated:
            from account.models import UserBlock
            hidden = UserBlock.hidden_user_ids(request.user)
            if hidden:
                qs = qs.exclude(user_id__in=hidden)
        if filter_type:
            qs = qs.filter(reaction_type=filter_type)
        qs = qs.order_by('-created_at')[:200]

        EMOJI_MAP = {'like': '👍', 'heart': '❤️', 'laugh': '😂', 'wow': '😮', 'sad': '😢'}

        rows = []
        for r in qs:
            try:
                avatar = r.user.profile_image.url if r.user.profile_image else None
            except Exception:
                avatar = None
            rows.append({
                'id':            r.user.id,
                'username':      r.user.username,
                'avatar':        avatar or '/static/images/default_profile_image.png',
                'reaction_type': r.reaction_type,
                'emoji':         EMOJI_MAP.get(r.reaction_type, ''),
            })

        # Comptages par type pour les onglets
        from django.db.models import Count
        counts_qs = (
            Reaction.objects.filter(post=post)
            .values('reaction_type')
            .annotate(c=Count('id'))
        )
        counts = {row['reaction_type']: row['c'] for row in counts_qs}
        total  = sum(counts.values())

        resp = JsonResponse({'rows': rows, 'counts': counts, 'total': total})
        resp['Cache-Control'] = 'no-store'
        return resp

    except Exception as exc:
        import logging
        logging.getLogger(__name__).exception('reactions_who error post_id=%s: %s', post_id, exc)
        return JsonResponse({'error': 'Erreur serveur.', 'rows': [], 'counts': {}, 'total': 0}, status=500)


# ── Sondage : voter ───────────────────────────────────────────────────────────
@login_required(login_url='login')
@require_POST
def poll_vote(request):
    """Vote (ou change son vote) dans le sondage d'une publication. Retourne l'état du sondage."""
    from django.db import IntegrityError, transaction
    from .models import PollOption, PollVote, poll_state
    post = get_visible_post_or_404(request.user, request.POST.get('post_id'))
    option_id = request.POST.get('option_id') or ''
    option = PollOption.objects.filter(pk=option_id if option_id.isdigit() else 0, post=post).first()
    if option is None:
        return JsonResponse({'error': _('Réponse introuvable.')}, status=400)
    try:
        with transaction.atomic():
            PollVote.objects.update_or_create(post=post, user=request.user, defaults={'option': option})
    except IntegrityError:        # double appui : la voix est déjà enregistrée
        PollVote.objects.filter(post=post, user=request.user).update(option=option)
    from django.utils.translation import ngettext
    state = poll_state(post, request.user)
    label = ngettext('%(n)s vote', '%(n)s votes', state['total']) % {'n': state['total']}
    return JsonResponse({'ok': True, 'total_label': label, **state})
