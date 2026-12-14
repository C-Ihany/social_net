"""« J'aime » sur les commentaires : bascule, compteur, accès, rendu."""
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.urls import reverse

from account.models import Account, UserBlock
from group.models import Group
from post.comments_utils import load_comments_grouped
from post.models import Post, Comment, CommentLike


def mk(name):
    return Account.objects.create_user(email='%s@test.mg' % name, username=name, password='pw12345678')


class CommentLikeBase(TestCase):
    def setUp(self):
        self.author = mk('auteur')
        self.reader = mk('lecteur')
        self.post = Post.objects.create(author=self.author, body='bonjour')
        self.comment = Comment.objects.create(post=self.post, author=self.author, body='premier')
        self.url = reverse('post:like-comment', args=[self.comment.id])


class ToggleTests(CommentLikeBase):
    def test_url(self):
        self.assertEqual(self.url, '/feed/comment/%d/like/' % self.comment.id)

    def test_bascule_et_compteur(self):
        self.client.force_login(self.reader)
        r = self.client.post(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {'liked': True, 'count': 1})
        self.assertTrue(CommentLike.objects.filter(comment=self.comment, user=self.reader).exists())

        # Un second membre : le compteur additionne
        self.client.force_login(self.author)
        self.assertEqual(self.client.post(self.url).json(), {'liked': True, 'count': 2})

        # Second clic du premier : retrait
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(self.url).json(), {'liked': False, 'count': 1})
        self.assertFalse(CommentLike.objects.filter(comment=self.comment, user=self.reader).exists())

    def test_reponse_aimable(self):
        reply = Comment.objects.create(post=self.post, author=self.author, body='réponse', parent=self.comment)
        self.client.force_login(self.reader)
        r = self.client.post(reverse('post:like-comment', args=[reply.id]))
        self.assertEqual(r.json(), {'liked': True, 'count': 1})

    def test_get_refuse(self):
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.assertEqual(CommentLike.objects.count(), 0)

    def test_commentaire_inconnu(self):
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(reverse('post:like-comment', args=[999999])).status_code, 404)

    def test_csrf_exige(self):
        from django.test import Client
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.reader)
        self.assertEqual(c.post(self.url).status_code, 403)
        self.assertEqual(CommentLike.objects.count(), 0)

    def test_notification_a_l_auteur_sans_doublon(self):
        from notification.models import Notification
        self.client.force_login(self.reader)
        for _ in range(3):          # aimer, retirer, aimer de nouveau
            self.client.post(self.url)
        notifs = Notification.objects.filter(target=self.author, from_user=self.reader)
        self.assertEqual(notifs.count(), 1)
        self.assertIn('a aimé votre commentaire', notifs.first().verb)

    def test_pas_de_notification_pour_son_propre_commentaire(self):
        from notification.models import Notification
        self.client.force_login(self.author)
        self.client.post(self.url)
        self.assertEqual(Notification.objects.filter(target=self.author).count(), 0)


class AccessTests(CommentLikeBase):
    def test_non_connecte_refuse(self):
        r = self.client.post(self.url)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'])
        self.assertEqual(CommentLike.objects.count(), 0)

    def test_brouillon_refuse(self):
        self.post.status = 'draft'
        self.post.save(update_fields=['status'])
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(self.url).status_code, 404)
        self.assertEqual(CommentLike.objects.count(), 0)

    def test_groupe_prive_refuse(self):
        group = Group.objects.create(name='Privé', creator=self.author, privacy=Group.PRIVATE)
        self.post.group = group
        self.post.save(update_fields=['group'])
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(self.url).status_code, 404)
        self.assertEqual(CommentLike.objects.count(), 0)

    def test_auteur_du_commentaire_bloque_refuse(self):
        # Post d'un tiers, commentaire d'un membre bloqué par le lecteur
        tiers = mk('tiers')
        comment = Comment.objects.create(post=self.post, author=tiers, body='coucou')
        UserBlock.objects.create(blocker=self.reader, blocked=tiers)
        self.client.force_login(self.reader)
        url = reverse('post:like-comment', args=[comment.id])
        self.assertEqual(self.client.post(url).status_code, 404)
        # … et dans l'autre sens (celui qui m'a bloqué)
        self.client.force_login(tiers)
        mine = Comment.objects.create(post=self.post, author=self.reader, body='re')
        self.assertEqual(self.client.post(reverse('post:like-comment', args=[mine.id])).status_code, 404)
        self.assertEqual(CommentLike.objects.count(), 0)


class RenderTests(CommentLikeBase):
    def test_annotations_sans_n_plus_1(self):
        reply = Comment.objects.create(post=self.post, author=self.reader, body='réponse', parent=self.comment)
        for i in range(4):
            Comment.objects.create(post=self.post, author=self.author, body='c%d' % i)
        CommentLike.objects.create(comment=self.comment, user=self.reader)
        CommentLike.objects.create(comment=self.comment, user=self.author)
        CommentLike.objects.create(comment=reply, user=self.author)
        # Le type de contenu « commentaire » (filtre des contenus signalés) est mis en
        # mémoire par Django après sa première lecture : on la fait hors du décompte.
        ContentType.objects.get_for_model(Comment)
        # 2 requêtes de blocage + 1 COUNT groupé + 1 chargement : le nombre de
        # commentaires (et de likes) n'y change rien.
        with self.assertNumQueries(4):
            top, totals = load_comments_grouped([self.post.id], viewer=self.reader)
            first = top[self.post.id][0]
            self.assertEqual((first.like_count, first.liked_by_me), (2, True))
            self.assertEqual((first.reply_list[0].like_count, first.reply_list[0].liked_by_me), (1, False))
            self.assertEqual(top[self.post.id][1].like_count, 0)
        self.assertEqual(totals[self.post.id], 6)

    def test_bouton_dans_la_page_du_post(self):
        reply = Comment.objects.create(post=self.post, author=self.reader, body='réponse', parent=self.comment)
        CommentLike.objects.create(comment=self.comment, user=self.reader)
        self.client.force_login(self.reader)
        r = self.client.get(reverse('post:post-detail', args=[self.post.id]))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('data-comment-like="%d"' % self.comment.id, html)
        self.assertIn('data-comment-like="%d"' % reply.id, html)
        # Commentaire aimé : état pressé, cœur plein, compteur visible
        self.assertInHTML(
            '<span class="pc-comment-like-count">1</span>', html)
        self.assertEqual(html.count('pc-comment-like is-liked'), 1)
        # Réponse non aimée : compteur masqué
        self.assertInHTML('<span class="pc-comment-like-count" hidden>0</span>', html)
        # L'URL de bascule est transmise au script de la carte
        self.assertIn('likeComment: "/feed/comment/0/like/"', html)

    def test_bouton_dans_le_fil(self):
        self.client.force_login(self.reader)
        r = self.client.get(reverse('post:post-view'))
        self.assertEqual(r.status_code, 200)
        self.assertIn('data-comment-like="%d"' % self.comment.id, r.content.decode())

    def test_json_des_commentaires(self):
        CommentLike.objects.create(comment=self.comment, user=self.reader)
        self.client.force_login(self.reader)
        data = self.client.get(reverse('post:new-comments', args=[self.post.id])).json()
        c = data['comments'][0]
        self.assertEqual((c['like_count'], c['liked']), (1, True))
        # Commentaire tout juste créé : champs présents, à zéro
        r = self.client.post(reverse('post:add-comment', args=[self.post.id]), {'body': 'nouveau'})
        self.assertEqual((r.json()['like_count'], r.json()['liked']), (0, False))
