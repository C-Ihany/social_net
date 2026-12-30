from django.test import TestCase
from django.urls import reverse

from account.models import Account
from post.models import Post
from .models import Product, Section, Shop, ShopReview


class ShareAndProductReviewTests(TestCase):
    def setUp(self):
        self.owner = Account.objects.create_user(email='own@test.mg', username='own', password='x12345678')
        self.fan = Account.objects.create_user(email='fan@test.mg', username='fan', password='x12345678')
        self.shop = Shop.objects.create(owner=self.owner, name='Chez Soa', address='Rue 1', is_approved=True)
        self.section = Section.objects.create(shop=self.shop, name='Jeux')
        self.product = Product.objects.create(shop=self.shop, section=self.section, name='Manette', price=1000)
        self.client.force_login(self.fan)

    def share(self, **data):
        return self.client.post(reverse('boutique:share', args=[self.shop.slug]), data)

    def test_share_shop_rayon_product(self):
        self.assertTrue(self.shop.is_visible)
        r = self.share(kind='shop')
        self.assertEqual(r.status_code, 200, r.content)
        post = Post.objects.get(author=self.fan)
        self.assertIn(self.shop.get_absolute_url(), post.body)
        self.assertEqual(self.share(kind='shop').status_code, 400)          # une fois par jour
        self.assertEqual(self.share(kind='rayon', id=self.section.pk).status_code, 200)
        self.assertEqual(self.share(kind='product', id=self.product.pk).status_code, 200)
        shared = Post.objects.get(author=self.fan, shop_product=self.product)
        # Corriger le post ne détache pas l'article d'une boutique qui n'est pas la sienne
        self.client.post(reverse('post:edit-post', args=[shared.pk]),
                         {'title': '', 'body': 'vu', 'product': 'boutique:%d' % self.product.pk})
        shared.refresh_from_db()
        self.assertEqual(shared.shop_product_id, self.product.pk)
        page = self.client.get(reverse('post:post-detail', args=[Post.objects.filter(author=self.fan).first().pk]))
        self.assertEqual(page.status_code, 200)

    def test_share_needs_login(self):
        self.client.logout()
        self.assertEqual(self.share(kind='shop').status_code, 302)
        self.assertEqual(Post.objects.count(), 0)

    def test_buttons_on_pages(self):
        html = self.client.get(self.shop.get_absolute_url()).content.decode()
        self.assertIn('data-kind="shop"', html)
        self.assertIn('data-kind="rayon"', html)
        self.assertIn('og:title', html)
        html = self.client.get(self.product.get_absolute_url()).content.decode()
        self.assertIn('data-kind="product"', html)
        self.assertIn('id="avis"', html)

    def test_product_review_is_separate_from_shop_review(self):
        url = reverse('boutique:product_review', args=[self.shop.slug, self.product.pk])
        self.client.post(url, {'rating': 4, 'comment': 'Bonne manette'})
        self.client.post(url, {'rating': 5, 'comment': 'Très bonne'})      # mise à jour, pas un 2e avis
        self.client.post(reverse('boutique:shop_review', args=[self.shop.slug]), {'rating': 2, 'comment': 'Accueil froid'})
        self.assertEqual(ShopReview.objects.count(), 2)
        self.assertEqual(Product.objects.get(pk=self.product.pk).rating, {'avg': 5.0, 'count': 1})
        self.assertEqual(Shop.objects.get(pk=self.shop.pk).rating, {'avg': 2.0, 'count': 1})
        html = self.client.get(self.product.get_absolute_url()).content.decode()
        self.assertIn('Très bonne', html)
        self.assertNotIn('Accueil froid', html)
        html = self.client.get(self.shop.get_absolute_url()).content.decode()
        self.assertIn('Accueil froid', html)
        self.assertNotIn('Très bonne', html)
        # La boutique répond : retour sur la fiche de l'article
        self.client.force_login(self.owner)
        review = ShopReview.objects.get(product=self.product)
        r = self.client.post(reverse('boutique:shop_review_reply', args=[self.shop.slug, review.pk]), {'reply': 'Merci'})
        self.assertIn(self.product.get_absolute_url(), r['Location'])
        # Le commerçant ne note pas ses propres articles
        self.client.post(url, {'rating': 5})
        self.assertEqual(ShopReview.objects.filter(product=self.product).count(), 1)
