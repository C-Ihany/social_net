from django.test import TestCase
from django.urls import reverse

from account.models import Account
from post.models import Post
from .tests import make_pro


class ProShareTests(TestCase):
    def setUp(self):
        doc = Account.objects.create_user(email='doc@test.mg', username='doc', password='x12345678')
        self.fan = Account.objects.create_user(email='pat@test.mg', username='pat', password='x12345678')
        self.pro = make_pro(doc)
        self.hidden = make_pro(Account.objects.create_user(email='d2@test.mg', username='d2', password='x12345678'),
                               verified=False)
        self.client.force_login(self.fan)

    def test_share_public_pro_only(self):
        self.assertEqual(self.client.post(reverse('sante:share', args=[self.pro.pk])).status_code, 200)
        post = Post.objects.get(author=self.fan)
        self.assertIn(self.pro.get_absolute_url(), post.body)
        self.assertEqual(self.client.post(reverse('sante:share', args=[self.hidden.pk])).status_code, 404)
        self.assertEqual(Post.objects.count(), 1)
        html = self.client.get(self.pro.get_absolute_url()).content.decode()
        self.assertIn('data-vz-share', html)
