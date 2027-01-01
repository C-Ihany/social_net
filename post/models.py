from django.db import models
from django.conf import settings
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType

from account.models import Account


# ── Continent / Country ───────────────────────────────────────────────────────
class Continent(models.Model):
    class Meta:
        verbose_name = 'Continent'
        verbose_name_plural = 'Continents'

    name = models.CharField(max_length=100)

    def __str__(self):
        return self.name


class Country(models.Model):
    class Meta:
        verbose_name = 'Pays'
        verbose_name_plural = 'Pays'

    name      = models.CharField(max_length=100)
    continent = models.ForeignKey(Continent, on_delete=models.SET_NULL, null=True, blank=True)

    def __str__(self):
        return self.name


# ── Tag ───────────────────────────────────────────────────────────────────────
class Tag(models.Model):
    label = models.CharField(max_length=64, unique=True)

    def __str__(self):
        return self.label


# ── Post ──────────────────────────────────────────────────────────────────────
class Post(models.Model):
    CATEGORY_CHOICES = [
        ('Category',      'Category'),
        ('Politics',      'Politics'),
        ('Sport',         'Sport'),
        ('Science',       'Science'),
        ('Tech',          'Tech'),
        ('Entertainment', 'Entertainment'),
        ('Travel',        'Travel'),
        ('Education',     'Education'),
        ('Humour',        'Humour'),
        ('Other',         'Other'),
    ]

    VIDEO_EXTS = {'mp4', 'webm', 'ogg', 'mov', 'mkv', 'avi', 'm4v', '3gp'}

    # ── Type de post ──────────────────────────────────────────────────────────
    DEFAULT = 'default'
    KABARY  = 'kabary'
    VINTANA = 'vintana'
    TYPE_CHOICES = [
        (DEFAULT, 'Post standard'),
        (KABARY,  'Discours'),
        (VINTANA, 'Capsule temporelle'),
    ]

    title        = models.CharField(max_length=255, blank=True, default='')
    header_image = models.ImageField(blank=True, null=True, upload_to='header_images')
    body         = models.TextField(blank=True, null=True)
    snippet      = models.CharField(max_length=255, blank=True, default='click the link above.')
    post_date    = models.DateField(auto_now_add=True)
    # Horodatage complet : post_date (DateField) ne permettait ni « il y a 5 min »
    # ni un ordre fiable dans la même journée. Rempli pour l'historique par la
    # migration 0025 (minuit du post_date).
    created_at   = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    category     = models.CharField(max_length=255, blank=True, null=True, default='Category')
    file         = models.FileField(upload_to='files/', blank=True, null=True)
    video        = models.FileField(upload_to='videos/', blank=True, null=True)
    author       = models.ForeignKey(Account, on_delete=models.CASCADE)
    likes        = models.ManyToManyField(Account, blank=True, related_name='like_number')
    tags         = models.ManyToManyField(Tag, blank=True)
    group        = models.ForeignKey(
        'group.Group', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='posts'
    )
    is_pinned    = models.BooleanField(default=False, verbose_name='Épinglé')
    post_type    = models.CharField(
        max_length=10, choices=TYPE_CHOICES, default=DEFAULT,
        verbose_name='Type de post'
    )
    reveal_date  = models.DateTimeField(
        null=True, blank=True,
        verbose_name='Date de révélation',
        help_text='Pour les capsules temporelles : date à laquelle le contenu devient visible.',
    )
    region = models.CharField(
        max_length=30, blank=True, default='',
        verbose_name='Région',
        help_text='Pays ou région du post (auto-remplie depuis le profil de l\'auteur)',
        db_index=True,
    )
    lieu = models.ForeignKey(
        'tourisme.LieuTouristique',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='posts',
        verbose_name='Lieu touristique lié',
    )

    # ── Produit lié : achat direct depuis le post / la vidéo ─────────────────
    annonce = models.ForeignKey(
        'bazar.Annonce',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='posts',
        verbose_name='Annonce Bazar liée',
    )
    menu_item = models.ForeignKey(
        'resto.MenuItem',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='posts',
        verbose_name='Plat Resto lié',
    )
    shop_product = models.ForeignKey(
        'boutique.Product',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='posts',
        verbose_name='Article de boutique lié',
    )

    # ── Statut & publication programmée ──────────────────────────────────────
    STATUS_PUBLISHED = 'published'
    STATUS_DRAFT     = 'draft'
    STATUS_SCHEDULED = 'scheduled'
    STATUS_CHOICES_POST = [
        (STATUS_PUBLISHED, 'Publié'),
        (STATUS_DRAFT,     'Brouillon'),
        (STATUS_SCHEDULED, 'Programmé'),
    ]
    status       = models.CharField(
        max_length=10, choices=STATUS_CHOICES_POST,
        default=STATUS_PUBLISHED, db_index=True,
        verbose_name='Statut',
    )
    scheduled_at = models.DateTimeField(
        null=True, blank=True,
        verbose_name='Date de publication programmée',
        help_text='Laissez vide pour publier immédiatement.',
    )

    edited_at    = models.DateTimeField(null=True, blank=True, verbose_name='Modifié le')
    # Sondage : les réponses proposées sont dans PollOption (évite une requête par carte sans sondage)
    has_poll     = models.BooleanField(default=False, verbose_name='Avec sondage')

    # Nombre de membres différents qui ont vu la publication (détail dans PostView) ;
    # tenu à jour ici pour que la carte l'affiche sans requête de plus.
    view_count   = models.PositiveIntegerField(default=0, verbose_name='Vues')

    # ── Qui peut voir la publication (hors groupe ou page : là, ce sont leurs règles) ──
    AUDIENCE_PUBLIC  = 'public'
    AUDIENCE_FRIENDS = 'friends'
    AUDIENCE_PRIVATE = 'private'
    AUDIENCE_CHOICES = [
        (AUDIENCE_PUBLIC,  _('Public')),
        (AUDIENCE_FRIENDS, _('Amis')),
        (AUDIENCE_PRIVATE, _('Moi uniquement')),
    ]
    AUDIENCE_ICONS = {AUDIENCE_PUBLIC: 'public', AUDIENCE_FRIENDS: 'group', AUDIENCE_PRIVATE: 'lock'}
    audience     = models.CharField(
        max_length=8, choices=AUDIENCE_CHOICES, default=AUDIENCE_PUBLIC, db_index=True,
        verbose_name='Visible par',
    )

    @property
    def shown_audience(self):
        """Le réglage à afficher sur la carte : rien pour une publication de groupe ou de page."""
        return '' if self.group_id else self.audience

    @property
    def audience_icon(self):
        return self.AUDIENCE_ICONS.get(self.audience, 'public')

    @property
    def is_shareable(self):
        """Partager ou republier n'a de sens que pour une publication ouverte à tous."""
        return bool(self.group_id) or self.audience == self.AUDIENCE_PUBLIC

    @property
    def is_locked(self):
        """Retourne True si c'est une capsule temporelle non encore révélée."""
        if self.post_type != Post.VINTANA:
            return False
        if self.reveal_date is None:
            return False
        from django.utils import timezone
        return timezone.now() < self.reveal_date

    def is_video(self):
        if self.header_image and self.header_image.name:
            ext = self.header_image.name.rsplit('.', 1)[-1].lower()
            return ext in self.VIDEO_EXTS
        return False

    def total_likes(self):
        return self.likes.count()

    @property
    def header_image_url(self):
        """Returns the header image URL (served by R2), or None."""
        if not self.header_image or not self.header_image.name:
            return None
        try:
            from django.core.files.storage import FileSystemStorage
            if isinstance(self.header_image.storage, FileSystemStorage):
                import os
                try:
                    if not os.path.exists(self.header_image.storage.path(self.header_image.name)):
                        return None
                except Exception:
                    return None
            return self.header_image.url
        except Exception:
            return None

    @property
    def shown_title(self):
        """Le titre à afficher : rien quand il ne fait que répéter le début du texte
        (anciennes publications de groupe, dont le titre était rempli automatiquement)."""
        title = (self.title or '').strip()
        if title and (self.body or '').strip().startswith(title):
            return ''
        return title

    def __str__(self):
        return self.title + ' posted by ' + str(self.author)

    @property
    def get_cname(self):
        return "Post"

    def get_absolute_url(self):
        return reverse('post:post-detail', args=[self.pk])

    class Meta:
        verbose_name = 'Publication'
        verbose_name_plural = 'Publications'
        indexes = [
            # Profil et fil : posts d'un auteur / d'une région, du plus récent au plus ancien
            models.Index(fields=['author', '-id'], name='post_author_recent_idx'),
            models.Index(fields=['region', '-id'], name='post_region_recent_idx'),
        ]


# ── Comment ───────────────────────────────────────────────────────────────────
class Comment(models.Model):
    post       = models.ForeignKey(Post, on_delete=models.CASCADE, related_name='comments')
    author     = models.ForeignKey(Account, on_delete=models.CASCADE)
    body       = models.TextField(max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True)
    parent     = models.ForeignKey(
        'self', on_delete=models.CASCADE, null=True, blank=True,
        related_name='replies'
    )

    class Meta:
        verbose_name = 'Commentaire'
        verbose_name_plural = 'Commentaires'
        ordering = ['created_at']
        indexes = [models.Index(fields=['post', 'created_at'], name='comment_post_created_idx')]

    def __str__(self):
        return f"{self.author} → {self.post} : {self.body[:40]}"


# ── CommentLike ───────────────────────────────────────────────────────────────
class CommentLike(models.Model):
    """« J'aime » posé sur un commentaire ou une réponse (un seul par membre)."""
    comment    = models.ForeignKey(Comment, on_delete=models.CASCADE, related_name='likes')
    user       = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='comment_likes')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['comment', 'user'], name='commentlike_unique_comment_user'),
        ]

    def __str__(self):
        return f"{self.user} aime le commentaire {self.comment_id}"


# ── Reaction ──────────────────────────────────────────────────────────────────
class Reaction(models.Model):
    REACTION_CHOICES = [
        ('like',  '👍'),
        ('heart', '❤️'),
        ('laugh', '😂'),
        ('wow',   '😮'),
        ('sad',   '😢'),
    ]
    post          = models.ForeignKey(Post, on_delete=models.CASCADE, related_name='reactions')
    user          = models.ForeignKey(Account, on_delete=models.CASCADE)
    reaction_type = models.CharField(max_length=10, choices=REACTION_CHOICES)
    created_at    = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('post', 'user')

    def __str__(self):
        return f"{self.user} {self.reaction_type} → {self.post}"


# ── PostMedia ─────────────────────────────────────────────────────────────────
class PostMedia(models.Model):
    """Fichiers multiples attachés à un post (images + vidéos mélangés)."""
    IMAGE = 'image'
    VIDEO = 'video'
    TYPE_CHOICES = [(IMAGE, 'Image'), (VIDEO, 'Vidéo')]

    VIDEO_EXTS = {'mp4', 'webm', 'ogg', 'mov', 'mkv', 'avi', 'm4v', '3gp'}

    post       = models.ForeignKey(Post, on_delete=models.CASCADE, related_name='media_files')
    file       = models.FileField(upload_to='post_media/')
    media_type = models.CharField(max_length=10, choices=TYPE_CHOICES, default=IMAGE)
    order      = models.PositiveIntegerField(default=0)
    # Image d'aperçu d'une vidéo (extraite par ffmpeg en tâche de fond) :
    # affichée avant la lecture dans le fil vidéo, évite de télécharger la vidéo.
    poster     = models.ImageField(upload_to='post_media/posters/', blank=True, null=True)

    class Meta:
        verbose_name = 'Média de publication'
        verbose_name_plural = 'Médias de publication'
        ordering = ['order']

    @property
    def url(self):
        """Retourne l'URL du média (servi par R2)."""
        if not self.file or not self.file.name:
            return None
        try:
            from django.core.files.storage import FileSystemStorage
            if isinstance(self.file.storage, FileSystemStorage):
                import os
                try:
                    if not os.path.exists(self.file.storage.path(self.file.name)):
                        return None
                except Exception:
                    return None
            return self.file.url
        except Exception:
            return None

    @property
    def is_video(self):
        return self.media_type == self.VIDEO

    def __str__(self):
        return f"{self.media_type} #{self.order} → {self.post}"


# ── Abonnements ───────────────────────────────────────────────────────────────
class Follow(models.Model):
    """`follower` suit `followed` : il voit ses publications dans son fil, sans
    demande ni accord, et sans que l'autre le suive en retour (≠ amitié)."""
    followed = models.ForeignKey(Account, on_delete=models.CASCADE,
                                 related_name='follower_links', verbose_name='membre suivi')
    follower = models.ForeignKey(Account, on_delete=models.CASCADE,
                                 related_name='following_links', verbose_name='abonné')
    created  = models.DateTimeField('depuis le', default=timezone.now)

    class Meta:
        verbose_name = 'Abonnement'
        verbose_name_plural = 'Abonnements'
        constraints = [models.UniqueConstraint(fields=['follower', 'followed'], name='follow_unique_pair')]
        indexes = [models.Index(fields=['followed', '-id'], name='follow_followed_idx')]

    def __str__(self):
        return f"{self.follower} suit {self.followed}"

    @property
    def get_cname(self):
        return 'Follow'

    @classmethod
    def followed_ids(cls, user):
        """Identifiants des membres que `user` suit."""
        return set(cls.objects.filter(follower=user).values_list('followed_id', flat=True))


# ── Hashtag ───────────────────────────────────────────────────────────────────
class Hashtag(models.Model):
    tag   = models.CharField(max_length=64, unique=True)
    count = models.PositiveIntegerField(default=0)

    def __str__(self):
        return self.tag

    class Meta:
        verbose_name = 'Hashtag'
        verbose_name_plural = 'Hashtags'
        ordering = ['-count']


# ── Vues ─────────────────────────────────────────────────────────────────────
class PostView(models.Model):
    """Une vue par membre et par publication, comme pour les stories."""
    post      = models.ForeignKey(Post, on_delete=models.CASCADE, related_name='views')
    viewer    = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='post_views')
    viewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('post', 'viewer')
        verbose_name = 'Vue de publication'
        verbose_name_plural = 'Vues de publications'

    def __str__(self):
        return f"{self.viewer} → post#{self.post_id}"


def record_views(user, post_ids):
    """Compte une vue de `user` sur chacune de ces publications, une seule fois.

    Ne compte ni ses propres publications, ni celles qu'il n'a pas le droit de voir.
    Renvoie {id: nombre de vues} pour les publications nouvellement vues.
    """
    from django.db.models import F
    from .visibility import visible_posts
    ids = set(visible_posts(Post.objects.filter(id__in=list(post_ids)[:60]), user)
              .exclude(author=user).values_list('id', flat=True))
    ids -= set(PostView.objects.filter(viewer=user, post_id__in=ids).values_list('post_id', flat=True))
    new = []
    for pid in ids:
        _obj, created = PostView.objects.get_or_create(post_id=pid, viewer=user)
        if created:
            new.append(pid)
    if new:
        Post.objects.filter(id__in=new).update(view_count=F('view_count') + 1)
    return dict(Post.objects.filter(id__in=new).values_list('id', 'view_count'))


# ── Repost ────────────────────────────────────────────────────────────────────
class Repost(models.Model):
    """Republication d'un post par un utilisateur (comme un retweet)."""
    user       = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='reposts')
    post       = models.ForeignKey(Post, on_delete=models.CASCADE, related_name='reposts')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'post')
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user} reposted {self.post}"


# ── Signalement de contenu ────────────────────────────────────────────────────
class Report(models.Model):
    """Signalement générique (post, annonce, profil, etc.)"""

    REASON_SPAM     = 'spam'
    REASON_HATE     = 'hate'
    REASON_VIOLENCE = 'violence'
    REASON_NUDITY   = 'nudity'
    REASON_FALSE    = 'false'
    REASON_OTHER    = 'other'
    REASON_CHOICES = [
        (REASON_SPAM,     'Spam / publicité abusive'),
        (REASON_HATE,     'Discours haineux / harcelement'),
        (REASON_VIOLENCE, 'Violence / contenu choquant'),
        (REASON_NUDITY,   'Nudité / contenu adulte'),
        (REASON_FALSE,    'Fausse information'),
        (REASON_OTHER,    'Autre'),
    ]

    STATUS_PENDING   = 'pending'
    STATUS_REVIEWED  = 'reviewed'
    STATUS_DISMISSED = 'dismissed'
    STATUS_CHOICES = [
        (STATUS_PENDING,   'En attente'),
        (STATUS_REVIEWED,  'Traité'),
        (STATUS_DISMISSED, 'Rejeté'),
    ]

    reporter     = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reports_sent',
        verbose_name='Signalé par',
    )
    content_type  = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id     = models.PositiveIntegerField()
    content_object = GenericForeignKey('content_type', 'object_id')

    reason   = models.CharField(max_length=20, choices=REASON_CHOICES, verbose_name='Raison')
    comment  = models.TextField(blank=True, verbose_name='Commentaire')
    status   = models.CharField(
        max_length=20, choices=STATUS_CHOICES,
        default=STATUS_PENDING, verbose_name='Statut',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Signalé le')
    reviewed_at = models.DateTimeField(null=True, blank=True, verbose_name='Traité le')

    class Meta:
        ordering = ['-created_at']
        unique_together = ('reporter', 'content_type', 'object_id')
        verbose_name = 'Signalement'
        verbose_name_plural = 'Signalements'

    def __str__(self):
        return f"{self.reporter} → {self.content_type} #{self.object_id} ({self.reason})"


# ── Post Bookmark (sauvegarder un post) ───────────────────────────────────────
class PostBookmark(models.Model):
    user       = models.ForeignKey(
        Account, on_delete=models.CASCADE, related_name='post_bookmarks',
    )
    post       = models.ForeignKey(
        Post, on_delete=models.CASCADE, related_name='bookmarks',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'post')
        ordering = ['-created_at']
        verbose_name = 'Post sauvegardé'
        verbose_name_plural = 'Posts sauvegardés'

    def __str__(self):
        return f"{self.user} ⊳ {self.post_id}"


# ── Post masqué (« Masquer ce post » dans le menu ⋯) ─────────────────────────
class PostHide(models.Model):
    user       = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='hidden_posts')
    post       = models.ForeignKey(Post, on_delete=models.CASCADE, related_name='hides')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'post')
        verbose_name = 'Post masqué'
        verbose_name_plural = 'Posts masqués'

    def __str__(self):
        return f"{self.user} ⊘ {self.post_id}"


# ── Sondage d'une publication ─────────────────────────────────────────────────
class PollOption(models.Model):
    MIN, MAX = 2, 4
    post  = models.ForeignKey(Post, on_delete=models.CASCADE, related_name='poll_options')
    text  = models.CharField(max_length=80, verbose_name='Réponse')
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Réponse de sondage'
        verbose_name_plural = 'Réponses de sondage'

    def __str__(self):
        return self.text


class PollVote(models.Model):
    """Une voix par membre et par sondage (on peut changer d'avis)."""
    post   = models.ForeignKey(Post, on_delete=models.CASCADE, related_name='poll_votes')
    option = models.ForeignKey(PollOption, on_delete=models.CASCADE, related_name='votes')
    user   = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='poll_votes')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['post', 'user'], name='post_one_vote_per_member')]
        verbose_name = 'Vote de sondage'
        verbose_name_plural = 'Votes de sondage'


def poll_state(post, user=None):
    """{'options': [{'id', 'text', 'count', 'pct'}], 'total', 'mine'} pour l'affichage."""
    from django.db.models import Count
    options = list(post.poll_options.annotate(n=Count('votes')))
    total = sum(o.n for o in options)
    mine = None
    if user is not None and getattr(user, 'is_authenticated', False):
        mine = PollVote.objects.filter(post=post, user=user).values_list('option_id', flat=True).first()
    return {
        'options': [{'id': o.pk, 'text': o.text, 'count': o.n,
                     'pct': round(100 * o.n / total) if total else 0} for o in options],
        'total': total, 'mine': mine,
    }
