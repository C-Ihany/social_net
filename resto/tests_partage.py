from django.test import TestCase
from django.urls import reverse

from account.models import Account
from post.models import Post
from .models import MenuItem, Restaurant


class RestoShareTests(TestCase):
    def setUp(self):
        owner = Account.objects.create_user(email='chef@test.mg', username='chef', password='x12345678')
        self.fan = Account.objects.create_user(email='gourmet@test.mg', username='gourmet', password='x12345678')
        self.resto = Restaurant.objects.create(owner=owner, name='Hotely Mamy', address='Analakely',
                                               region='analamanga', delivery_fee=2000, is_approved=True)
        self.item = MenuItem.objects.create(restaurant=self.resto, name='Ravitoto', price=8000)
        self.client.force_login(self.fan)

    def test_share_restaurant_and_dish(self):
        url = reverse('resto:share', args=[self.resto.slug])
        self.assertEqual(self.client.post(url, {'kind': 'resto'}).status_code, 200)
        self.assertEqual(self.client.post(url, {'kind': 'resto'}).status_code, 400)
        self.assertEqual(self.client.post(url, {'kind': 'plat', 'id': self.item.pk}).status_code, 200)
        self.assertTrue(Post.objects.filter(author=self.fan, menu_item=self.item).exists())
        html = self.client.get(self.resto.get_absolute_url()).content.decode()
        self.assertIn('data-kind="resto"', html)
        self.assertIn('data-kind="plat"', html)
        self.assertIn('data-url="%s"' % self.resto.get_absolute_url(), html)
        self.assertEqual(self.client.get(reverse('post:post-view')).status_code, 200)
