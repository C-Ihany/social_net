"""
Tests des boutiques du Bazar : annuaire, panier, commande, vérification des rayons,
choix de l'acheteur quand il manque des articles, livraison, espace du commerçant.
Lancer :  python manage.py test boutique
"""
import tempfile

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from notification.models import Notification

from .models import Cart, CartLine, Order, OrderError, Product, ProductOption, Section, Shop

User = get_user_model()


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix='vazimba-test-boutique-'))
class Base(TestCase):
    def setUp(self):
        cache.clear()            # le limiteur de débit ne doit pas se cumuler d'un test à l'autre
        self.owner = User.objects.create_user(email='shop@test.mg', username='marchand', password='pass12345')
        self.buyer = User.objects.create_user(email='buyer@test.mg', username='acheteur', password='pass12345')
        self.other = User.objects.create_user(email='other@test.mg', username='curieux', password='pass12345')
        self.shop = Shop.objects.create(owner=self.owner, name='Épicerie Test', address='Centre', currency='MGA',
                                        delivery_fee=3000, is_approved=True)
        self.rice = Product.objects.create(shop=self.shop, name='Riz', price=10000, stock=5)
        self.oil = Product.objects.create(shop=self.shop, name='Huile', price=4000, stock=2)
        self.soap = Product.objects.create(shop=self.shop, name='Savon', price=1000)       # stock non suivi

    def login(self, user):
        self.client.force_login(user)

    def add(self, product, quantity=1, **extra):
        return self.client.post(reverse('boutique:cart_add', args=[self.shop.slug, product.pk]),
                                {'quantity': quantity, **extra})

    def order(self, items=None, mode='delivery'):
        """Passe une commande pour l'acheteur. items : {produit: quantité}."""
        self.login(self.buyer)
        for product, qty in (items or {self.rice: 2, self.oil: 2, self.soap: 1}).items():
            self.add(product, qty)
        r = self.client.post(reverse('boutique:checkout', args=[self.shop.slug]), {
            'mode': mode, 'customer_name': 'Mialy', 'customer_phone': '+261340000000',
            'delivery_address': 'Lot 12' if mode == 'delivery' else '', 'payment_method': 'cash', 'note': ''})
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        return Order.objects.latest('created_at')

    def act(self, order, user, **data):
        self.login(user)
        return self.client.post(reverse('boutique:order_action', args=[order.number]), data)

    def line(self, order, product):
        return order.lines.get(product=product)


class DirectoryTests(Base):
    def test_index_lists_only_approved_shops(self):
        Shop.objects.create(owner=self.other, name='Pas encore validée', address='x')
        r = self.client.get(reverse('boutique:index'))
        self.assertContains(r, 'Épicerie Test')
        self.assertNotContains(r, 'Pas encore validée')

    def test_unapproved_shop_is_hidden_except_from_owner(self):
        hidden = Shop.objects.create(owner=self.other, name='Cachée', address='x')
        self.assertEqual(self.client.get(hidden.get_absolute_url()).status_code, 404)
        self.login(self.buyer)
        self.assertEqual(self.client.get(hidden.get_absolute_url()).status_code, 404)
        self.login(self.other)
        self.assertEqual(self.client.get(hidden.get_absolute_url()).status_code, 200)

    def test_shop_of_a_deactivated_account_disappears(self):
        User.objects.filter(pk=self.owner.pk).update(is_active=False)
        self.assertNotContains(self.client.get(reverse('boutique:index')), 'Épicerie Test')
        self.assertEqual(self.client.get(self.shop.get_absolute_url()).status_code, 404)

    def test_shop_page_shows_products_and_hides_withdrawn_ones(self):
        Product.objects.create(shop=self.shop, name='Article retiré', price=1, is_available=False)
        r = self.client.get(self.shop.get_absolute_url())
        self.assertContains(r, 'Riz')
        self.assertNotContains(r, 'Article retiré')

    def test_search_finds_a_shop_by_product(self):
        r = self.client.get(reverse('boutique:index'), {'q': 'huile'})
        self.assertContains(r, 'Épicerie Test')
        r = self.client.get(reverse('boutique:index'), {'q': 'introuvable'})
        self.assertNotContains(r, 'Épicerie Test')

    def test_reserved_words_are_never_a_shop_address(self):
        shop = Shop.objects.create(owner=self.other, name='Mes commandes', address='x')
        self.assertNotEqual(shop.slug, 'mes-commandes')
        twin = Shop.objects.create(owner=self.other, name='Épicerie Test', address='x')
        self.assertNotEqual(twin.slug, self.shop.slug)

    def test_pages_render_in_english_and_malagasy(self):
        for lang in ('en', 'mg'):
            self.client.cookies['zoot_language'] = lang
            self.assertEqual(self.client.get(reverse('boutique:index')).status_code, 200)
            self.assertEqual(self.client.get(self.shop.get_absolute_url()).status_code, 200)


class CartTests(Base):
    def test_anonymous_is_sent_to_login(self):
        r = self.add(self.rice)
        self.assertEqual(r.status_code, 302)
        self.assertIn('/login/', r['Location'])

    def test_add_accumulates_and_is_capped_by_stock(self):
        self.login(self.buyer)
        self.add(self.oil, 1)
        self.add(self.oil, 5)
        self.assertEqual(CartLine.objects.get(product=self.oil).quantity, 2)       # stock : 2

    def test_ajax_add_returns_the_cart_state(self):
        self.login(self.buyer)
        r = self.client.post(reverse('boutique:cart_add', args=[self.shop.slug, self.rice.pk]),
                             {'quantity': 2}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(r.json()['count'], 2)
        self.assertTrue(r.json()['ok'])

    def test_sold_out_or_withdrawn_item_is_refused(self):
        self.login(self.buyer)
        Product.objects.filter(pk=self.oil.pk).update(stock=0)
        self.add(self.oil)
        Product.objects.filter(pk=self.rice.pk).update(is_available=False)
        self.add(self.rice)
        self.assertFalse(CartLine.objects.exists())

    def test_owner_cannot_order_from_own_shop(self):
        self.login(self.owner)
        self.add(self.rice)
        self.assertFalse(CartLine.objects.exists())

    def test_closed_shop_takes_no_cart(self):
        Shop.objects.filter(pk=self.shop.pk).update(is_open=False)
        self.login(self.buyer)
        self.add(self.rice)
        self.assertFalse(CartLine.objects.exists())

    def test_item_of_another_shop_is_a_404(self):
        elsewhere = Shop.objects.create(owner=self.other, name='Ailleurs', address='x', is_approved=True)
        foreign = Product.objects.create(shop=elsewhere, name='Étranger', price=1)
        self.login(self.buyer)
        self.assertEqual(self.add(foreign).status_code, 404)

    def test_update_and_remove_a_line(self):
        self.login(self.buyer)
        self.add(self.rice, 1)
        line = CartLine.objects.get()
        url = reverse('boutique:cart_update', args=[self.shop.slug, line.pk])
        self.client.post(url, {'quantity': 4})
        self.assertEqual(CartLine.objects.get().quantity, 4)
        self.client.post(url, {'quantity': 0})
        self.assertFalse(CartLine.objects.exists())

    def test_cannot_touch_someone_elses_cart_line(self):
        self.login(self.buyer)
        self.add(self.rice, 1)
        line = CartLine.objects.get()
        self.login(self.other)
        r = self.client.post(reverse('boutique:cart_update', args=[self.shop.slug, line.pk]), {'quantity': 0})
        self.assertEqual(r.status_code, 404)
        self.assertTrue(CartLine.objects.exists())

    def test_one_cart_per_shop(self):
        elsewhere = Shop.objects.create(owner=self.other, name='Ailleurs', address='x', is_approved=True)
        thing = Product.objects.create(shop=elsewhere, name='Chose', price=1)
        self.login(self.buyer)
        self.add(self.rice)
        self.client.post(reverse('boutique:cart_add', args=[elsewhere.slug, thing.pk]), {'quantity': 1})
        self.assertEqual(Cart.objects.filter(user=self.buyer).count(), 2)


class CheckoutTests(Base):
    def test_order_freezes_lines_totals_and_empties_the_cart(self):
        order = self.order()
        self.assertEqual(order.status, Order.PENDING)
        self.assertEqual(order.lines.count(), 3)
        self.assertEqual(order.subtotal, 2 * 10000 + 2 * 4000 + 1000)
        self.assertEqual(order.delivery_fee, 3000)
        self.assertEqual(order.total, order.subtotal + 3000)
        self.assertEqual(order.currency, 'MGA')
        self.assertFalse(Cart.objects.filter(user=self.buyer).exists())
        self.assertTrue(order.number.startswith('BQ-'))
        self.assertTrue(Notification.objects.filter(target=self.owner).exists())
        # Le prix figé ne suit pas un changement de prix ultérieur
        Product.objects.filter(pk=self.rice.pk).update(price=99999)
        self.assertEqual(self.line(order, self.rice).unit_price, 10000)

    def test_pickup_has_no_delivery_fee(self):
        order = self.order(mode='pickup')
        self.assertEqual(order.delivery_fee, 0)
        self.assertEqual(order.delivery_address, '')

    def test_delivery_needs_an_address(self):
        self.login(self.buyer)
        self.add(self.rice)
        r = self.client.post(reverse('boutique:checkout', args=[self.shop.slug]), {
            'mode': 'delivery', 'customer_name': 'M', 'customer_phone': '+2613', 'delivery_address': '',
            'payment_method': 'cash'})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Order.objects.exists())

    def test_minimum_order_is_enforced(self):
        Shop.objects.filter(pk=self.shop.pk).update(min_order=50000)
        self.login(self.buyer)
        self.add(self.soap)
        r = self.client.get(reverse('boutique:checkout', args=[self.shop.slug]))
        self.assertRedirects(r, reverse('boutique:cart', args=[self.shop.slug]))

    def test_mode_not_offered_is_refused(self):
        Shop.objects.filter(pk=self.shop.pk).update(offers_delivery=False)
        self.login(self.buyer)
        self.add(self.rice)
        r = self.client.post(reverse('boutique:checkout', args=[self.shop.slug]), {
            'mode': 'delivery', 'customer_name': 'M', 'customer_phone': '+2613', 'delivery_address': 'x',
            'payment_method': 'cash'})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Order.objects.exists())

    def test_empty_cart_cannot_checkout(self):
        self.login(self.buyer)
        r = self.client.get(reverse('boutique:checkout', args=[self.shop.slug]))
        self.assertRedirects(r, self.shop.get_absolute_url())


class OrderAccessTests(Base):
    def test_only_buyer_and_shop_owner_see_the_order(self):
        order = self.order()
        url = order.get_absolute_url()
        for user, code in ((self.buyer, 200), (self.owner, 200), (self.other, 404)):
            self.login(user)
            self.assertEqual(self.client.get(url).status_code, code)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_stranger_cannot_act(self):
        order = self.order()
        self.assertEqual(self.act(order, self.other, action='cancel').status_code, 404)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.PENDING)

    def test_buyer_cannot_confirm_for_the_shop(self):
        order = self.order()
        self.act(order, self.buyer, action='review')
        self.act(order, self.buyer, action='advance', to='ready')
        order.refresh_from_db()
        self.assertEqual(order.status, Order.PENDING)

    def test_shop_cannot_choose_for_the_buyer(self):
        order = self.order()
        self.act(order, self.owner, action='review', **{f'available_{self.line(order, self.oil).pk}': 0})
        self.act(order, self.owner, action='accept')
        order.refresh_from_db()
        self.assertEqual(order.status, Order.PARTIAL)

    def test_my_orders_lists_only_mine(self):
        order = self.order()
        self.login(self.buyer)
        self.assertContains(self.client.get(reverse('boutique:my_orders')), order.number)
        self.login(self.other)
        self.assertNotContains(self.client.get(reverse('boutique:my_orders')), order.number)


class ReviewTests(Base):
    def test_everything_available_confirms_and_takes_stock(self):
        order = self.order()
        Notification.objects.all().delete()
        self.act(order, self.owner, action='review')
        order.refresh_from_db()
        self.assertEqual(order.status, Order.CONFIRMED)
        self.rice.refresh_from_db(); self.oil.refresh_from_db(); self.soap.refresh_from_db()
        self.assertEqual((self.rice.stock, self.oil.stock, self.soap.stock), (3, 0, None))
        self.assertTrue(Notification.objects.filter(target=self.buyer).exists())

    def test_missing_items_ask_the_buyer(self):
        order = self.order()
        oil = self.line(order, self.oil)
        self.act(order, self.owner, action='review', shop_note='Le reste arrive vendredi',
                 **{f'available_{oil.pk}': 1})
        order.refresh_from_db()
        self.assertEqual(order.status, Order.PARTIAL)
        self.assertEqual(order.shop_note, 'Le reste arrive vendredi')
        self.assertEqual(self.line(order, self.oil).available, 1)
        self.rice.refresh_from_db()
        self.assertEqual(self.rice.stock, 5)                    # rien n'est décompté avant la confirmation
        self.login(self.buyer)
        r = self.client.get(order.get_absolute_url())
        self.assertContains(r, 'Le reste arrive vendredi')
        self.assertContains(r, 'value="accept"')
        self.assertContains(r, 'value="wait"')

    def test_buyer_takes_what_is_available(self):
        order = self.order()
        self.act(order, self.owner, action='review', **{f'available_{self.line(order, self.oil).pk}': 1,
                                                        f'available_{self.line(order, self.soap).pk}': 0})
        self.act(order, self.buyer, action='accept')
        order.refresh_from_db()
        self.assertEqual(order.status, Order.CONFIRMED)
        self.assertEqual(order.subtotal, 2 * 10000 + 1 * 4000)
        self.assertEqual(order.total, order.subtotal + 3000)
        self.assertEqual(self.line(order, self.oil).quantity, 1)
        self.assertEqual(self.line(order, self.oil).ordered_quantity, 2)
        self.assertEqual(self.line(order, self.soap).quantity, 0)
        self.oil.refresh_from_db()
        self.assertEqual(self.oil.stock, 1)

    def test_buyer_waits_then_shop_completes(self):
        order = self.order()
        self.act(order, self.owner, action='review', **{f'available_{self.line(order, self.oil).pk}': 0})
        self.act(order, self.buyer, action='wait')
        order.refresh_from_db()
        self.assertEqual(order.status, Order.WAITING)
        self.act(order, self.owner, action='review')            # tout est arrivé
        order.refresh_from_db()
        self.assertEqual(order.status, Order.CONFIRMED)
        self.assertEqual(order.subtotal, 2 * 10000 + 2 * 4000 + 1000)
        self.assertEqual(self.line(order, self.oil).quantity, 2)

    def test_while_waiting_the_buyer_can_still_take_the_rest_or_cancel(self):
        order = self.order()
        self.act(order, self.owner, action='review', **{f'available_{self.line(order, self.oil).pk}': 0})
        self.act(order, self.buyer, action='wait')
        self.act(order, self.buyer, action='accept')
        order.refresh_from_db()
        self.assertEqual(order.status, Order.CONFIRMED)
        self.assertEqual(self.line(order, self.oil).quantity, 0)

        second = self.order({self.rice: 1, self.soap: 1})
        self.act(second, self.owner, action='review', **{f'available_{self.line(second, self.soap).pk}': 0})
        self.act(second, self.buyer, action='wait')
        self.act(second, self.buyer, action='cancel')
        second.refresh_from_db()
        self.assertEqual(second.status, Order.CANCELLED)

    def test_buyer_cancels_a_partial_order(self):
        order = self.order()
        self.act(order, self.owner, action='review', **{f'available_{self.line(order, self.oil).pk}': 0})
        self.act(order, self.buyer, action='cancel')
        order.refresh_from_db()
        self.assertEqual(order.status, Order.CANCELLED)
        self.rice.refresh_from_db()
        self.assertEqual(self.rice.stock, 5)

    def test_nothing_available_refuses_the_order(self):
        order = self.order()
        self.act(order, self.owner, action='review', **{f'available_{l.pk}': 0 for l in order.lines.all()})
        order.refresh_from_db()
        self.assertEqual(order.status, Order.REFUSED)
        self.assertTrue(order.refusal_reason)

    def test_availability_is_clamped_to_what_was_ordered(self):
        order = self.order()
        oil = self.line(order, self.oil)
        order.review({oil.pk: 50, self.line(order, self.rice).pk: -3, self.line(order, self.soap).pk: 'abc'})
        self.assertEqual(self.line(order, self.oil).available, 2)
        self.assertEqual(self.line(order, self.rice).available, 0)
        self.assertEqual(self.line(order, self.soap).available, 1)

    def test_shop_can_refuse_with_a_reason(self):
        order = self.order()
        self.act(order, self.owner, action='refuse', reason='Hors zone')
        order.refresh_from_db()
        self.assertEqual((order.status, order.refusal_reason), (Order.REFUSED, 'Hors zone'))

    def test_a_confirmed_order_cannot_be_reviewed_again(self):
        order = self.order()
        order.review({})
        with self.assertRaises(OrderError):
            order.review({})


class DeliveryTests(Base):
    def test_delivery_goes_ready_shipping_delivered(self):
        order = self.order()
        self.act(order, self.owner, action='review')
        self.act(order, self.owner, action='advance', to='delivered')       # étape sautée : refusée
        order.refresh_from_db()
        self.assertEqual(order.status, Order.CONFIRMED)
        self.act(order, self.owner, action='advance', to='ready')
        self.act(order, self.owner, action='advance', to='shipping')
        self.act(order, self.buyer, action='received')
        order.refresh_from_db()
        self.assertEqual(order.status, Order.DELIVERED)
        self.assertIsNotNone(order.delivered_at)

    def test_pickup_goes_ready_then_handed_over(self):
        order = self.order(mode='pickup')
        self.act(order, self.owner, action='review')
        self.act(order, self.owner, action='advance', to='ready')
        self.act(order, self.owner, action='advance', to='shipping')        # pas de livraison en retrait
        order.refresh_from_db()
        self.assertEqual(order.status, Order.READY)
        self.act(order, self.owner, action='advance', to='delivered')
        order.refresh_from_db()
        self.assertEqual(order.status, Order.DELIVERED)

    def test_buyer_cancels_after_confirmation_and_stock_comes_back(self):
        order = self.order()
        self.act(order, self.owner, action='review')
        self.act(order, self.buyer, action='cancel')
        order.refresh_from_db()
        self.assertEqual(order.status, Order.CANCELLED)
        self.rice.refresh_from_db(); self.oil.refresh_from_db()
        self.assertEqual((self.rice.stock, self.oil.stock), (5, 2))

    def test_buyer_cannot_cancel_once_ready(self):
        order = self.order()
        self.act(order, self.owner, action='review')
        self.act(order, self.owner, action='advance', to='ready')
        self.act(order, self.buyer, action='cancel')
        order.refresh_from_db()
        self.assertEqual(order.status, Order.READY)

    def test_buyer_cannot_confirm_receipt_before_shipping(self):
        order = self.order()
        self.act(order, self.owner, action='review')
        self.act(order, self.buyer, action='received')
        order.refresh_from_db()
        self.assertEqual(order.status, Order.CONFIRMED)


class MerchantTests(Base):
    def new_shop(self, user, **extra):
        self.login(user)
        data = {'name': 'Ma Boutique', 'category': 'mode', 'address': 'Rue 1', 'currency': 'EUR',
                'offers_pickup': 'on', 'delivery_fee': 0, 'min_order': 0}
        data.update(extra)
        return self.client.post(reverse('boutique:shop_new'), data)

    def test_new_shop_waits_for_approval(self):
        self.assertEqual(self.new_shop(self.other).status_code, 302)
        shop = Shop.objects.get(owner=self.other)
        self.assertFalse(shop.is_approved)
        self.assertEqual(shop.currency, 'EUR')

    def test_verified_seller_is_approved_at_once(self):
        from bazar.models import SellerVerification
        SellerVerification.objects.create(seller=self.other, status=SellerVerification.STATUS_APPROVED)
        self.new_shop(self.other)
        self.assertTrue(Shop.objects.get(owner=self.other).is_approved)

    def test_shop_needs_delivery_or_pickup(self):
        self.login(self.other)
        r = self.client.post(reverse('boutique:shop_new'), {
            'name': 'Sans rien', 'category': 'mode', 'address': 'Rue 1', 'currency': 'EUR',
            'delivery_fee': 0, 'min_order': 0})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Shop.objects.filter(owner=self.other).exists())

    def test_only_the_owner_manages_the_shop(self):
        urls = [reverse('boutique:products', args=[self.shop.slug]),
                reverse('boutique:shop_edit', args=[self.shop.slug]),
                reverse('boutique:shop_orders', args=[self.shop.slug]),
                reverse('boutique:product_new', args=[self.shop.slug]),
                reverse('boutique:product_edit', args=[self.shop.slug, self.rice.pk])]
        self.login(self.other)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 404, url)
        r = self.client.post(reverse('boutique:product_delete', args=[self.shop.slug, self.rice.pk]))
        self.assertEqual(r.status_code, 404)
        self.assertTrue(Product.objects.filter(pk=self.rice.pk).exists())
        self.login(self.owner)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_owner_adds_many_items_in_a_row(self):
        self.login(self.owner)
        section = Section.objects.create(shop=self.shop, name='Épicerie')
        url = reverse('boutique:product_new', args=[self.shop.slug])
        r = self.client.post(url, {'name': 'Sucre', 'price': 5000, 'stock': '', 'section': section.pk,
                                   'description': '', 'is_available': 'on', 'again': '1'})
        self.assertRedirects(r, url)
        sugar = Product.objects.get(name='Sucre')
        self.assertIsNone(sugar.stock)
        self.assertEqual(sugar.section, section)

    def test_cannot_file_an_item_in_another_shops_section(self):
        elsewhere = Shop.objects.create(owner=self.other, name='Ailleurs', address='x')
        foreign = Section.objects.create(shop=elsewhere, name='Pas à moi')
        self.login(self.owner)
        r = self.client.post(reverse('boutique:product_new', args=[self.shop.slug]),
                             {'name': 'Intrus', 'price': 1, 'section': foreign.pk, 'is_available': 'on'})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Product.objects.filter(name='Intrus').exists())

    def test_sections_add_rename_delete_keep_items(self):
        self.login(self.owner)
        self.client.post(reverse('boutique:section_save', args=[self.shop.slug]), {'name': 'Boissons'})
        section = Section.objects.get(shop=self.shop)
        Product.objects.filter(pk=self.rice.pk).update(section=section)
        self.client.post(reverse('boutique:section_save', args=[self.shop.slug]), {'name': 'Liquides', 'pk': section.pk})
        section.refresh_from_db()
        self.assertEqual(section.name, 'Liquides')
        self.client.post(reverse('boutique:section_delete', args=[self.shop.slug, section.pk]))
        self.assertTrue(Product.objects.filter(pk=self.rice.pk, section__isnull=True).exists())

    def test_toggle_item_and_shop(self):
        self.login(self.owner)
        self.client.post(reverse('boutique:product_toggle', args=[self.shop.slug, self.rice.pk]))
        self.rice.refresh_from_db()
        self.assertFalse(self.rice.is_available)
        self.client.post(reverse('boutique:toggle_open', args=[self.shop.slug]))
        self.shop.refresh_from_db()
        self.assertFalse(self.shop.is_open)

    def test_orders_page_lists_open_then_finished(self):
        order = self.order()
        self.login(self.owner)
        url = reverse('boutique:shop_orders', args=[self.shop.slug])
        self.assertContains(self.client.get(url), order.number)
        order.cancel(by=self.buyer)
        self.assertNotContains(self.client.get(url), order.number)
        self.assertContains(self.client.get(url, {'vue': 'terminees'}), order.number)

    def test_dashboard_without_shop_goes_to_creation(self):
        self.login(self.other)
        self.assertRedirects(self.client.get(reverse('boutique:dashboard')), reverse('boutique:shop_new'))

    def test_admin_queue_counts_shops_to_approve(self):
        from personal.admin_dashboard import _queue
        Shop.objects.create(owner=self.other, name='À valider', address='x')
        row = next(r for r in _queue() if r['label'] == 'Boutiques à valider')
        self.assertEqual(row['count'], 1)


class FollowAndAnnounceTests(Base):
    """Suivre une boutique ; ses articles annoncés arrivent dans le fil de ses abonnés."""

    def follow(self, user=None):
        self.login(user or self.buyer)
        return self.client.post(reverse('boutique:shop_follow', args=[self.shop.slug]))

    def announce(self, product):
        self.login(self.owner)
        return self.client.post(reverse('boutique:product_announce', args=[self.shop.slug, product.pk]))

    def feed(self, user):
        self.login(user)
        return self.client.get('/feed/?tab=feed', follow=True).content.decode()

    def test_follow_and_unfollow(self):
        from .models import ShopFollow
        self.follow()
        self.assertTrue(ShopFollow.objects.filter(shop=self.shop, user=self.buyer).exists())
        html = self.client.get(self.shop.get_absolute_url()).content.decode()
        self.assertIn('aria-pressed="true"', html)
        self.follow()
        self.assertFalse(ShopFollow.objects.exists())

    def test_owner_and_anonymous_cannot_follow(self):
        from .models import ShopFollow
        self.follow(self.owner)
        self.client.logout()
        self.client.post(reverse('boutique:shop_follow', args=[self.shop.slug]))
        self.assertFalse(ShopFollow.objects.exists())

    def test_announced_product_reaches_followers_only(self):
        self.follow(self.buyer)
        self.announce(self.rice)
        from post.models import Post
        post = Post.objects.get(shop_product=self.rice)
        self.assertEqual(post.author, self.owner)
        html = self.feed(self.buyer)
        self.assertIn('pc-product', html)
        self.assertIn(self.rice.get_absolute_url(), html)
        self.assertNotIn(self.rice.get_absolute_url(), self.feed(self.other))

    def test_one_announcement_per_product_per_day(self):
        from post.models import Post
        self.announce(self.rice)
        self.announce(self.rice)
        self.announce(self.oil)
        self.assertEqual(Post.objects.filter(shop_product=self.rice).count(), 1)
        self.assertEqual(Post.objects.filter(shop_product__shop=self.shop).count(), 2)

    def test_only_the_owner_announces(self):
        from post.models import Post
        self.login(self.other)
        r = self.client.post(reverse('boutique:product_announce', args=[self.shop.slug, self.rice.pk]))
        self.assertEqual(r.status_code, 404)
        self.assertFalse(Post.objects.exists())

    def test_nothing_announced_before_approval_or_when_withdrawn(self):
        from post.models import Post
        self.rice.is_available = False
        self.rice.save()
        self.announce(self.rice)
        self.shop.is_approved = False
        self.shop.save()
        self.announce(self.oil)
        self.assertFalse(Post.objects.exists())

    def test_new_product_is_announced_when_asked(self):
        from post.models import Post
        self.login(self.owner)
        url = reverse('boutique:product_new', args=[self.shop.slug])
        self.client.post(url, {'name': 'Café', 'price': 9000, 'is_available': 'on', 'announce': '1'})
        self.client.post(url, {'name': 'Thé', 'price': 5000, 'is_available': 'on'})
        self.assertTrue(Post.objects.filter(shop_product__name='Café').exists())
        self.assertFalse(Post.objects.filter(shop_product__name='Thé').exists())

    def test_text_is_escaped(self):
        from post.models import Post
        self.rice.name = '<script>alert(1)</script>Riz'
        self.rice.save()
        self.announce(self.rice)
        self.assertNotIn('<script>', Post.objects.get().body)

    def test_merchant_can_link_a_shop_product_to_a_post(self):
        from post.products import user_products
        refs = [p['ref'] for p in user_products(self.owner)]
        self.assertIn(f'boutique:{self.rice.pk}', refs)
        self.assertEqual([p for p in user_products(self.other) if p['kind'] == 'boutique'], [])

    def test_deleting_the_product_keeps_the_post(self):
        from post.models import Post
        self.announce(self.rice)
        self.rice.delete()
        self.assertIsNone(Post.objects.get().shop_product)


class ServiceTests(Base):
    """Un service se prend sur place : tarif à l'unité, liste au choix, ni panier ni stock."""

    def setUp(self):
        super().setUp()
        self.game = Product.objects.create(
            shop=self.shop, name='Jeux PS4', price=1000, kind=Product.SERVICE, price_unit='15 min',
            options_title='Jeux disponibles', stock=1)
        for i, name in enumerate(['Call of Duty', '2K25', 'Gran Turismo Sport'], 1):
            ProductOption.objects.create(product=self.game, name=name, position=i)

    def test_price_label_and_options(self):
        self.assertEqual(self.game.price_label, f'{self.game.formatted_price} / 15 min')
        self.assertEqual([c.name for c in self.game.option_list], ['Call of Duty', '2K25', 'Gran Turismo Sport'])
        self.assertEqual(self.rice.price_label, self.rice.formatted_price)

    def test_service_ignores_stock(self):
        self.game.stock = 0
        self.assertTrue(self.game.in_stock)
        self.assertFalse(self.game.low_stock)
        self.assertFalse(self.game.orderable)
        self.assertTrue(self.rice.orderable)

    def test_service_cannot_go_to_the_cart(self):
        self.login(self.buyer)
        self.add(self.game)
        self.assertFalse(CartLine.objects.filter(product=self.game).exists())
        self.add(self.rice)
        self.assertTrue(CartLine.objects.filter(product=self.rice).exists())

    def test_pages_show_the_service_clearly(self):
        self.login(self.buyer)
        html = self.client.get(self.game.get_absolute_url()).content.decode()
        self.assertIn('/ 15 min', html)
        self.assertIn('Jeux disponibles', html)
        self.assertIn('<span class="bq-pick__name">Gran Turismo Sport</span>', html)
        self.assertIn('bq-onsite', html)
        self.assertNotIn('en stock', html)
        self.assertNotIn(reverse('boutique:cart_add', args=[self.shop.slug, self.game.pk]), html)
        shop = self.client.get(self.shop.get_absolute_url()).content.decode()
        self.assertIn('Sur place', shop)
        self.assertNotIn(reverse('boutique:cart_add', args=[self.shop.slug, self.game.pk]), shop)
        self.assertIn(reverse('boutique:cart_add', args=[self.shop.slug, self.rice.pk]), shop)

    def test_form_saves_a_service_without_stock(self):
        self.login(self.owner)
        self.client.post(reverse('boutique:product_new', args=[self.shop.slug]), {
            'kind': 'service', 'name': 'Impression', 'price': 500, 'price_unit': 'la page', 'stock': 7,
            'options_title': 'Formats', 'new_name_0': 'A4', 'new_name_3': ' A3 ', 'new_name_4': '', 'is_available': 'on'})
        p = Product.objects.get(name='Impression')
        self.assertTrue(p.is_service)
        self.assertIsNone(p.stock)
        self.assertEqual([c.name for c in p.option_list], ['A4', 'A3'])

    def test_article_turned_into_service_leaves_carts(self):
        self.login(self.buyer)
        self.add(self.rice)
        self.login(self.owner)
        self.client.post(reverse('boutique:product_edit', args=[self.shop.slug, self.rice.pk]), {
            'kind': 'service', 'name': 'Riz', 'price': 10000, 'is_available': 'on'})
        self.assertFalse(CartLine.objects.filter(product=self.rice).exists())

    def test_announced_service_shows_its_unit(self):
        from post.models import Post
        from post.products import shop_product_payload
        self.login(self.owner)
        self.client.post(reverse('boutique:product_announce', args=[self.shop.slug, self.game.pk]))
        self.assertIn('/ 15 min', Post.objects.get(shop_product=self.game).body)
        payload = shop_product_payload(self.game)
        self.assertTrue(payload['available'])
        self.assertIn('/ 15 min', payload['price'])
        self.assertEqual(payload['cta'], 'Voir')


class HoursTests(Base):
    """Horaires choisis jour par jour : résumé regroupé, formulaire, ancien texte libre."""

    def payload(self, **extra):
        data = {'name': 'Épicerie Test', 'category': self.shop.category, 'address': 'Centre', 'currency': 'MGA',
                'offers_pickup': 'on', 'delivery_fee': '0', 'min_order': '0'}
        data.update(extra)
        return data

    def test_summary_groups_days(self):
        from boutique.models import hours_summary
        week = {str(i): ['07:00', '19:00'] for i in range(6)}
        self.assertEqual(hours_summary(week), 'Lun–Sam 7h–19h')
        week['6'] = ['08:30', '12:00']
        self.assertEqual(hours_summary(week), 'Lun–Sam 7h–19h · Dim 8h30–12h')
        self.assertEqual(hours_summary({str(i): ['00:00', '23:59'] for i in range(7)}), 'Tous les jours 0h–23h59')
        self.assertEqual(hours_summary({'0': ['08:00', '12:00'], '2': ['08:00', '12:00']}), 'Lun 8h–12h · Mer 8h–12h')
        self.assertEqual(hours_summary({}), '')

    def test_old_free_text_shows_until_hours_are_chosen(self):
        self.shop.opening_hours = 'Lun-Sam 8h a 18h'
        self.shop.save()
        self.assertEqual(self.shop.hours_display, 'Lun-Sam 8h a 18h')
        self.login(self.owner)
        url = reverse('boutique:shop_edit', args=[self.shop.slug])
        self.assertContains(self.client.get(url), 'Lun-Sam 8h a 18h')
        data = self.payload(day_0='1', open_0='08:00', close_0='18:00', day_1='1', open_1='08:00', close_1='18:00',
                            open_2='09:00', close_2='10:00')            # mercredi non coché : ignoré
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.shop.refresh_from_db()
        self.assertEqual(self.shop.hours, {'0': ['08:00', '18:00'], '1': ['08:00', '18:00']})
        self.assertEqual(self.shop.opening_hours, '')
        self.assertEqual(self.shop.hours_display, 'Lun–Mar 8h–18h')
        page = self.client.get(self.shop.get_absolute_url())
        self.assertContains(page, '<span class="bq-openings__days">Lun–Mar</span>')
        self.assertContains(page, '<span class="bq-openings__times">8h – 18h</span>')

    def test_hours_lines_and_tidied_free_text(self):
        from boutique.models import tidy_hours_text
        self.assertEqual(tidy_hours_text('07H00 - 20H00'), '7h – 20h')
        self.assertEqual(tidy_hours_text('08:00-18:30'), '8h – 18h30')
        self.assertEqual(tidy_hours_text('24h/24'), '24h/24')
        self.assertEqual(tidy_hours_text('8 heures à 20 heures'), '8 heures à 20 heures')
        self.shop.opening_hours = '07H00 - 20H00'
        self.assertEqual(self.shop.hours_lines, [{'days': '', 'times': '7h – 20h'}])
        self.shop.hours = {str(i): ['07:00', '19:00'] for i in range(6)} | {'6': ['08:30', '12:00']}
        self.assertEqual(self.shop.hours_lines, [{'days': 'Lun–Sam', 'times': '7h – 19h'},
                                                 {'days': 'Dim', 'times': '8h30 – 12h'}])
        self.shop.hours, self.shop.opening_hours = {}, ''
        self.assertEqual(self.shop.hours_lines, [])

    def test_bad_hours_are_refused(self):
        self.login(self.owner)
        url = reverse('boutique:shop_edit', args=[self.shop.slug])
        for bad in ({'open_0': '', 'close_0': '18:00'}, {'open_0': '25:00', 'close_0': '18:00'}, {'open_0': '08:00', 'close_0': '08:00'}):
            response = self.client.post(url, self.payload(day_0='1', **bad))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, 'Lundi :')
        self.shop.refresh_from_db()
        self.assertEqual(self.shop.hours, {})

    def test_unticking_every_day_clears_hours(self):
        self.shop.hours = {'0': ['08:00', '18:00']}
        self.shop.save()
        self.login(self.owner)
        self.client.post(reverse('boutique:shop_edit', args=[self.shop.slug]), self.payload())
        self.shop.refresh_from_db()
        self.assertEqual(self.shop.hours, {})


class ChoiceCardsTests(Base):
    """Liste au choix : chaque élément a un nom et une image, montrés en cartes sous la fiche."""

    def png(self, name='jeu.png'):
        import io
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        buf = io.BytesIO()
        Image.new('RGB', (30, 40), (20, 120, 110)).save(buf, 'PNG')
        return SimpleUploadedFile(name, buf.getvalue(), content_type='image/png')

    def data(self, **extra):
        base = {'kind': 'article', 'name': 'Riz', 'price': 10000, 'options_title': 'Variétés', 'is_available': 'on'}
        base.update(extra)
        return base

    def test_add_rename_picture_and_remove(self):
        self.login(self.owner)
        url = reverse('boutique:product_edit', args=[self.shop.slug, self.rice.pk])
        self.assertEqual(self.client.post(url, self.data(new_name_0='Parfumé', new_image_0=self.png(), new_name_1='Rouge')).status_code, 302)
        first, second = self.rice.option_list
        self.assertEqual((first.name, second.name), ('Parfumé', 'Rouge'))
        self.assertTrue(first.image)
        self.assertFalse(second.image)
        html = self.client.get(self.rice.get_absolute_url()).content.decode()
        self.assertIn('Variétés', html)
        self.assertIn(first.image.url, html)
        self.assertIn('<span class="bq-pick__name">Rouge</span>', html)
        # renommer le premier, donner une image au second, puis retirer le premier
        self.client.post(url, self.data(**{f'opt_name_{first.pk}': 'Parfumé long', f'opt_name_{second.pk}': 'Rouge',
                                           f'opt_image_{second.pk}': self.png('rouge.png')}))
        first.refresh_from_db(); second.refresh_from_db()
        self.assertEqual(first.name, 'Parfumé long')
        self.assertTrue(first.image)            # l'image reste quand on n'en envoie pas d'autre
        self.assertTrue(second.image)
        self.client.post(url, self.data(**{f'opt_name_{first.pk}': 'Parfumé long', f'opt_del_{first.pk}': '1',
                                           f'opt_name_{second.pk}': 'Rouge'}))
        self.assertEqual([c.name for c in self.rice.option_list], ['Rouge'])

    def test_a_file_that_is_not_an_image_is_refused_but_the_name_is_kept(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.login(self.owner)
        url = reverse('boutique:product_edit', args=[self.shop.slug, self.rice.pk])
        fake = SimpleUploadedFile('jeu.png', b'pas une image', content_type='image/png')
        self.client.post(url, self.data(new_name_0='Parfumé', new_image_0=fake))
        choice = self.rice.option_list[0]
        self.assertEqual(choice.name, 'Parfumé')
        self.assertFalse(choice.image)

    def test_another_shop_cannot_touch_the_list(self):
        choice = ProductOption.objects.create(product=self.rice, name='Parfumé')
        self.login(self.other)
        url = reverse('boutique:product_edit', args=[self.shop.slug, self.rice.pk])
        self.assertIn(self.client.post(url, self.data(**{f'opt_name_{choice.pk}': 'Piraté'})).status_code, (403, 404))
        choice.refresh_from_db()
        self.assertEqual(choice.name, 'Parfumé')

    def test_form_without_list_fields_leaves_the_list_alone(self):
        ProductOption.objects.create(product=self.rice, name='Parfumé')
        self.login(self.owner)
        self.client.post(reverse('boutique:product_edit', args=[self.shop.slug, self.rice.pk]), self.data())
        self.assertEqual([c.name for c in self.rice.option_list], ['Parfumé'])


class MarketplaceShopsTests(Base):
    """Les boutiques apparaissent sur la page du Bazar, au-dessus des annonces."""

    def test_shops_show_on_the_bazar_page(self):
        url = reverse('bazar:index')
        page = self.client.get(url)
        self.assertContains(page, 'bazar-shops-row')
        self.assertContains(page, 'Épicerie Test')
        self.assertContains(page, self.shop.get_absolute_url())

    def test_search_and_listing_filters(self):
        url = reverse('bazar:index')
        self.assertContains(self.client.get(url, {'q': 'riz'}), 'Épicerie Test')          # par un article
        self.assertNotContains(self.client.get(url, {'q': 'introuvable'}), 'bazar-shops-row')
        for params in ({'cat': 'vehicules'}, {'type': 'location'}, {'pmax': '5000'}, {'verified': '1'}):
            self.assertNotContains(self.client.get(url, params), 'bazar-shops-row', msg_prefix=str(params))

    def test_hidden_shops_stay_out(self):
        self.shop.is_approved = False
        self.shop.save()
        self.assertNotContains(self.client.get(reverse('bazar:index')), 'bazar-shops-row')


class ShopReviewTests(Base):
    """Avis sur une boutique : un par membre, modifiable ; la boutique répond ; la modération masque."""

    def review(self, user, rating=5, comment='Très bien', **extra):
        self.login(user)
        return self.client.post(reverse('boutique:shop_review', args=[self.shop.slug]),
                                {'rating': rating, 'comment': comment, **extra})

    def test_a_member_reviews_once_and_can_change_it(self):
        from .models import ShopReview
        self.review(self.buyer, 4, 'Bon accueil')
        self.review(self.buyer, 2, 'Finalement déçu')
        review = ShopReview.objects.get(shop=self.shop)
        self.assertEqual((review.rating, review.comment), (2, 'Finalement déçu'))
        # la boutique n'est prévenue qu'une fois, au premier avis
        self.assertEqual(Notification.objects.filter(target=self.owner).count(), 1)

    def test_rating_is_required_and_bounded(self):
        from .models import ShopReview
        for bad in ('', '0', '6', 'abc'):
            self.review(self.buyer, bad)
        self.assertFalse(ShopReview.objects.exists())

    def test_owner_cannot_review_their_own_shop_and_visitors_must_log_in(self):
        from .models import ShopReview
        self.review(self.owner)
        self.assertFalse(ShopReview.objects.exists())
        self.client.logout()
        r = self.client.post(reverse('boutique:shop_review', args=[self.shop.slug]), {'rating': 5})
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r.url)
        self.assertFalse(ShopReview.objects.exists())

    def test_average_shows_on_shop_and_directories(self):
        self.review(self.buyer, 5)
        self.review(self.other, 4, '')
        self.assertEqual(self.shop.rating, {'avg': 4.5, 'count': 2})
        page = self.client.get(self.shop.get_absolute_url())
        self.assertContains(page, 'Très bien')
        self.assertContains(page, 'bq-rating')
        self.assertContains(self.client.get(reverse('boutique:index')), 'bq-rating')
        self.assertContains(self.client.get(reverse('bazar:index')), 'bazar-shop-rating')

    def test_delivered_order_marks_the_review(self):
        order = self.order({self.soap: 1})
        Order.objects.filter(pk=order.pk).update(status=Order.DELIVERED)
        self.review(self.buyer)
        self.review(self.other, 3, 'Jamais commandé')
        page = self.client.get(self.shop.get_absolute_url())
        self.assertContains(page, 'A commandé ici', count=1)

    def test_shop_replies_and_only_the_shop(self):
        from .models import ShopReview
        self.review(self.buyer)
        review = ShopReview.objects.get()
        url = reverse('boutique:shop_review_reply', args=[self.shop.slug, review.pk])
        self.login(self.other)
        self.assertEqual(self.client.post(url, {'reply': 'Intrus'}).status_code, 404)
        self.login(self.owner)
        before = review.updated_at
        self.client.post(url, {'reply': 'Merci beaucoup'})
        review.refresh_from_db()
        self.assertEqual(review.reply, 'Merci beaucoup')
        self.assertEqual(review.updated_at, before)
        self.assertTrue(Notification.objects.filter(target=self.buyer).exists())
        self.assertContains(self.client.get(self.shop.get_absolute_url()), 'Merci beaucoup')

    def test_author_deletes_and_moderation_hides(self):
        from .models import ShopReview
        self.review(self.buyer, 1, 'Arnaque totale')
        ShopReview.objects.update(is_hidden=True)
        self.login(self.other)
        self.assertNotContains(self.client.get(self.shop.get_absolute_url()), 'Arnaque totale')
        self.assertEqual(Shop.objects.get(pk=self.shop.pk).rating['count'], 0)
        self.review(self.buyer, delete='1')
        self.assertFalse(ShopReview.objects.exists())

    def test_reviews_and_shops_can_be_reported(self):
        from post.models import Report
        from .models import ShopReview
        self.review(self.buyer)
        self.login(self.other)
        for ct, pk in (('shop_review', ShopReview.objects.get().pk), ('shop', self.shop.pk)):
            r = self.client.post(reverse('post:report-content'), {'ct': ct, 'object_id': pk, 'reason': 'false'})
            self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Report.objects.count(), 2)


class ProductPhotosTests(Base):
    """Un article peut porter plusieurs photos : la principale et jusqu'à quatre autres."""

    def png(self, name='photo.png', color=(200, 30, 30)):
        import io
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image
        buf = io.BytesIO()
        Image.new('RGB', (60, 40), color).save(buf, 'PNG')
        return SimpleUploadedFile(name, buf.getvalue(), content_type='image/png')

    def save(self, **extra):
        self.login(self.owner)
        return self.client.post(reverse('boutique:product_edit', args=[self.shop.slug, self.rice.pk]),
                                {'kind': 'article', 'name': 'Riz', 'price': 10000, 'stock': 5, 'is_available': 'on', **extra})

    def test_extra_photos_are_saved_lightened_and_shown(self):
        r = self.save(image=self.png('face.png'), photos=[self.png('dos.png'), self.png('detail.png')])
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        self.rice.refresh_from_db()
        self.assertTrue(self.rice.image.name.endswith('.webp'))
        self.assertEqual(self.rice.photos.count(), 2)
        self.assertTrue(all(p.image.name.endswith('.webp') for p in self.rice.photos.all()))
        self.assertEqual(len(self.rice.gallery), 3)
        page = self.client.get(self.rice.get_absolute_url())
        self.assertContains(page, 'aria-label="Photo ', count=3)

    def test_one_photo_shows_no_thumbnails(self):
        self.save(image=self.png())
        self.assertNotContains(self.client.get(self.rice.get_absolute_url()), 'data-bq-thumbs')

    def test_without_main_photo_the_first_extra_takes_its_place(self):
        self.save(photos=[self.png('a.png'), self.png('b.png')])
        self.rice.refresh_from_db()
        self.assertTrue(self.rice.image)
        self.assertEqual(self.rice.photos.count(), 1)
        self.assertEqual(self.client.get(self.rice.get_absolute_url()).status_code, 200)

    def test_limit_and_removal(self):
        from .models import ProductPhoto
        self.save(image=self.png('face.png'), photos=[self.png(f'p{i}.png') for i in range(6)])
        self.assertEqual(self.rice.photos.count(), ProductPhoto.MAX_PER_PRODUCT)
        first = self.rice.photos.first()
        self.save(**{f'photo_del_{first.pk}': '1'})
        self.assertEqual(self.rice.photos.count(), ProductPhoto.MAX_PER_PRODUCT - 1)
        self.assertFalse(ProductPhoto.objects.filter(pk=first.pk).exists())

    def test_a_fake_photo_is_refused_without_losing_the_others(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        fake = SimpleUploadedFile('virus.png', b'pas une image', content_type='image/png')
        self.save(image=self.png('face.png'), photos=[fake, self.png('vraie.png')])
        self.assertEqual(self.rice.photos.count(), 1)

    def test_new_article_form_loads_its_script(self):
        self.login(self.owner)
        r = self.client.get(reverse('boutique:product_new', args=[self.shop.slug]))
        self.assertContains(r, 'js/boutique')
        self.assertContains(r, 'name="photos"')
