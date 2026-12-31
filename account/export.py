"""« Télécharger mes données » : une archive ZIP de ce que le membre a lui-même mis sur Vazimba.

Un fichier JSON par rubrique, lisible dans un simple éditeur de texte, plus un LISEZ-MOI.
Les fichiers (photos, vidéos) ne sont pas recopiés dans l'archive : chaque ligne donne leur
adresse. N'y figurent pas : le mot de passe, les clés de chiffrement, le contenu des
conversations secrètes (le serveur ne peut pas les lire) ni les dossiers médicaux tenus par
un professionnel de santé (ils appartiennent à son dossier patient)."""
import datetime
import decimal
import io
import json
import zipfile

from django.apps import apps
from django.db.models import Q
from django.db.models.fields.files import FieldFile
from django.utils import timezone

# (fichier, modèle, filtre sur le compte, champs à ne pas sortir)
SECTIONS = [
    ('publications', 'post.Post', ('author',), ('snippet',)),
    ('commentaires', 'post.Comment', ('author',), ()),
    ('reactions', 'post.Reaction', ('user',), ()),
    ('votes_de_sondage', 'post.PollVote', ('user',), ()),
    ('republications', 'post.Repost', ('user',), ()),
    ('publications_enregistrees', 'post.PostBookmark', ('user',), ()),
    ('abonnements', 'post.Follow', ('follower',), ()),
    ('abonnes', 'post.Follow', ('followed',), ()),
    ('stories', 'stories.Story', ('user',), ()),
    ('demandes_d_ami', 'friend.FriendRequest', ('sender', 'receiver'), ()),
    ('comptes_bloques', 'account.UserBlock', ('blocker',), ()),
    ('messages_prives_envoyes', 'chat.RoomChatMessage', ('user',), ()),
    ('messages_de_groupe_envoyes', 'chat.GroupChatMessage', ('user',), ()),
    ('conversations_de_groupe', 'chat.GroupChatMember', ('user',), ('unread',)),
    ('rendez_vous_entre_membres', 'chat.Meetup', ('creator',), ()),
    ('groupes_et_pages_crees', 'group.Group', ('creator',), ()),
    ('groupes_et_pages_suivis', 'group.GroupMembership', ('user',), ()),
    ('evenements_organises', 'group.GroupEvent', ('organizer',), ()),
    ('directs', 'video.LiveRoom', ('host',), ()),
    ('annonces_bazar', 'bazar.Annonce', ('seller',), ()),
    ('favoris_bazar', 'bazar.BazarFavori', ('user',), ()),
    ('boutiques', 'boutique.Shop', ('owner',), ()),
    ('boutiques_suivies', 'boutique.ShopFollow', ('user',), ()),
    ('commandes_boutiques', 'boutique.Order', ('customer',), ('shop_note',)),
    ('avis_boutiques', 'boutique.ShopReview', ('author',), ()),
    ('restaurants', 'resto.Restaurant', ('owner',), ()),
    ('commandes_restaurants', 'resto.Order', ('customer',), ()),
    ('avis_restaurants', 'resto.OrderReview', ('author',), ()),
    ('lieux_touristiques_ajoutes', 'tourisme.LieuTouristique', ('added_by',), ()),
    ('avis_tourisme', 'tourisme.LieuAvis', ('author',), ()),
    ('fiche_guide', 'tourisme.GuideTouristique', ('user',), ()),
    ('fiche_professionnel_de_sante', 'sante.Practitioner', ('user',), ()),
    ('consentements_sante', 'sante.Consent', ('user',), ()),
    ('preferences_de_notification', 'notification.NotificationPrefs', ('user',), ()),
]

ACCOUNT_FIELDS = ('id', 'email', 'username', 'date_joined', 'last_login', 'bio', 'location', 'region',
                  'origin_country', 'phone_number', 'phone_verified', 'email_verified', 'email_verified_at',
                  'two_factor', 'hide_email', 'cgu_accepted_at', 'profile_image', 'cover_image')

README = """VOS DONNÉES VAZIMBA
Archive créée le {date} pour le compte « {username} ».

Chaque fichier .json contient une rubrique (publications, commentaires, messages envoyés,
commandes…). Ils s'ouvrent avec un éditeur de texte ou un navigateur.

Les photos, vidéos et documents ne sont pas recopiés ici : chaque ligne donne l'adresse du
fichier, que vous pouvez ouvrir tant que votre compte existe.

Ne figurent pas dans l'archive :
- votre mot de passe et les clés de chiffrement ;
- le contenu des conversations secrètes : il est chiffré de bout en bout, Vazimba ne peut pas
  le lire (la mention « chiffré » remplace le texte) ;
- les messages que les autres vous ont envoyés (ce sont leurs données) ;
- le dossier médical tenu par un professionnel de santé : demandez-le-lui directement.

Une question : contact@vazimba.io
"""


def _plain(value):
    if isinstance(value, FieldFile):
        try:
            return value.url if value else ''
        except Exception:  # noqa: BLE001 - fichier absent du stockage
            return value.name or ''
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, (bytes, memoryview)):
        return ''
    return value


def _rows(model, queryset, skip=()):
    fields = [f for f in model._meta.fields if f.name not in skip]
    rows = []
    for obj in queryset.iterator(chunk_size=500):
        row = {}
        for f in fields:
            row[f.name] = _plain(getattr(obj, f.attname if f.is_relation else f.name))
        if getattr(obj, 'encrypted', False) and 'content' in row:
            row['content'] = '(chiffré de bout en bout)'
        if row.get('deleted_at') and 'content' in row:
            row['content'] = ''
        rows.append(row)
    return rows


def _dump(data):
    return json.dumps(data, ensure_ascii=False, indent=2, default=str)


def build_archive(user):
    """Rend les octets du ZIP des données de `user`."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('LISEZ-MOI.txt', README.format(
            date=timezone.localtime().strftime('%d/%m/%Y %H:%M'), username=user.username))
        archive.writestr('compte.json', _dump({name: _plain(getattr(user, name)) for name in ACCOUNT_FIELDS}))
        friends = apps.get_model('friend.FriendList').objects.filter(user=user).first()
        if friends is not None:
            archive.writestr('amis.json', _dump(list(friends.friends.values('id', 'username'))))
        for filename, label, filters, skip in SECTIONS:
            try:
                model = apps.get_model(label)
            except LookupError:
                continue
            where = Q()
            for name in filters:
                where |= Q(**{name: user})
            rows = _rows(model, model.objects.filter(where).order_by('pk'), skip)
            if rows:
                archive.writestr(f'{filename}.json', _dump(rows))
        # Rendez-vous de santé pris par le membre : la date et le professionnel, pas le dossier
        appointment = apps.get_model('sante.Appointment')
        taken = [{'start': _plain(a.start), 'end': _plain(a.end), 'status': a.status, 'mode': a.mode,
                  'professionnel': str(a.practitioner)}
                 for a in appointment.objects.filter(patient__account=user).select_related('practitioner')]
        if taken:
            archive.writestr('rendez_vous_sante.json', _dump(taken))
    return buffer.getvalue()
