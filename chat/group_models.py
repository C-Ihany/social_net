"""
Conversations de groupe du chat (famille, amis…) : jusqu'à MAX_MEMBERS personnes, messages
texte et fichiers, appel vocal à plusieurs (connexion directe entre les appareils).

À ne pas confondre avec l'application `group` (pages communautaires avec publications).
"""
from django.conf import settings
from django.db import models
from django.db.models import F
from django.urls import reverse
from django.utils import timezone

from ZOOT.storage import private_storage

MAX_MEMBERS = 10
NAME_MAX = 60


class GroupChat(models.Model):
    name       = models.CharField('nom', max_length=NAME_MAX)
    image      = models.ImageField('photo', upload_to='group_chat/', blank=True, null=True)
    creator    = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   related_name='group_chats_created', verbose_name='créé par')
    created_at = models.DateTimeField('créé le', auto_now_add=True)

    class Meta:
        verbose_name = 'Conversation de groupe'
        verbose_name_plural = 'Conversations de groupe'

    def __str__(self):
        return self.name

    @property
    def channel_group(self):
        """Le groupe Channels des personnes qui ont la conversation ouverte."""
        return f'GroupChat-{self.pk}'

    def get_absolute_url(self):
        return reverse('chat:group-room', args=[self.pk])

    @property
    def image_url(self):
        try:
            return self.image.url if self.image else ''
        except ValueError:
            return ''

    def member_ids(self):
        return list(self.memberships.values_list('user_id', flat=True))

    def has_member(self, user):
        return self.memberships.filter(user_id=user.pk).exists()

    def add_system(self, code, actor=None, target=None, extra=''):
        """Ligne d'information au milieu des messages (« X a ajouté Y »). Le texte est composé
        à l'affichage, dans la langue de chacun : on ne garde que le code et les noms."""
        content = '|'.join([code, getattr(actor, 'username', '') or '',
                            getattr(target, 'username', '') or '', extra or ''])
        return GroupChatMessage.objects.create(group=self, user=actor, kind=GroupChatMessage.SYSTEM,
                                               content=content)


class GroupChatMember(models.Model):
    group        = models.ForeignKey(GroupChat, on_delete=models.CASCADE, related_name='memberships')
    user         = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                     related_name='group_chat_memberships')
    is_admin     = models.BooleanField('administrateur', default=False)
    joined_at    = models.DateTimeField('arrivé le', auto_now_add=True)
    # Messages reçus depuis la dernière ouverture de la conversation
    unread       = models.PositiveIntegerField('non lus', default=0)
    last_read_at = models.DateTimeField(null=True, blank=True)
    # Nombre d'onglets / appareils qui ont la conversation ouverte en ce moment : tant qu'il y en
    # a un, les nouveaux messages ne sont pas comptés comme non lus. Remis à zéro au démarrage du
    # serveur (ZOOT/asgi.py) : aucune connexion ne survit à un redémarrage.
    connections  = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = 'Membre de conversation de groupe'
        verbose_name_plural = 'Membres de conversations de groupe'
        constraints = [models.UniqueConstraint(fields=['group', 'user'], name='groupchat_member_unique')]

    def __str__(self):
        return f'{self.user} — {self.group}'


class GroupChatMessage(models.Model):
    TEXT, SYSTEM = 'text', 'system'

    group      = models.ForeignKey(GroupChat, on_delete=models.CASCADE, related_name='messages')
    user       = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   related_name='group_chat_messages')
    kind       = models.CharField(max_length=10, default=TEXT)
    content    = models.TextField(blank=True, default='')
    # (seau privé, comme les fichiers du chat à deux : servi par chat.group_views.group_file)
    file       = models.FileField(upload_to='chat_files/groupes/', blank=True, null=True,
                                  storage=private_storage)
    file_type  = models.CharField(max_length=20, blank=True, default='')   # image | video | voice | document
    file_name  = models.CharField(max_length=200, blank=True, default='')
    reply_to   = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='replies')
    timestamp  = models.DateTimeField(auto_now_add=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    # Texte corrigé par son auteur (dans les 24 h)
    edited_at  = models.DateTimeField(null=True, blank=True)
    EDIT_HOURS = 24

    class Meta:
        verbose_name = 'Message de groupe'
        verbose_name_plural = 'Messages de groupe'
        indexes = [models.Index(fields=['group', 'timestamp'], name='groupchatmsg_time_idx')]

    def __str__(self):
        if self.deleted_at:
            return '[supprimé]'
        if self.file:
            return f'[{self.file_type or "fichier"}]'
        return self.content[:80]

    @property
    def file_link(self):
        return reverse('chat:group-file', args=[self.pk]) if self.file else ''

    @property
    def preview(self):
        """Le texte à montrer hors de la conversation (liste, notification, citation)."""
        from chat.constants import DELETED_PREVIEW, file_preview
        if self.deleted_at:
            return DELETED_PREVIEW
        if self.kind == self.SYSTEM:
            return ''
        if self.file:
            return file_preview(self.file_type, self.file_name)
        return self.content

    def delete_for_everyone(self):
        if self.deleted_at:
            return False
        if self.file:
            try:
                self.file.storage.delete(self.file.name)
            except Exception:
                import logging
                logging.getLogger(__name__).exception('groupe : suppression du fichier %s', self.file.name)
        self.content = ''
        self.file = None
        self.file_type = ''
        self.file_name = ''
        self.deleted_at = timezone.now()
        self.save(update_fields=['content', 'file', 'file_type', 'file_name', 'deleted_at'])
        return True

    def as_dict(self):
        """Ce que reçoit le navigateur (historique et diffusion en direct)."""
        user = self.user
        try:
            image = user.profile_image.url if user and user.profile_image else ''
        except ValueError:
            image = ''
        data = {
            'id': self.pk, 'kind': self.kind,
            'user_id': self.user_id, 'username': user.username if user else '', 'image': image,
            'ts': int(self.timestamp.timestamp() * 1000),
        }
        if self.deleted_at:
            data['deleted'] = True
            return data
        data['content'] = self.content
        if self.edited_at:
            data['edited'] = True
        if self.file:
            data.update(file_url=self.file_link, file_type=self.file_type or 'document',
                        file_name=self.file_name)
        if self.reply_to_id:
            rt = self.reply_to
            if rt is not None:
                data['reply'] = {'id': rt.pk, 'username': rt.user.username if rt.user else '',
                                 'content': (rt.preview or '')[:100], 'deleted': bool(rt.deleted_at)}
        return data


class GroupCallParticipant(models.Model):
    """Qui est dans l'appel vocal du groupe en ce moment (une ligne par personne). L'appel existe
    tant qu'il reste une ligne. Vidé au démarrage du serveur (ZOOT/asgi.py)."""
    group        = models.ForeignKey(GroupChat, on_delete=models.CASCADE, related_name='call_participants')
    user         = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    channel_name = models.CharField(max_length=255)
    joined_at    = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['group', 'user'], name='groupcall_participant_unique')]


def unread_group_count(user):
    """Nombre de conversations de groupe où `user` a des messages non lus."""
    return GroupChatMember.objects.filter(user_id=user.pk, unread__gt=0).count()


def bump_unread(group, sender_id):
    """Compte un nouveau message comme non lu chez les membres qui n'ont pas la conversation
    ouverte. Renvoie leurs identifiants (à prévenir : pastille, notification)."""
    away = GroupChatMember.objects.filter(group=group, connections=0).exclude(user_id=sender_id)
    ids = list(away.values_list('user_id', flat=True))
    if ids:
        GroupChatMember.objects.filter(group=group, user_id__in=ids).update(unread=F('unread') + 1)
    return ids


def mark_group_read(group, user):
    """La conversation est sous les yeux de `user`. Renvoie True si sa pastille change."""
    changed = GroupChatMember.objects.filter(group=group, user_id=user.pk, unread__gt=0).update(unread=0)
    GroupChatMember.objects.filter(group=group, user_id=user.pk).update(last_read_at=timezone.now())
    return bool(changed)
