"""Chargement groupé et borné des commentaires d'une page de posts."""
from django.db.models import Count, Exists, OuterRef, Subquery, Value, BooleanField, IntegerField
from django.db.models.functions import Coalesce


def with_like_info(qs, viewer=None):
    """Annote un QuerySet de Comment avec `like_count` et `liked_by_me`.

    Deux sous-requêtes dans la requête de chargement elle-même : aucun aller-
    retour supplémentaire par commentaire (pas de N+1) dans le fil, la page
    d'un post, un groupe ou la feuille de commentaires du fil vidéo.
    """
    from .models import CommentLike
    # Sous-requête corrélée plutôt que JOIN + GROUP BY sur toutes les colonnes.
    per_comment = (CommentLike.objects.filter(comment_id=OuterRef('pk')).order_by()
                   .values('comment_id').annotate(n=Count('id')).values('n'))
    qs = qs.annotate(like_count=Coalesce(Subquery(per_comment, output_field=IntegerField()), 0))
    if viewer is not None and getattr(viewer, 'is_authenticated', False):
        mine = CommentLike.objects.filter(comment_id=OuterRef('pk'), user=viewer)
        return qs.annotate(liked_by_me=Exists(mine))
    return qs.annotate(liked_by_me=Value(False, output_field=BooleanField()))


def comment_like_payload(comment):
    """Champs « j'aime » d'un commentaire pour les réponses JSON."""
    return {
        "like_count": getattr(comment, 'like_count', 0) or 0,
        "liked":      bool(getattr(comment, 'liked_by_me', False)),
    }


def load_comments_grouped(post_ids, cap=150, viewer=None):
    """Retourne (top_by_post, totals).

    Les `cap` commentaires les plus récents de la page (toutes publications
    confondues) sont chargés en une requête, puis groupés : un post viral à
    plusieurs milliers de commentaires n'alourdit plus chaque affichage du
    fil ou du profil. `totals` donne le vrai nombre par post (COUNT groupé).
    Les réponses dont le parent n'est pas dans la fenêtre sont ignorées.
    """
    from .models import Comment
    post_ids = list(post_ids)
    if not post_ids:
        return {}, {}
    from .moderation import hidden_reported_ids
    base = Comment.objects.filter(post_id__in=post_ids).exclude(id__in=hidden_reported_ids(Comment))
    if viewer is not None:
        from account.models import UserBlock
        hidden = UserBlock.hidden_user_ids(viewer)
        if hidden:
            base = base.exclude(author_id__in=hidden)
    totals = dict(
        base.values_list('post_id').annotate(n=Count('id')).values_list('post_id', 'n')
    )
    newest = list(
        with_like_info(base, viewer).select_related('author').order_by('-created_at', '-id')[:cap]
    )
    newest.reverse()                     # ordre chronologique pour l'affichage
    top_by_post, replies_map = {}, {}
    for c in newest:
        if c.parent_id is None:
            top_by_post.setdefault(c.post_id, []).append(c)
        else:
            replies_map.setdefault(c.parent_id, []).append(c)
    for comments in top_by_post.values():
        for c in comments:
            c.reply_list = replies_map.get(c.id, [])
    return top_by_post, totals
