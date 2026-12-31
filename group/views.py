import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _

from post.models import Post, Comment, Reaction, PostMedia, Repost
from post.visibility import visible_posts
from .forms import GroupForm, PageForm
from .models import Group, GroupMembership, GroupEvent, GroupJoinRequest, PageProgram, program_grid

# ── Regex pour extraire les hashtags du texte brut / HTML ────────────────────
_HASHTAG_RE = re.compile(r'#([A-Za-zÀ-ÿ0-9_]{2,60})')


# ── Helpers réutilisés depuis post/views ──────────────────────────────────────
def _attach_media(posts, post_ids):
    try:
        media_qs = PostMedia.objects.filter(post_id__in=post_ids).order_by('order')
        media_map = {}
        for m in media_qs:
            media_map.setdefault(m.post_id, []).append(m)
        for post in posts:
            post.media_list = media_map.get(post.id, [])
    except Exception:
        for post in posts:
            post.media_list = []


def _enrich_posts(posts, post_ids, user):
    """Attache commentaires, réactions, reposts à une liste de posts."""
    from django.db.models import Count as DjCount

    # Commentaires
    from post.comments_utils import with_like_info
    comments_all = list(
        with_like_info(Comment.objects.filter(post_id__in=post_ids), user)
        .select_related('author').order_by('created_at')
    )
    top_by_post = {}
    replies_map = {}
    for c in comments_all:
        if c.parent_id is None:
            top_by_post.setdefault(c.post_id, []).append(c)
        else:
            replies_map.setdefault(c.parent_id, []).append(c)
    for clist in top_by_post.values():
        for c in clist:
            c.reply_list = replies_map.get(c.id, [])

    # Réactions
    reactions_qs = (
        Reaction.objects.filter(post_id__in=post_ids)
        .values('post_id', 'reaction_type')
        .annotate(c=DjCount('id'))
    )
    reactions_by_post = {}
    for row in reactions_qs:
        reactions_by_post.setdefault(row['post_id'], {})[row['reaction_type']] = row['c']

    user_reactions = {}
    if user.is_authenticated:
        for pid, rtype in Reaction.objects.filter(
            post_id__in=post_ids, user=user
        ).values_list('post_id', 'reaction_type'):
            user_reactions[pid] = rtype

    # Reposts
    try:
        counts_qs = Repost.objects.filter(post_id__in=post_ids).values('post_id').annotate(c=DjCount('id'))
        count_map = {row['post_id']: row['c'] for row in counts_qs}
        user_reposts = set(
            Repost.objects.filter(post_id__in=post_ids, user=user).values_list('post_id', flat=True)
        ) if user.is_authenticated else set()
    except Exception:
        count_map = {}
        user_reposts = set()
    bookmarked = set()
    if user.is_authenticated:
        from post.models import PostBookmark
        bookmarked = set(PostBookmark.objects.filter(user=user, post_id__in=post_ids)
                         .values_list('post_id', flat=True))

    for post in posts:
        top = top_by_post.get(post.id, [])
        for c in top:
            if not hasattr(c, 'reply_list'):
                c.reply_list = []
        post.page_comments   = top
        post.total_comments  = len(top) + sum(len(c.reply_list) for c in top)
        post.reaction_counts = reactions_by_post.get(post.id, {})
        post.user_reaction   = user_reactions.get(post.id)
        post.total_reactions = sum(post.reaction_counts.values())
        post.repost_count    = count_map.get(post.id, 0)
        post.user_reposted   = post.id in user_reposts
        post.is_bookmarked   = post.id in bookmarked

    _attach_media(posts, post_ids)
    try:
        from post.products import attach_products
        attach_products(posts)
    except Exception:
        for post in posts:
            post.product = None


# ── Helpers ───────────────────────────────────────────────────────────────────

import unicodedata

def _sorted_categories():
    """Retourne CATEGORY_CHOICES trié alphabétiquement (sans emoji, sans accents)."""
    def _key(item):
        label = item[1].lstrip()
        # Sauter les caractères non-lettre en début (emoji, symboles)
        i = 0
        while i < len(label) and unicodedata.category(label[i]) not in ('Ll', 'Lu', 'Lt', 'Lm', 'Lo'):
            i += 1
        word = label[i:]
        # Normaliser les accents (é→e, â→a…) pour le tri
        normalized = unicodedata.normalize('NFD', word).encode('ascii', 'ignore').decode('ascii')
        return normalized.lower()
    return sorted(Group.CATEGORY_CHOICES, key=_key)


def _strip_html(text):
    """Supprime les balises HTML d'un texte."""
    if not text:
        return ''
    return re.sub(r'<[^>]+>', ' ', str(text))


def _get_trending_hashtags(group, limit=10):
    """Extrait les hashtags les plus utilisés dans les posts du groupe."""
    posts_bodies = Post.objects.filter(group=group).order_by('-id').values_list('body', flat=True)[:500]
    counter = {}
    for body in posts_bodies:
        for tag in _HASHTAG_RE.findall(_strip_html(body)):
            tag_lower = tag.lower()
            counter[tag_lower] = counter.get(tag_lower, 0) + 1
    sorted_tags = sorted(counter.items(), key=lambda x: -x[1])[:limit]
    return sorted_tags  # liste de (tag, count)


def _get_recommended_groups(user, exclude_ids, limit=6):
    """
    Groupes recommandés pour `user` :
    1. Groupes publics de la même catégorie que ses groupes actuels
    2. Groupes publics avec beaucoup de membres
    L'utilisateur n'est pas membre de ces groupes.
    """
    if not user.is_authenticated:
        return (
            Group.objects
            .filter(privacy=Group.PUBLIC, kind=Group.KIND_GROUP)
            .exclude(id__in=exclude_ids)
            .annotate(num_members=Count('memberships'))
            .order_by('-num_members')
            .select_related('creator')[:limit]
        )

    # Catégories de l'utilisateur
    my_cats = set(
        GroupMembership.objects
        .filter(user=user)
        .values_list('group__category', flat=True)
    ) - {'', None}

    qs = (
        Group.objects
        .filter(privacy=Group.PUBLIC, kind=Group.KIND_GROUP)
        .exclude(id__in=exclude_ids)
        .annotate(num_members=Count('memberships'))
        .select_related('creator')
    )

    if my_cats:
        # Prioriser les groupes de même catégorie
        from django.db.models import Case, When, IntegerField
        qs = qs.annotate(
            cat_match=Case(
                When(category__in=list(my_cats), then=1),
                default=0,
                output_field=IntegerField(),
            )
        ).order_by('-cat_match', '-num_members')
    else:
        qs = qs.order_by('-num_members')

    return qs[:limit]


MEDIA_TAB_LIMIT = 60   # vignettes de l'onglet Médias


# ── Vues ──────────────────────────────────────────────────────────────────────

def group_list(request):
    """
    Liste des groupes — accessible à tous (même non connecté).
    Onglets : mes groupes | tous | recommandés | local.
    Filtres : catégorie, recherche texte, région.
    """
    query    = request.GET.get('q', '').strip()
    category = request.GET.get('cat', '').strip()
    tab      = request.GET.get('tab', 'all')   # all | mine | recommended | local

    # Groupes de base (publics ou le tout pour les membres)
    qs = (
        Group.objects.filter(kind=Group.KIND_GROUP)
        .annotate(num_members=Count('memberships'))
        .select_related('creator')
    )

    # Filtres texte & catégorie
    if query:
        qs = qs.filter(Q(name__icontains=query) | Q(description__icontains=query))
    if category:
        qs = qs.filter(category=category)

    # Onglet
    if request.user.is_authenticated:
        my_group_ids = set(
            GroupMembership.objects
            .filter(user=request.user)
            .values_list('group_id', flat=True)
        )
    else:
        my_group_ids = set()
        tab = 'all'  # forcer onglet "tous" si non connecté

    # Région de l'utilisateur (pour onglet "local")
    user_region = ''
    user_region_label = ''
    if request.user.is_authenticated:
        from regions import nearby_q, nearby_label
        near = nearby_q(request.user, 'region', 'creator')
        user_region = near is not None          # onglet local affiché dès qu'un filtre est possible
        user_region_label = nearby_label(request.user)

    if tab == 'mine' and request.user.is_authenticated:
        qs = qs.filter(id__in=my_group_ids)
    elif tab == 'local' and request.user.is_authenticated and user_region:
        # Groupes « près de chez moi » (publics + ses groupes privés locaux)
        qs = qs.filter(near).filter(Q(privacy=Group.PUBLIC) | Q(id__in=my_group_ids))
    elif tab == 'recommended' and request.user.is_authenticated:
        recommended = _get_recommended_groups(request.user, exclude_ids=my_group_ids, limit=30)
        # already a queryset / list with num_members
        return render(request, 'group/group_list.html', {
            'groups':           recommended,
            'my_group_ids':     my_group_ids,
            'query':            query,
            'category':         category,
            'tab':              tab,
            'category_choices': _sorted_categories(),
            'user_region':      user_region,
            'user_region_label': user_region_label,
        })
    else:
        # Onglet "tous" : groupes publics + les groupes privés de l'utilisateur
        if request.user.is_authenticated:
            qs = qs.filter(Q(privacy=Group.PUBLIC) | Q(id__in=my_group_ids))
        else:
            qs = qs.filter(privacy=Group.PUBLIC)

    qs = qs.order_by('-num_members', '-created_at')

    return render(request, 'group/group_list.html', {
        'groups':            qs,
        'my_group_ids':      my_group_ids,
        'query':             query,
        'category':          category,
        'tab':               tab,
        'category_choices':  _sorted_categories(),
        'user_region':       user_region,
        'user_region_label': user_region_label,
    })


@login_required
def group_create(request):
    """Création d'un groupe — le créateur devient admin du groupe."""
    if request.method == 'POST':
        form = GroupForm(request.POST, request.FILES)
        if form.is_valid():
            group = form.save(commit=False)
            group.creator = request.user
            group.save()
            GroupMembership.objects.create(
                user=request.user,
                group=group,
                role=GroupMembership.ADMIN,
            )
            messages.success(request, _("Groupe créé avec succès."))
            return redirect('group:detail', slug=group.slug)
    else:
        form = GroupForm()
    return render(request, 'group/group_form.html', {
        'form': form,
        'is_create': True,
    })


MAX_PAGES = 5   # pages par membre


def page_list(request):
    """Annuaire des pages (artistes, spécialistes, associations…) — ouvert à tous.
    Onglets : toutes | celles que je suis | les miennes. Filtres : catégorie, recherche."""
    query    = request.GET.get('q', '').strip()
    category = request.GET.get('cat', '').strip()
    tab      = request.GET.get('tab', 'all')
    qs = (Group.objects.filter(kind=Group.KIND_PAGE, creator__is_active=True)
          .annotate(num_members=Count('memberships', filter=~Q(memberships__role=GroupMembership.ADMIN)))
          .select_related('creator'))
    if query:
        qs = qs.filter(Q(name__icontains=query) | Q(description__icontains=query))
    if category:
        qs = qs.filter(category=category)
    followed_ids = set()
    if request.user.is_authenticated:
        followed_ids = set(GroupMembership.objects.filter(user=request.user, group__kind=Group.KIND_PAGE)
                           .values_list('group_id', flat=True))
        if tab == 'followed':
            qs = qs.filter(id__in=followed_ids).exclude(creator=request.user)
        elif tab == 'mine':
            qs = qs.filter(creator=request.user)
        else:
            tab = 'all'
    else:
        tab = 'all'
    page = Paginator(qs.order_by('-num_members', '-created_at'), 24).get_page(request.GET.get('page'))
    filters = '&'.join(f'{k}={v}' for k, v in (('tab', tab if tab != 'all' else ''), ('q', query), ('cat', category)) if v)
    return render(request, 'group/page_list.html', {
        'pages': page, 'page_obj': page, 'followed_ids': followed_ids,
        'query': query, 'category': category, 'tab': tab,
        'category_choices': _sorted_categories(), 'filters_qs': filters,
    })


@login_required
def page_create(request):
    """Création d'une page — son créateur en est l'administrateur et le seul à publier."""
    if Group.objects.filter(kind=Group.KIND_PAGE, creator=request.user).count() >= MAX_PAGES:
        messages.error(request, _("Vous avez déjà %(n)s pages : c’est le maximum.") % {'n': MAX_PAGES})
        return redirect('group:page-list')
    if request.method == 'POST':
        form = PageForm(request.POST, request.FILES)
        if form.is_valid():
            page = form.save(commit=False)
            page.creator = request.user
            page.kind = Group.KIND_PAGE
            page.privacy = Group.PUBLIC
            page.save()
            GroupMembership.objects.create(user=request.user, group=page, role=GroupMembership.ADMIN)
            messages.success(request, _("Votre page est en ligne. Publiez votre première œuvre !"))
            return redirect('group:detail', slug=page.slug)
    else:
        form = PageForm()
    return render(request, 'group/group_form.html', {'form': form, 'is_create': True, 'is_page': True})


def group_detail(request, slug):
    """Page de détail d'un groupe : infos, membres, posts, actions."""
    group = get_object_or_404(Group.objects.select_related('creator'), slug=slug)

    # Groupe privé : seuls les membres peuvent voir le détail
    membership = None
    if request.user.is_authenticated:
        membership = GroupMembership.objects.filter(group=group, user=request.user).first()

    is_admin  = membership is not None and membership.role == GroupMembership.ADMIN
    is_mod    = membership is not None and membership.role in (GroupMembership.ADMIN, GroupMembership.MODERATOR)
    is_member = membership is not None

    if group.privacy == Group.PRIVATE and not is_member:
        pending = (request.user.is_authenticated
                   and GroupJoinRequest.objects.filter(group=group, user=request.user).exists())
        return render(request, 'group/group_private.html', {'group': group, 'join_pending': pending})

    # Page : la liste des abonnés n'est visible que par qui la gère
    is_page  = group.is_page
    can_post = group.can_publish(request.user, membership)
    if is_page and not is_admin:
        members = group.memberships.none()
    else:
        members = group.memberships.select_related('user').all()

    # ── Filtre hashtag ────────────────────────────────────────────
    hashtag_filter = request.GET.get('hashtag', '').strip().lstrip('#').lower()

    # ── Annonces épinglées ────────────────────────────────────────
    # visible_posts() : mêmes règles que le fil (comptes bloqués, posts masqués)
    pinned_qs = visible_posts(
        Post.objects.filter(group=group, is_pinned=True).select_related('author', 'group').order_by('-id'),
        request.user,
    )
    if hashtag_filter:
        pinned_qs = pinned_qs.filter(body__icontains=f'#{hashtag_filter}')
    pinned_posts = list(pinned_qs)
    pinned_ids = [p.id for p in pinned_posts]
    if pinned_posts:
        _enrich_posts(pinned_posts, pinned_ids, request.user)

    # ── Posts du groupe (hors épinglés, paginés, 10/page) ────────
    posts_qs = visible_posts(
        Post.objects.filter(group=group, is_pinned=False)
        .select_related('author', 'group')
        .order_by('-id'),
        request.user,
    )
    if hashtag_filter:
        posts_qs = posts_qs.filter(body__icontains=f'#{hashtag_filter}')

    paginator = Paginator(posts_qs, 10)
    page_number = request.GET.get('page', 1)
    posts_page = paginator.get_page(page_number)
    post_ids = [p.id for p in posts_page]
    _enrich_posts(list(posts_page), post_ids, request.user)

    # ── Hashtags tendance ─────────────────────────────────────────
    trending_hashtags = _get_trending_hashtags(group, limit=12)

    # ── Galerie médias ────────────────────────────────────────────
    # Bornée : la galerie chargeait tous les médias du groupe à chaque affichage.
    media_base = (
        PostMedia.objects.filter(post__group=group)
        .select_related('post')
        .order_by('-post__id', 'order')
    )
    media_images = list(media_base.filter(media_type='image')[:MEDIA_TAB_LIMIT])
    media_videos = list(media_base.filter(media_type='video')[:MEDIA_TAB_LIMIT // 5])

    # ── Événements à venir ────────────────────────────────────────
    upcoming_events = group.events.filter(
        event_date__gte=timezone.now()
    ).select_related('organizer').prefetch_related('attendees')[:5]

    # ── Statistiques ──────────────────────────────────────────────
    post_count   = Post.objects.filter(group=group).count()
    member_count = group.memberships.count()
    if is_page:      # abonnés d'une page : sans qui la gère
        member_count = group.memberships.exclude(role=GroupMembership.ADMIN).count()

    return render(request, 'group/group_detail.html', {
        'grid':               program_grid(group) if group.is_media else None,
        'group':              group,
        'membership':         membership,
        'is_member':          is_member,
        'is_admin':           is_admin,
        'is_mod':             is_mod,
        'is_page':            is_page,
        'can_post':           can_post,
        'join_requests':      (group.join_requests.select_related('user') if is_mod else []),
        'members':            members,
        'pinned_posts':       pinned_posts,
        'posts_of_the_page':  posts_page,
        'media_images':       media_images,
        'media_videos':       media_videos,
        'upcoming_events':    upcoming_events,
        'post_count':         post_count,
        'member_count':       member_count,
        'trending_hashtags':  trending_hashtags,
        'hashtag_filter':     hashtag_filter,
        'in_group':           True,
    })


def group_hashtag(request, slug, tag):
    """
    Redirige vers group_detail avec le filtre hashtag actif.
    Peut aussi servir comme vue dédiée si besoin.
    """
    from django.urls import reverse
    from urllib.parse import quote
    return redirect(reverse('group:detail', args=[slug]) + '?hashtag=' + quote(tag.lower()))


@login_required
def group_add_post(request, slug):
    """Créer un post dans un groupe (AJAX ou POST classique)."""
    group = get_object_or_404(Group, slug=slug)
    # Groupe : il faut en être membre. Page : seul qui la gère publie.
    if not group.can_publish(request.user):
        error = (_("Seul le créateur de la page peut y publier.") if group.is_page
                 else _("Vous devez être membre du groupe pour publier."))
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'ok': False, 'error': error}, status=403)
        return HttpResponseForbidden(error)

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        body  = request.POST.get('body', '').strip()
        files = request.FILES.getlist('media_files')

        # Un post est valide s'il a du texte OU des fichiers
        if not title and not body and not files:
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return JsonResponse({'ok': False, 'error': _('Le post ne peut pas être vide.')})
            messages.error(request, _("Le post ne peut pas être vide."))
            return redirect('group:detail', slug=group.slug)

        post = Post.objects.create(
            title=title,
            body=body,
            author=request.user,
            group=group,
        )

        # ── Enregistrer les médias : même chaîne que le fil (compression
        #    WebP, poster et recompression des vidéos) ─────────────────────
        from post.media_utils import store_post_media
        for i, f in enumerate(files):
            try:
                store_post_media(post, f, order=i)
            except Exception as e:
                import logging
                logging.getLogger(__name__).exception("GroupPost: PostMedia FAILED (%s): %s", f.name, e)

        if group.is_page:
            from .notify import notify_page_post
            notify_page_post(group)

        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            from django.template.loader import render_to_string
            _enrich_posts([post], [post.id], request.user)
            membership = GroupMembership.objects.filter(group=group, user=request.user).first()
            html = render_to_string(
                'post/post_cards_fragment.html',
                {'posts_of_the_page': [post], 'request': request, 'in_group': True,
                 'is_mod': bool(membership and membership.is_moderator)},
                request=request,
            )
            return JsonResponse({'ok': True, 'html': html})

        messages.success(request, _("Publié sur la page.") if group.is_page else _("Post publié dans le groupe."))
        return redirect('group:detail', slug=group.slug)

    return redirect('group:detail', slug=group.slug)


@login_required
def group_join(request, slug):
    """Rejoindre un groupe (POST)."""
    group = get_object_or_404(Group, slug=slug)
    if request.method == 'POST':
        if GroupMembership.objects.filter(user=request.user, group=group).exists():
            return redirect('group:detail', slug=group.slug)
        if group.privacy == Group.PRIVATE:
            # Groupe privé : on n'entre que sur validation d'un modérateur.
            _jr, created = GroupJoinRequest.objects.get_or_create(user=request.user, group=group)
            if created:
                messages.success(request, _("Votre demande a été envoyée aux modérateurs du groupe."))
            else:
                messages.info(request, _("Votre demande est déjà en attente."))
            return redirect('group:detail', slug=group.slug)
        GroupMembership.objects.create(user=request.user, group=group, role=GroupMembership.MEMBER)
        messages.success(request, _("Vous suivez cette page : ses publications apparaîtront dans votre fil.")
                         if group.is_page else _("Vous avez rejoint le groupe."))
    return redirect('group:detail', slug=group.slug)


@login_required
def group_join_request_decide(request, slug, request_id):
    """Accepter ou refuser une demande d'adhésion (POST, admin ou modérateur)."""
    group = get_object_or_404(Group, slug=slug)
    if request.method != 'POST':
        return redirect('group:detail', slug=group.slug)
    membership = GroupMembership.objects.filter(group=group, user=request.user).first()
    if not (membership and membership.is_moderator):
        return HttpResponseForbidden("Non autorisé")
    join_request = get_object_or_404(GroupJoinRequest, pk=request_id, group=group)
    if request.POST.get('decision') == 'accept':
        GroupMembership.objects.get_or_create(
            user=join_request.user, group=group,
            defaults={'role': GroupMembership.MEMBER},
        )
        messages.success(request, _("%(name)s a rejoint le groupe.") % {'name': join_request.user.username})
    else:
        messages.info(request, _("Demande de %(name)s refusée.") % {'name': join_request.user.username})
    join_request.delete()
    return redirect('group:detail', slug=group.slug)


@login_required
def group_leave(request, slug):
    """Quitter un groupe (POST). Le créateur ne peut pas quitter."""
    group = get_object_or_404(Group, slug=slug)
    if request.method == 'POST':
        if request.user == group.creator:
            messages.error(request, _("Le créateur ne peut pas quitter son propre groupe."))
        else:
            GroupMembership.objects.filter(user=request.user, group=group).delete()
            messages.success(request, _("Vous ne suivez plus cette page.") if group.is_page
                             else _("Vous avez quitté le groupe."))
        # Depuis une liste (groupes, pages) : on y revient
        from django.utils.http import url_has_allowed_host_and_scheme
        nxt = request.POST.get('next', '')
        if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
            return redirect(nxt)
    return redirect('group:detail', slug=group.slug)


@login_required
@require_POST
def group_pin_post(request, slug, post_id):
    """Épingler / désépingler un post (admin ou modérateur)."""
    group = get_object_or_404(Group, slug=slug)
    membership = GroupMembership.objects.filter(group=group, user=request.user).first()
    is_mod = membership and membership.role in (GroupMembership.ADMIN, GroupMembership.MODERATOR)
    if not is_mod:
        return JsonResponse({'ok': False, 'error': 'Non autorisé'}, status=403)
    post = get_object_or_404(Post, pk=post_id, group=group)
    post.is_pinned = not post.is_pinned
    post.save(update_fields=['is_pinned'])
    return JsonResponse({'ok': True, 'pinned': post.is_pinned})


@login_required
@require_POST
def group_promote_member(request, slug, user_id):
    """Promouvoir un membre en modérateur (admin seulement)."""
    group = get_object_or_404(Group, slug=slug)
    if not GroupMembership.objects.filter(group=group, user=request.user, role=GroupMembership.ADMIN).exists():
        return HttpResponseForbidden()
    from account.models import Account
    target = get_object_or_404(Account, pk=user_id)
    m = get_object_or_404(GroupMembership, group=group, user=target)
    if m.role == GroupMembership.MEMBER:
        m.role = GroupMembership.MODERATOR
        m.save(update_fields=['role'])
        messages.success(request, _("%(name)s est maintenant modérateur.") % {'name': target.username})
    return redirect('group:detail', slug=slug)


@login_required
@require_POST
def group_demote_member(request, slug, user_id):
    """Rétrograder un modérateur en membre (admin seulement)."""
    group = get_object_or_404(Group, slug=slug)
    if not GroupMembership.objects.filter(group=group, user=request.user, role=GroupMembership.ADMIN).exists():
        return HttpResponseForbidden()
    from account.models import Account
    target = get_object_or_404(Account, pk=user_id)
    m = get_object_or_404(GroupMembership, group=group, user=target)
    if m.role == GroupMembership.MODERATOR:
        m.role = GroupMembership.MEMBER
        m.save(update_fields=['role'])
        messages.success(request, _("%(name)s est maintenant membre.") % {'name': target.username})
    return redirect('group:detail', slug=slug)


@login_required
def group_kick_member(request, slug, user_id):
    """Retirer un membre du groupe (admin ou modérateur)."""
    if request.method != 'POST':
        return redirect('group:detail', slug=slug)
    group = get_object_or_404(Group, slug=slug)
    membership = GroupMembership.objects.filter(group=group, user=request.user).first()
    is_mod = membership and membership.role in (GroupMembership.ADMIN, GroupMembership.MODERATOR)
    if not is_mod:
        return JsonResponse({'ok': False, 'error': 'Non autorisé'}, status=403)
    from account.models import Account
    target = get_object_or_404(Account, pk=user_id)
    if target == request.user:
        return JsonResponse({'ok': False, 'error': _('Vous ne pouvez pas vous retirer vous-même.')}, status=400)
    if target == group.creator:
        return JsonResponse({'ok': False, 'error': _('Impossible de retirer le créateur du groupe.')}, status=403)
    # Un modérateur ne peut pas expulser un autre modérateur ni un admin
    target_membership = GroupMembership.objects.filter(group=group, user=target).first()
    if target_membership and target_membership.role in (GroupMembership.ADMIN, GroupMembership.MODERATOR):
        if membership.role != GroupMembership.ADMIN:
            return JsonResponse({'ok': False, 'error': _('Seul un admin peut retirer un modérateur.')}, status=403)
    if target_membership:
        target_membership.delete()
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if is_ajax:
        return JsonResponse({'ok': True, 'username': target.username})
    messages.success(request, _("%(name)s a été retiré du groupe.") % {'name': target.username})
    return redirect('group:detail', slug=slug)


@login_required
def group_event_create(request, slug):
    """Créer un événement dans le groupe (membre)."""
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    group = get_object_or_404(Group, slug=slug)

    # (sur une page, seul qui la gère annonce un événement)
    if not group.can_publish(request.user):
        if is_ajax:
            return JsonResponse({'ok': False, 'error': _('Vous devez être membre du groupe.')}, status=403)
        return HttpResponseForbidden()

    if request.method != 'POST':
        if is_ajax:
            return JsonResponse({'ok': False, 'error': 'Méthode non autorisée.'}, status=405)
        return redirect('group:detail', slug=slug)

    title       = request.POST.get('title', '').strip()
    description = request.POST.get('description', '').strip()
    location    = request.POST.get('location', '').strip()
    event_date  = request.POST.get('event_date', '').strip()

    if not title:
        if is_ajax:
            return JsonResponse({'ok': False, 'error': _('Le titre est obligatoire.')})
        messages.error(request, _("Le titre est obligatoire."))
        return redirect('group:detail', slug=slug)

    if not event_date:
        if is_ajax:
            return JsonResponse({'ok': False, 'error': _('La date est obligatoire.')})
        messages.error(request, _("La date est obligatoire."))
        return redirect('group:detail', slug=slug)

    # parse_datetime accepte "2026-06-11T14:30" (format datetime-local HTML)
    from django.utils.dateparse import parse_datetime
    dt = parse_datetime(event_date)
    if dt is None:
        # Essayer en ajoutant ":00" si les secondes manquent
        try:
            from datetime import datetime
            dt = datetime.fromisoformat(event_date)
        except ValueError:
            dt = None

    if dt is None:
        if is_ajax:
            return JsonResponse({'ok': False, 'error': _('Format de date invalide.')})
        messages.error(request, _("Format de date invalide."))
        return redirect('group:detail', slug=slug)

    try:
        GroupEvent.objects.create(
            group=group, organizer=request.user,
            title=title, description=description,
            location=location, event_date=dt,
        )
    except Exception as e:
        import logging
        logging.getLogger(__name__).exception("GroupEvent create failed: %s", e)
        if is_ajax:
            return JsonResponse({'ok': False, 'error': _('Une erreur est survenue')})
        messages.error(request, _("Erreur lors de la création de l'événement."))
        return redirect('group:detail', slug=slug)

    if is_ajax:
        return JsonResponse({'ok': True, 'message': _('Événement créé.')})
    messages.success(request, _("Événement créé."))
    return redirect('group:detail', slug=slug)


@login_required
def group_invite_search(request, slug):
    """Recherche AJAX d'utilisateurs à inviter dans le groupe."""
    group = get_object_or_404(Group, slug=slug)
    membership = GroupMembership.objects.filter(group=group, user=request.user).first()
    is_mod = membership and membership.role in (GroupMembership.ADMIN, GroupMembership.MODERATOR)
    if not is_mod:
        return JsonResponse({'ok': False, 'error': 'Non autorisé'}, status=403)

    query = request.GET.get('q', '').strip()
    if len(query) < 2:
        return JsonResponse({'users': []})

    from account.models import Account
    # Exclure les membres déjà dans le groupe
    already_ids = set(GroupMembership.objects.filter(group=group).values_list('user_id', flat=True))
    users = (
        # Par nom d'utilisateur uniquement : chercher aussi dans l'e-mail
        # permettait de deviner l'adresse d'un membre par fragments.
        Account.objects.filter(username__icontains=query, is_active=True)
        .exclude(pk__in=already_ids).exclude(pola_mode=Account.POLA_ONLY)[:10]
    )
    data = []
    for u in users:
        avatar = None
        try:
            avatar = u.profile_image.url if u.profile_image else None
        except Exception:
            pass
        data.append({'id': u.id, 'username': u.username, 'avatar': avatar})
    return JsonResponse({'ok': True, 'users': data})


@login_required
def group_invite_member(request, slug):
    """Ajouter directement un utilisateur au groupe (admin/mod)."""
    group = get_object_or_404(Group, slug=slug)
    membership = GroupMembership.objects.filter(group=group, user=request.user).first()
    is_mod = membership and membership.role in (GroupMembership.ADMIN, GroupMembership.MODERATOR)
    # On ne s'abonne à une page que de soi-même : personne n'y est ajouté d'office.
    if not is_mod or group.is_page:
        return JsonResponse({'ok': False, 'error': 'Non autorisé'}, status=403)

    if request.method == 'POST':
        user_id = request.POST.get('user_id')
        from account.models import Account
        try:
            target = Account.objects.get(pk=user_id)
        except (Account.DoesNotExist, ValueError):
            return JsonResponse({'ok': False, 'error': 'Utilisateur introuvable'})
        if not target.visible_to(request.user):
            return JsonResponse({'ok': False, 'error': 'Utilisateur introuvable'})

        _m, created = GroupMembership.objects.get_or_create(
            user=target, group=group,
            defaults={'role': GroupMembership.MEMBER},
        )
        GroupJoinRequest.objects.filter(user=target, group=group).delete()
        return JsonResponse({
            'ok': True,
            'created': created,
            'username': target.username,
            'message': (_("%(name)s a été ajouté au groupe.") if created else _("%(name)s est déjà membre.")) % {'name': target.username},
        })
    return JsonResponse({'ok': False, 'error': 'Méthode non autorisée'}, status=405)


@login_required
@require_POST
def group_event_attend(request, slug, event_id):
    """Participer / annuler participation à un événement (membres, POST)."""
    group = get_object_or_404(Group, slug=slug)
    if not GroupMembership.objects.filter(group=group, user=request.user).exists():
        return JsonResponse({'ok': False, 'error': _('Vous devez être membre du groupe.')}, status=403)
    event = get_object_or_404(GroupEvent, pk=event_id, group=group)
    if request.user in event.attendees.all():
        event.attendees.remove(request.user)
        attending = False
    else:
        event.attendees.add(request.user)
        attending = True
    return JsonResponse({'ok': True, 'attending': attending, 'count': event.attendees.count()})


@login_required
def group_edit(request, slug):
    """Édition d'un groupe — réservée au créateur ou à un admin du groupe."""
    group = get_object_or_404(Group, slug=slug)
    membership = GroupMembership.objects.filter(group=group, user=request.user).first()
    is_admin = membership is not None and membership.role == GroupMembership.ADMIN
    if not (request.user == group.creator or is_admin):
        return HttpResponseForbidden("Action non autorisée.")

    Form = PageForm if group.is_page else GroupForm
    if request.method == 'POST':
        form = Form(request.POST, request.FILES, instance=group)
        if form.is_valid():
            form.save()
            messages.success(request, _("Page mise à jour.") if group.is_page else _("Groupe mis à jour."))
            return redirect('group:detail', slug=group.slug)
    else:
        form = Form(instance=group)
    return render(request, 'group/group_form.html', {
        'form': form,
        'is_create': False,
        'group': group,
        'is_page': group.is_page,
    })


@login_required
def group_delete(request, slug):
    """Suppression d'un groupe — réservée au créateur."""
    group = get_object_or_404(Group, slug=slug)
    if request.user != group.creator:
        return HttpResponseForbidden("Seul le créateur peut supprimer le groupe.")
    if request.method == 'POST':
        was_page = group.is_page
        group.delete()
        messages.success(request, _("Page supprimée.") if was_page else _("Groupe supprimé."))
        return redirect('group:page-list' if was_page else 'group:list')
    return render(request, 'group/group_confirm_delete.html', {'group': group})


def event_agenda(request):
    """Agenda : les événements à venir des groupes et pages publics, et de ceux dont on est
    membre. Onglets : tous | ceux auxquels je participe."""
    from django.utils import timezone
    tab = request.GET.get('tab', 'all')
    mine = set()
    visible = Q(group__privacy=Group.PUBLIC)
    if request.user.is_authenticated:
        mine = set(GroupMembership.objects.filter(user=request.user).values_list('group_id', flat=True))
        visible |= Q(group_id__in=mine)
    qs = (GroupEvent.objects.filter(visible, event_date__gte=timezone.now() - timezone.timedelta(hours=3),
                                    group__creator__is_active=True)
          .select_related('group').annotate(going=Count('attendees', distinct=True)).order_by('event_date'))
    attending = set()
    if request.user.is_authenticated:
        attending = set(request.user.attending_events.values_list('id', flat=True))
        if tab == 'mine':
            qs = qs.filter(id__in=attending)
        else:
            tab = 'all'
    else:
        tab = 'all'
    page = Paginator(qs, 30).get_page(request.GET.get('page'))
    for ev in page:
        ev.is_going = ev.id in attending
        ev.can_attend = ev.group_id in mine
    return render(request, 'group/event_agenda.html', {'page_obj': page, 'tab': tab})


# ── Grille des programmes d'une chaîne (page « Télévision & Radio ») ─────────
def _parse_clock(value):
    import datetime
    try:
        return datetime.datetime.strptime((value or '').strip()[:5], '%H:%M').time()
    except ValueError:
        return None


@login_required
def page_programs(request, slug):
    """Gérer la grille hebdomadaire : ajouter une émission (sur un ou plusieurs jours), la
    corriger, la retirer. Réservé à qui gère la page."""
    group = get_object_or_404(Group, slug=slug)
    if not group.is_media or not group.can_publish(request.user):
        return HttpResponseForbidden()
    if not group.tz:          # les heures saisies sont celles de l'endroit où se trouve la chaîne
        from ZOOT.middleware import TZ_COOKIE, tz_from_cookie
        zone = tz_from_cookie(request.COOKIES.get(TZ_COOKIE))
        if zone is not None:
            group.tz = zone.key
            group.save(update_fields=['tz'])
    here = redirect('group:programs', slug=group.slug)

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'delete':
            PageProgram.objects.filter(group=group, pk=request.POST.get('id') or 0).delete()
            return here
        if action == 'clear_day':
            PageProgram.objects.filter(group=group, weekday=request.POST.get('weekday') or -1).delete()
            return here
        if action == 'tz':
            from ZOOT.middleware import tz_from_cookie
            zone = tz_from_cookie(request.POST.get('tz'))
            if zone is not None:
                group.tz = zone.key
                group.save(update_fields=['tz'])
            return here
        title = request.POST.get('title', '').strip()[:120]
        start = _parse_clock(request.POST.get('start'))
        end = _parse_clock(request.POST.get('end'))
        days = sorted({int(d) for d in request.POST.getlist('days') if d.isdigit() and int(d) < 7})
        description = request.POST.get('description', '').strip()[:300]
        if not title or start is None or not days:
            messages.error(request, _("Indiquez le nom de l'émission, son heure de début et au moins un jour."))
            return here
        edited = PageProgram.objects.filter(group=group, pk=request.POST.get('id') or 0).first()
        if edited is not None:
            edited.title, edited.start, edited.end, edited.description = title, start, end, description
            edited.weekday = days[0]
            edited.save()
            days = days[1:]
        if group.programs.count() + len(days) > PageProgram.MAX_PER_PAGE:
            messages.error(request, _("La grille est pleine : retirez des émissions avant d'en ajouter."))
            return here
        PageProgram.objects.bulk_create([
            PageProgram(group=group, weekday=day, start=start, end=end, title=title, description=description)
            for day in days])
        messages.success(request, _("Grille mise à jour."))
        return here

    editing = PageProgram.objects.filter(group=group, pk=request.GET.get('edit') or 0).first()
    return render(request, 'group/page_programs.html', {
        'group': group, 'grid': program_grid(group), 'editing': editing, 'days': PageProgram.DAYS,
        'zone': group.zone.key,
    })
