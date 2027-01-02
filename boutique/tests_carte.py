"""Repère sur la carte : boutiques et professionnels de santé."""
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from ZOOT.geo import parse_point
from boutique.forms import ShopForm
from boutique.models import Shop
from account.models import Account


class ParsePointTests(SimpleTestCase):
    def test_values(self):
        self.assertEqual(parse_point({'latitude': '-18.8792', 'longitude': '47,5079'}), (-18.8792, 47.5079))
        self.assertEqual(parse_point({'latitude': '', 'longitude': ''}), (None, None))
        self.assertEqual(parse_point({'latitude': '95', 'longitude': '10'}), (None, None))
        self.assertEqual(parse_point({'latitude': 'nan', 'longitude': '10'}), (None, None))
        self.assertEqual(parse_point({'latitude': '10'}), (None, None))


class ShopMapTests(TestCase):
    def setUp(self):
        self.owner = Account.objects.create_user(email='b@test.mg', username='commerce', password='x12345678')
        self.shop = Shop.objects.create(owner=self.owner, name='Chez Test', address='Rue 1',
                                        is_active=True, is_approved=True)

    def _data(self, **extra):
        form = ShopForm(instance=self.shop)
        data = {k: ('' if v is None else v) for k, v in form.initial.items() if k not in ('logo', 'banner')}
        data.update(extra)
        return data

    def test_form_saves_and_clears_marker(self):
        form = ShopForm(self._data(latitude='-18.879200', longitude='47.507900'), instance=self.shop)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.shop.refresh_from_db()
        self.assertEqual((self.shop.latitude, self.shop.longitude), (-18.8792, 47.5079))
        form = ShopForm(self._data(latitude='', longitude=''), instance=self.shop)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.shop.refresh_from_db()
        self.assertFalse(self.shop.has_position)

    def test_public_page_shows_map_only_with_marker(self):
        url = reverse('boutique:shop', args=[self.shop.slug])
        self.assertNotContains(self.client.get(url), 'data-vz-map ')
        Shop.objects.filter(pk=self.shop.pk).update(latitude=-18.8792, longitude=47.5079)
        html = self.client.get(url).content.decode()
        self.assertIn('data-lat="-18.879200"', html)      # point décimal, quelle que soit la langue
        self.assertIn('destination=-18.879200,47.507900', html)
