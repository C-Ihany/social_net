"""Boutiques du Bazar, côté acheteur : annuaire, boutique, panier, commande, suivi.
Le suivi d'une commande (order_detail, order_action) sert aussi au commerçant."""
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.contenttypes.models import ContentType
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Avg, Count, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from regions import REGION_LABELS

from .forms import CheckoutForm
from .models import Cart, CartLine, Order, OrderError, OrderEvent, OrderLine, Product, Shop, ShopFollow, ShopReview

logger = logging.getLogger(__name__)
PAGE_SIZE = 24
REVIEWS_SHOWN = 10
# Note moyenne et nombre d'avis visibles, pour les cartes de boutique
_SHOP_REVIEW = Q(reviews__is_hidden=False, reviews__product__isnull=True)
RATING = {'rating_avg': Avg('reviews__rating', filter=_SHOP_REVIEW),
          'n_reviews': Count('reviews', filter=_SHOP_REVIEW, distinct=True)}


def notify(target, from_user, text, url, obj):
    """Notification (cloche + push). Ne casse jamais la vue."""
    if target is None or (from_user is not None and target.pk == from_user.pk):
        return
    try:
        from notification.models import Notification, PushSubscription
        Notification.objects.create(
            target=target, from_user=from_user, verb=text[:255], redirect_url=url,
            content_type=ContentType.objects.get_for_model(obj), object_id=str(obj.pk))
        PushSubscription.send_notification(target, _('Vazimba Boutiques'), text[:160], url)
    except Exception:
        logger.exception('boutique : notification')


def visible_shop(request, slug):
    """Une boutique publiée, ou la sienne même si elle n'est pas encore publiée."""
    shop = get_object_or_404(Shop.objects.select_related('owner'), slug=slug)
    if request.user.is_authenticated and shop.owner_id == request.user.pk:
        return shop
    # Compte du commerçant supprimé (désactivé) : sa boutique disparaît avec lui
    if not shop.is_visible or not shop.owner.is_active:
        raise Http404()
    return shop


def cart_summary(user, shop):
    """Le panier du membre dans cette boutique : lignes, quantités, total. Écarte ce qui n'est plus vendable."""
    empty = {'lines': [], 'count': 0, 'subtotal': 0, 'formatted_subtotal': '', 'cart': None}
    if not user.is_authenticated:
        return empty
    cart = Cart.objects.filter(user=user, shop=shop).first()
    if cart is None:
        return empty
    lines = []
    for line in cart.lines.select_related('product'):
        p = line.product
        if p.shop_id != shop.pk or not p.in_stock:
            line.delete()
            continue
        if line.quantity > p.max_quantity:
            line.quantity = p.max_quantity
            line.save(update_fields=['quantity'])
        lines.append(line)
    from regions import format_money
    subtotal = sum((l.line_total for l in lines), 0)
    return {'lines': lines, 'count': sum(l.quantity for l in lines), 'subtotal': subtotal,
            'formatted_subtotal': format_money(subtotal, shop.currency), 'cart': cart}


# ── Annuaire ──────────────────────────────────────────────────────────────────

def marketplace_shops(q='', region='', near_q=None, limit=12):
    """Les boutiques à montrer sur la page du Bazar, au-dessus des annonces : mêmes mot
    cherché et pays que les annonces. Celles qui prennent des commandes passent d'abord."""
    shops = (Shop.objects.filter(is_approved=True, is_active=True, owner__is_active=True)
             .annotate(n_products=Count('products', filter=Q(products__is_available=True), distinct=True), **RATING)
             .order_by('-is_open', '-created_at'))
    if q:
        shops = shops.filter(Q(name__icontains=q) | Q(description__icontains=q) | Q(address__icontains=q)
                             | Q(products__name__icontains=q, products__is_available=True)).distinct()
    if region:
        from regions import filter_codes
        shops = shops.filter(region__in=filter_codes(region))
    if near_q is not None:
        shops = shops.filter(near_q)
    return list(shops[:limit])


def index(request):
    q = (request.GET.get('q') or '').strip()[:80]
    cat = request.GET.get('cat', '')
    country = request.GET.get('pays', '')
    shops = (Shop.objects.filter(is_approved=True, is_active=True, owner__is_active=True)
             .annotate(n_products=Count('products', filter=Q(products__is_available=True), distinct=True),
                       n_followers=Count('followers', distinct=True), **RATING)
             .order_by('-is_open', '-created_at'))
    if q:
        shops = shops.filter(Q(name__icontains=q) | Q(description__icontains=q) | Q(address__icontains=q)
                             | Q(products__name__icontains=q, products__is_available=True)).distinct()
    if cat in dict(Shop.CATEGORY_CHOICES):
        shops = shops.filter(category=cat)
    else:
        cat = ''
    if country:
        from regions import filter_codes
        shops = shops.filter(region__in=filter_codes(country))
    page = Paginator(shops, PAGE_SIZE).get_page(request.GET.get('page'))
    used = set(Shop.objects.filter(is_approved=True, is_active=True, owner__is_active=True).values_list('category', flat=True))
    used_regions = sorted(
        {(r, REGION_LABELS.get(r, r)) for r in
         Shop.objects.filter(is_approved=True, is_active=True, owner__is_active=True).exclude(region='').values_list('region', flat=True)},
        key=lambda x: str(x[1]))
    return render(request, 'boutique/index.html', {
        'page_obj': page, 'q': q, 'cat': cat, 'country': country,
        'categories': [(c, l, Shop.CATEGORY_ICONS.get(c, 'storefront')) for c, l in Shop.CATEGORY_CHOICES if c in used],
        'countries': used_regions,
        'my_shops': request.user.is_authenticated and Shop.objects.filter(owner=request.user).exists(),
    })


def review_context(request, shop, product, is_owner):
    """Les avis à montrer sous une boutique (product=None) ou sous un article."""
    show_all = request.GET.get('avis') == 'tous'
    qs = shop.reviews.filter(product=product)
    reviews = list(qs.filter(is_hidden=False).select_related('author')[:200 if show_all else REVIEWS_SHOWN + 1])
    more_reviews = not show_all and len(reviews) > REVIEWS_SHOWN
    reviews = reviews if show_all else reviews[:REVIEWS_SHOWN]
    buyers = set(Order.objects.filter(shop=shop, status=Order.DELIVERED, customer_id__in=[r.author_id for r in reviews])
                 .values_list('customer_id', flat=True))
    for r in reviews:
        r.verified = r.author_id in buyers
    my_review = (qs.filter(author=request.user).first()
                 if request.user.is_authenticated and not is_owner else None)
    target = product or shop
    return {
        'reviews': reviews, 'more_reviews': more_reviews, 'my_review': my_review, 'stars': ShopReview.RATINGS,
        'can_review': request.user.is_authenticated and not is_owner,
        'review_rating': target.rating, 'review_product': product,
        'review_url': (reverse('boutique:product_review', args=[shop.slug, product.pk]) if product
                       else reverse('boutique:shop_review', args=[shop.slug])),
    }


# ── Boutique et article ───────────────────────────────────────────────────────

def shop_detail(request, slug):
    shop = visible_shop(request, slug)
    is_owner = request.user.is_authenticated and shop.owner_id == request.user.pk
    if not is_owner:
        shop.increment_views()
    q = (request.GET.get('q') or '').strip()[:80]
    products = shop.products.filter(is_available=True).select_related('section')
    if q:
        products = products.filter(Q(name__icontains=q) | Q(description__icontains=q))
    groups, current = [], None
    for p in products:
        if current is None or current['section'] != p.section:
            current = {'section': p.section, 'products': []}
            groups.append(current)
        current['products'].append(p)
    groups.sort(key=lambda g: g['section'] is None)      # les articles sans rayon à la fin
    summary = cart_summary(request.user, shop)
    in_cart = {l.product_id: l.quantity for l in summary['lines']}
    for g in groups:
        for p in g['products']:
            p.in_cart = in_cart.get(p.pk, 0)
    return render(request, 'boutique/shop.html', {
        **review_context(request, shop, None, is_owner),
        'shop': shop, 'groups': groups, 'q': q, 'is_owner': is_owner, 'cart': summary,
        'followers_count': shop.followers.count(),
        'is_following': (request.user.is_authenticated
                         and shop.followers.filter(user=request.user).exists()),
        'cart_can_add': request.user.is_authenticated and not is_owner and shop.can_order,
        'has_sections': any(g['section'] for g in groups),
    })


@login_required
@require_POST
def shop_follow(request, slug):
    """Suivre / ne plus suivre une boutique : ses articles annoncés arrivent dans le fil."""
    shop = visible_shop(request, slug)
    if shop.owner_id == request.user.pk:
        return redirect(shop.get_absolute_url())
    existing = ShopFollow.objects.filter(shop=shop, user=request.user)
    if existing.exists():
        existing.delete()
        messages.info(request, _('Vous ne suivez plus cette boutique.'))
    else:
        ShopFollow.objects.get_or_create(shop=shop, user=request.user)
        messages.success(request, _('Vous suivez cette boutique : ses nouveautés apparaîtront dans votre fil.'))
    return redirect(shop.get_absolute_url())


@login_required
@require_POST
def shop_review(request, slug, pk=None):
    """Donner ou modifier son avis sur une boutique, ou sur un de ses articles (pk) :
    un seul avis par membre et par boutique, un seul par membre et par article."""
    shop = visible_shop(request, slug)
    product = get_object_or_404(Product, pk=pk, shop=shop, is_available=True) if pk else None
    back = (product or shop).get_absolute_url() + '#avis'
    if shop.owner_id == request.user.pk:
        return redirect(back)
    if request.POST.get('delete'):
        ShopReview.objects.filter(shop=shop, product=product, author=request.user).delete()
        messages.info(request, _('Votre avis est supprimé.'))
        return redirect(back)
    try:
        rating = int(request.POST.get('rating') or 0)
    except ValueError:
        rating = 0
    if rating not in ShopReview.RATINGS:
        messages.error(request, _('Choisissez une note de 1 à 5 étoiles.'))
        return redirect(back)
    comment = (request.POST.get('comment') or '').strip()[:ShopReview.MAX_LENGTH]
    review, created = ShopReview.objects.update_or_create(
        shop=shop, product=product, author=request.user, defaults={'rating': rating, 'comment': comment})
    if created:
        notify(shop.owner, request.user,
               _('%(name)s a laissé un avis (%(n)s/5) sur « %(s)s ».') % {
                   'name': request.user.username, 'n': rating, 's': (product or shop).name}, back, shop)
        messages.success(request, _('Merci, votre avis est publié.'))
    else:
        messages.success(request, _('Votre avis est mis à jour.'))
    return redirect(back)


@login_required
@require_POST
def shop_review_reply(request, slug, pk):
    """La boutique répond à un avis (réponse vide = réponse retirée)."""
    shop = get_object_or_404(Shop, slug=slug, owner=request.user)
    review = get_object_or_404(ShopReview, pk=pk, shop=shop)
    reply = (request.POST.get('reply') or '').strip()[:ShopReview.MAX_LENGTH]
    first = bool(reply) and not review.reply
    review.reply = reply
    review.replied_at = timezone.now() if reply else None
    # update() : la date de l'avis (updated_at) ne doit pas bouger quand la boutique répond
    ShopReview.objects.filter(pk=review.pk).update(reply=review.reply, replied_at=review.replied_at)
    back = (review.product or shop).get_absolute_url() + '#avis'
    if first:
        notify(review.author, request.user,
               _('« %(s)s » a répondu à votre avis.') % {'s': shop.name}, back, shop)
    messages.success(request, _('Réponse enregistrée.') if reply else _('Réponse retirée.'))
    return redirect(back)


def product_detail(request, slug, pk):
    shop = visible_shop(request, slug)
    product = get_object_or_404(Product.objects.select_related('section'), pk=pk, shop=shop)
    is_owner = request.user.is_authenticated and shop.owner_id == request.user.pk
    if not product.is_available and not is_owner:
        raise Http404()
    summary = cart_summary(request.user, shop)
    in_cart = next((l.quantity for l in summary['lines'] if l.product_id == product.pk), 0)
    others = shop.products.filter(is_available=True).exclude(pk=product.pk)
    if product.section_id:
        others = others.filter(section_id=product.section_id)
    return render(request, 'boutique/product.html', {
        **review_context(request, shop, product, is_owner),
        'shop': shop, 'product': product, 'is_owner': is_owner, 'cart': summary, 'in_cart': in_cart,
        'others': others[:6], 'quantities': range(1, max(1, min(product.max_quantity, 20)) + 1),
    })


# ── Panier ────────────────────────────────────────────────────────────────────

def _wants_json(request):
    return request.headers.get('X-Requested-With') == 'XMLHttpRequest'


@login_required
@require_POST
def cart_add(request, slug, pk):
    shop = visible_shop(request, slug)
    product = get_object_or_404(Product, pk=pk, shop=shop)
    error = None
    if shop.owner_id == request.user.pk:
        error = _('Vous ne pouvez pas commander dans votre propre boutique.')
    elif not shop.can_order:
        error = _('Cette boutique ne prend pas de commande pour le moment.')
    elif product.is_service:
        error = _('Ce service se prend sur place, à la boutique : il ne se commande pas en ligne.')
    elif not product.in_stock:
        error = _('Cet article n\'est plus disponible.')
    if error is None:
        try:
            qty = max(1, min(99, int(request.POST.get('quantity', 1))))
        except (TypeError, ValueError):
            qty = 1
        cart, _created = Cart.objects.get_or_create(user=request.user, shop=shop)
        line, created = CartLine.objects.get_or_create(cart=cart, product=product, defaults={'quantity': 0})
        wanted = qty if request.POST.get('set') else line.quantity + qty
        line.quantity = min(wanted, product.max_quantity)
        line.save(update_fields=['quantity'])
        cart.save(update_fields=['updated_at'])
        capped = wanted > line.quantity
    if _wants_json(request):
        if error:
            return JsonResponse({'ok': False, 'error': error}, status=400)
        summary = cart_summary(request.user, shop)
        return JsonResponse({'ok': True, 'count': summary['count'], 'subtotal': summary['formatted_subtotal'],
                             'quantity': line.quantity, 'capped': capped})
    if error:
        messages.error(request, error)
    elif capped:
        messages.info(request, _('Quantité limitée au stock disponible.'))
    else:
        messages.success(request, _('« %(name)s » est dans votre panier.') % {'name': product.name})
    back = request.POST.get('next', '')
    if back.startswith('/bazar/boutiques/') and '//' not in back:
        return redirect(back)
    return redirect('boutique:shop', slug=shop.slug)


@login_required
def cart_view(request, slug):
    shop = visible_shop(request, slug)
    summary = cart_summary(request.user, shop)
    below_min = bool(shop.min_order and summary['subtotal'] < shop.min_order)
    return render(request, 'boutique/cart.html', {'shop': shop, 'cart': summary, 'below_min': below_min})


@login_required
@require_POST
def cart_update(request, slug, pk):
    shop = visible_shop(request, slug)
    line = get_object_or_404(CartLine, pk=pk, cart__user=request.user, cart__shop=shop)
    try:
        qty = int(request.POST.get('quantity', 0))
    except (TypeError, ValueError):
        qty = line.quantity
    if qty <= 0:
        line.delete()
    else:
        line.quantity = min(qty, line.product.max_quantity)
        line.save(update_fields=['quantity'])
    return redirect('boutique:cart', slug=shop.slug)


# ── Commande ──────────────────────────────────────────────────────────────────

@login_required
def checkout(request, slug):
    shop = visible_shop(request, slug)
    summary = cart_summary(request.user, shop)
    if not summary['lines']:
        messages.info(request, _('Votre panier est vide.'))
        return redirect('boutique:shop', slug=shop.slug)
    if shop.owner_id == request.user.pk:
        messages.error(request, _('Vous ne pouvez pas commander dans votre propre boutique.'))
        return redirect('boutique:shop', slug=shop.slug)
    if not shop.can_order:
        messages.error(request, _('Cette boutique ne prend pas de commande pour le moment.'))
        return redirect('boutique:shop', slug=shop.slug)
    if shop.min_order and summary['subtotal'] < shop.min_order:
        messages.error(request, _('Commande minimum : %(m)s.') % {'m': shop.formatted_min_order})
        return redirect('boutique:cart', slug=shop.slug)

    initial = {'customer_name': request.user.username,
               'customer_phone': getattr(request.user, 'phone_number', '') or ''}
    last = Order.objects.filter(customer=request.user).first()
    if last:
        initial.update({'customer_name': last.customer_name, 'customer_phone': last.customer_phone})
        last_delivery = Order.objects.filter(customer=request.user).exclude(delivery_address='').first()
        if last_delivery:
            initial['delivery_address'] = last_delivery.delivery_address

    if request.method == 'POST':
        form = CheckoutForm(request.POST, shop=shop)
        if form.is_valid():
            with transaction.atomic():
                order = form.save(commit=False)
                order.customer, order.shop, order.currency = request.user, shop, shop.currency
                order.subtotal = summary['subtotal']
                order.delivery_fee = shop.delivery_fee if order.is_delivery else 0
                order.total = order.subtotal + order.delivery_fee
                if not order.is_delivery:
                    order.delivery_address = ''
                order.save()
                OrderLine.objects.bulk_create([
                    OrderLine(order=order, product=l.product, name=l.product.name, unit_price=l.product.price,
                              ordered_quantity=l.quantity, quantity=l.quantity, line_total=l.line_total)
                    for l in summary['lines']])
                OrderEvent.objects.create(order=order, status=Order.PENDING, by=request.user)
                summary['cart'].delete()
            notify(shop.owner, request.user,
                   _('Nouvelle commande %(n)s pour %(s)s (%(t)s)') % {'n': order.number, 's': shop.name, 't': order.formatted_total},
                   order.get_absolute_url(), order)
            messages.success(request, _('Commande %(n)s envoyée. La boutique vérifie la disponibilité des articles.') % {'n': order.number})
            return redirect('boutique:order', number=order.number)
    else:
        form = CheckoutForm(initial=initial, shop=shop)
    from regions import format_money
    return render(request, 'boutique/checkout.html', {
        'shop': shop, 'cart': summary, 'form': form,
        'total_delivery': format_money(summary['subtotal'] + shop.delivery_fee, shop.currency),
    })


@login_required
def my_orders(request):
    orders = (Order.objects.filter(customer=request.user).select_related('shop').prefetch_related('lines'))
    page = Paginator(orders, 20).get_page(request.GET.get('page'))
    carts = [c for c in Cart.objects.filter(user=request.user).select_related('shop')
             .annotate(n=Count('lines')).filter(n__gt=0) if c.shop.is_visible]
    return render(request, 'boutique/my_orders.html', {'page_obj': page, 'carts': carts})


def _order_for(request, number):
    """La commande et le rôle de qui la regarde : 'customer' ou 'shop'. 404 pour tout autre."""
    order = get_object_or_404(Order.objects.select_related('shop', 'shop__owner', 'customer'), number=number)
    if order.shop.owner_id == request.user.pk:
        return order, 'shop'
    if order.customer_id == request.user.pk:
        return order, 'customer'
    raise Http404()


@login_required
def order_detail(request, number):
    order, role = _order_for(request, number)
    lines = list(order.lines.all())
    return render(request, 'boutique/order.html', {
        'order': order, 'role': role, 'lines': lines, 'shop': order.shop,
        'events': order.events.select_related('by'),
        'partial': order.partial_summary() if order.status in (Order.PARTIAL, Order.WAITING) else None,
        'can_review': role == 'shop' and order.status in Order.SHOP_REVIEW,
        'can_cancel': role == 'customer' and order.status in Order.CUSTOMER_CANCEL,
        'can_refuse': role == 'shop' and order.status in (Order.SHOP_REVIEW | {Order.CONFIRMED, Order.READY}),
        'next_step': order.next_step if role == 'shop' else None,
        'can_receive': role == 'customer' and order.status == Order.SHIPPING,
    })


@login_required
@require_POST
def order_action(request, number):
    order, role = _order_for(request, number)
    action = request.POST.get('action', '')
    user, url = request.user, order.get_absolute_url()
    ctx = {'n': order.number, 's': order.shop.name}
    try:
        if role == 'shop':
            if action == 'review':
                availability = {}
                for line in order.lines.all():
                    raw = request.POST.get(f'available_{line.pk}')
                    if raw is not None:
                        availability[line.pk] = raw
                status = order.review(availability, by=user, note=request.POST.get('shop_note', ''))
                if status == Order.CONFIRMED:
                    notify(order.customer, user, _('%(s)s a confirmé votre commande %(n)s : tout est disponible.') % ctx, url, order)
                    messages.success(request, _('Commande confirmée. Le client est prévenu.'))
                elif status == Order.PARTIAL:
                    notify(order.customer, user, _('Commande %(n)s : %(s)s n\'a pas tout en rayon. À vous de choisir la suite.') % ctx, url, order)
                    messages.success(request, _('Le client est prévenu : il choisit de prendre ce qui est disponible, d\'attendre ou d\'annuler.'))
                else:
                    notify(order.customer, user, _('%(s)s ne peut pas honorer votre commande %(n)s.') % ctx, url, order)
                    messages.info(request, _('Commande refusée : aucun article n\'était disponible.'))
            elif action == 'refuse':
                order.cancel(by=user, note=request.POST.get('reason', ''), refused=True)
                notify(order.customer, user, _('%(s)s ne peut pas honorer votre commande %(n)s.') % ctx, url, order)
                messages.info(request, _('Commande refusée. Le client est prévenu.'))
            elif action == 'advance':
                step = request.POST.get('to', '')
                order.advance(step, by=user)
                text = {
                    Order.READY: _('Votre commande %(n)s est prête chez %(s)s.'),
                    Order.SHIPPING: _('Votre commande %(n)s est partie en livraison.'),
                    Order.DELIVERED: _('Votre commande %(n)s est marquée comme remise. Merci !'),
                }[step] % ctx
                notify(order.customer, user, text, url, order)
            else:
                raise OrderError(_('Action inconnue.'))
        else:
            owner = order.shop.owner
            if action == 'accept':
                order.accept_partial(by=user)
                notify(owner, user, _('Commande %(n)s : le client prend les articles disponibles.') % ctx, url, order)
                messages.success(request, _('C\'est noté : votre commande est confirmée avec les articles disponibles.'))
            elif action == 'wait':
                order.wait_for_all(by=user)
                notify(owner, user, _('Commande %(n)s : le client attend que tout soit disponible.') % ctx, url, order)
                messages.success(request, _('C\'est noté : la boutique vous préviendra quand tout sera disponible.'))
            elif action == 'cancel':
                order.cancel(by=user, note=request.POST.get('reason', ''))
                notify(owner, user, _('Commande %(n)s annulée par le client.') % ctx, url, order)
                messages.info(request, _('Commande annulée.'))
            elif action == 'received':
                order.advance(Order.DELIVERED, by=user)
                notify(owner, user, _('Commande %(n)s : le client confirme la réception.') % ctx, url, order)
                messages.success(request, _('Merci, réception confirmée.'))
            else:
                raise OrderError(_('Action inconnue.'))
    except OrderError as e:
        messages.error(request, str(e))
    return redirect(url)


# ── Partage dans son fil ──────────────────────────────────────────────────────

@login_required
@require_POST
def share_to_feed(request, slug):
    """Partage une boutique, un de ses rayons ou un de ses articles dans le fil du membre."""
    from post.sharing import share_in_feed, share_response
    from .models import Section
    shop = visible_shop(request, slug)
    if not shop.is_visible:
        return JsonResponse({'ok': False, 'error': _('Cette boutique n’est pas encore publiée.')}, status=400)
    kind = request.POST.get('kind', 'shop')
    ident = request.POST.get('id') or ''
    ident = int(ident) if ident.isdigit() else 0
    if kind == 'product':
        product = get_object_or_404(Product, pk=ident, shop=shop, is_available=True)
        return share_response(*share_in_feed(
            request.user, product.get_absolute_url(), '%s — %s' % (product.name, product.price_label),
            product.image, shop_product=product))
    if kind == 'rayon':
        section = get_object_or_404(Section, pk=ident, shop=shop)
        first = section.products.filter(is_available=True).exclude(image='').exclude(image__isnull=True).first()
        return share_response(*share_in_feed(
            request.user, '%s#rayon-%d' % (shop.get_absolute_url(), section.pk),
            _('Rayon « %(r)s » de la boutique %(s)s') % {'r': section.name, 's': shop.name},
            first.image if first else shop.logo))
    return share_response(*share_in_feed(
        request.user, shop.get_absolute_url(), _('Boutique %(s)s') % {'s': shop.name}, shop.banner or shop.logo))
