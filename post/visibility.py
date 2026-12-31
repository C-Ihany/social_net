"""
Filtrage de visibilité des posts.

Deux fuites étaient présentes partout où une liste de posts était construite
(profil, recherche, hashtags, onglet région) :

  1. les brouillons et posts programmés non échus (status draft/scheduled)
     apparaissaient aux autres utilisateurs ;
  2. les posts publiés dans un groupe **privé** étaient visibles hors du
     groupe, alors que la page du groupe elle-même est bien protégée.

S'y ajoute le réglage choisi par l'auteur pour chaque publication personnelle
(`Post.audience`) : tout le monde, ses amis, ou lui seul.

`visible_posts()` centralise la règle pour qu'elle ne puisse plus être
oubliée dans une nouvelle vue.
"""
from django.db.models import Q
from django.utils import timezone


def audience_q(viewer):
    """Réglage « Visible par » d'une publication personnelle : public, amis, moi seul.

    Les publications de groupe et de page suivent les règles de leur groupe : le
    réglage n'y est pas proposé et n'est pas lu ici.
    """
    from .models import Post
    q = Q(group__isnull=False) | Q(audience=Post.AUDIENCE_PUBLIC)
    if getattr(viewer, 'is_authenticated', False):
        from friend.models import FriendList
        friend_ids = FriendList.friends.through.objects.filter(
            friendlist__user=viewer).values('account_id')
        q |= Q(author=viewer) | Q(audience=Post.AUDIENCE_FRIENDS, author_id__in=friend_ids)
    return q


def visible_posts(qs, viewer, author=None):
    """Restreint `qs` aux posts que `viewer` a le droit de voir.

    Args:
        qs:     QuerySet de Post.
        viewer: request.user (peut être anonyme).
        author: si fourni et égal à `viewer`, celui-ci voit tous ses propres
                posts (brouillons compris) — utile sur son propre profil.
    """
    if author is not None and getattr(viewer, 'is_authenticated', False) and viewer == author:
        return qs

    now = timezone.now()
    qs = qs.filter(Q(status='published') | Q(status='scheduled', scheduled_at__lte=now))

    # Publications retirées d'office : signalées par plusieurs membres et pas
    # encore examinées par un modérateur (voir post/moderation.py).
    from .models import Post
    from .moderation import hidden_reported_ids
    qs = qs.exclude(id__in=hidden_reported_ids(Post))
    qs = qs.filter(audience_q(viewer))

    from group.models import Group, GroupMembership

    public_or_none = Q(group__isnull=True) | ~Q(group__privacy=Group.PRIVATE)
    if getattr(viewer, 'is_authenticated', False):
        member_group_ids = GroupMembership.objects.filter(user=viewer).values('group_id')
        # L'auteur voit toujours ses propres posts publiés, même en groupe privé.
        qs = qs.filter(public_or_none | Q(group_id__in=member_group_ids) | Q(author=viewer))
        # Blocage : ni les posts des comptes bloqués, ni ceux des comptes qui m'ont bloqué
        from account.models import UserBlock
        hidden = UserBlock.hidden_user_ids(viewer)
        if hidden:
            qs = qs.exclude(author_id__in=hidden)
        # Posts masqués individuellement (menu ⋯ → Masquer)
        from .models import PostHide
        qs = qs.exclude(id__in=PostHide.objects.filter(user=viewer).values('post_id'))
    else:
        qs = qs.filter(public_or_none)

    return qs


def unsealed(qs):
    """Écarte les capsules temporelles encore scellées (reveal_date dans le futur).

    À utiliser partout où le **corps** d'un post est lu ou cherché en dehors de
    sa carte (recherche, hashtags, tendances) : la carte sait afficher l'état
    « scellé », pas ces listes.
    """
    return qs.exclude(reveal_date__gt=timezone.now())


def get_visible_post_or_404(viewer, pk, qs=None):
    """Récupère un post par sa clé, ou 404 si `viewer` n'a pas le droit de le voir.

    Les vues de détail et les actions (like, commentaire, repost, favori…)
    passent par ici : sans cela, un brouillon ou un post de groupe privé
    restait accessible en devinant son ID. L'auteur voit toujours son post.
    """
    from django.http import Http404
    from .models import Post

    if qs is None:
        qs = Post.objects.all()
    # Identifiant absent ou non numérique (« abc ») : 404, pas une erreur 500.
    try:
        pk = int(pk)
    except (TypeError, ValueError):
        raise Http404("Post introuvable.")
    qs = qs.filter(pk=pk)
    if getattr(viewer, 'is_authenticated', False):
        own = qs.filter(author=viewer).first()
        if own is not None:
            return own
    post = visible_posts(qs, viewer).first()
    if post is None:
        raise Http404("Post introuvable.")
    return post


def can_manage_post(user, post):
    """Qui peut modifier ou supprimer un post : son auteur seulement, y compris
    pour un post de page ou de groupe (choix du propriétaire, 2026-12-30)."""
    return bool(getattr(user, 'is_authenticated', False)) and post.author_id == user.pk
