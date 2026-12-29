from django.db import models
from django.conf import settings


class LiveRoomQuerySet(models.QuerySet):
    def visible_to(self, user):
        """Exclut les lives de groupes privés dont `user` n'est pas membre."""
        from group.models import Group
        public = models.Q(group__isnull=True) | ~models.Q(group__privacy=Group.PRIVATE)
        if not getattr(user, 'is_authenticated', False):
            return self.filter(public)
        return self.filter(public | models.Q(group__memberships__user=user) | models.Q(host=user)).distinct()


class LiveRoom(models.Model):
    STATUS_ACTIVE = 'active'
    STATUS_ENDED  = 'ended'
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('ended',  'Ended'),
    ]

    host         = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='live_rooms_hosted',
    )
    title        = models.CharField(max_length=200)
    status       = models.CharField(max_length=10, choices=STATUS_CHOICES, default='active')
    group        = models.ForeignKey(
        'group.Group',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='live_rooms',
    )
    # Django Channels channel_name of the host's WebSocket — used for direct signaling
    host_channel     = models.CharField(max_length=300, blank=True)
    viewer_count     = models.PositiveIntegerField(default=0)
    created_at       = models.DateTimeField(auto_now_add=True)
    ended_at         = models.DateTimeField(null=True, blank=True)
    # Dernier signe de vie de l'hôte (connexion ou battement WebSocket). Sert à
    # distinguer un live réellement abandonné d'un live long toujours en cours.
    last_seen        = models.DateTimeField(null=True, blank=True, db_index=True)
    replay_url       = models.URLField(max_length=500, blank=True, default='')   # ancien champ, plus rempli
    # Vrai quand la rediffusion est publiée (tenu à jour avec replay_status)
    replay_available = models.BooleanField(default=False)
    # Rediffusion : enregistrée pendant le live (video/replay.py), elle attend la décision
    # de l'hôte (brouillon) puis reste visible jusqu'à replay_expires_at.
    REPLAY_PROCESSING, REPLAY_DRAFT, REPLAY_PUBLISHED = 'processing', 'draft', 'published'
    replay_file       = models.FileField(upload_to='live_replays/', blank=True, default='', max_length=200)
    replay_status     = models.CharField(max_length=12, blank=True, default='', db_index=True)
    replay_duration   = models.PositiveIntegerField(null=True, blank=True)     # secondes
    replay_expires_at = models.DateTimeField(null=True, blank=True)

    objects = LiveRoomQuerySet.as_manager()

    class Meta:
        verbose_name = 'Live'
        verbose_name_plural = 'Lives'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.host.username} — {self.title} [{self.status}]"

    def can_view(self, user):
        """Un live de groupe privé n'est visible que des membres (et de l'hôte)."""
        if self.group_id is None or self.host_id == getattr(user, 'pk', None):
            return True
        from group.models import Group, GroupMembership
        if self.group.privacy != Group.PRIVATE:
            return True
        return (getattr(user, 'is_authenticated', False)
                and GroupMembership.objects.filter(group_id=self.group_id, user=user).exists())

    @property
    def has_replay(self):
        """Une rediffusion existe et n'est pas arrivée à échéance (publiée ou non)."""
        from django.utils import timezone
        return bool(self.replay_file and self.replay_status in (self.REPLAY_DRAFT, self.REPLAY_PUBLISHED)
                    and (self.replay_expires_at is None or self.replay_expires_at > timezone.now()))

    def can_watch_replay(self, user):
        """L'hôte voit toujours sa rediffusion ; les autres seulement une fois publiée, et
        avec les mêmes droits que le live (groupe privé = membres)."""
        if not self.has_replay:
            return False
        if self.host_id == getattr(user, 'pk', None):
            return True
        return self.replay_status == self.REPLAY_PUBLISHED and self.can_view(user)

    @property
    def replay_length(self):
        """Durée lisible : « 12:05 » ou « 1:02:33 »."""
        if not self.replay_duration:
            return ''
        h, rest = divmod(self.replay_duration, 3600)
        m, s = divmod(rest, 60)
        return f'{h}:{m:02d}:{s:02d}' if h else f'{m}:{s:02d}'

    @property
    def get_cname(self):
        """Utilisé par le système de notification générale."""
        return "Live"
