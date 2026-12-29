"""Boutiques du Bazar, côté commerçant : ma boutique, mes rayons et articles, mes commandes."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from regions import currency_for_user

from .forms import ProductForm, ShopForm
from django.utils import timezone
from django.utils.html import escape

from .models import Order, Product, ProductOption, ProductPhoto, Section, Shop

MAX_SHOPS = 5
MAX_PRODUCTS = 1000
MAX_SECTIONS = 40
MAX_CHOICES = 40      # éléments de la liste au choix d'un article
OPEN_ORDERS = [Order.PENDING, Order.PARTIAL, Order.WAITING, Order.CONFIRMED, Order.READY, Order.SHIPPING]


def own_shop(request, slug):
    return get_object_or_404(Shop, slug=slug, owner=request.user)


def _auto_approved(user):
    """Un vendeur déjà vérifié par Vazimba dans le Bazar n'attend pas une seconde validation."""
    verif = getattr(user, 'seller_verification', None)
    return bool(verif and verif.is_approved)


@login_required
def dashboard(request):
    shops = list(Shop.objects.filter(owner=request.user).annotate(
        n_products=Count('products', distinct=True),
        n_todo=Count('orders', filter=Q(orders__status__in=[Order.PENDING, Order.WAITING, Order.CONFIRMED,
                                                             Order.READY, Order.SHIPPING]), distinct=True)))
    if not shops:
        return redirect('boutique:shop_new')
    if len(shops) == 1 and not request.GET.get('toutes'):
        return redirect('boutique:products', slug=shops[0].slug)
    return render(request, 'boutique/gerer/dashboard.html', {'shops': shops, 'can_add': len(shops) < MAX_SHOPS})


@login_required
def shop_form(request, slug=None):
    shop = own_shop(request, slug) if slug else None
    if shop is None and Shop.objects.filter(owner=request.user).count() >= MAX_SHOPS:
        messages.error(request, _('Vous avez atteint le nombre maximum de boutiques.'))
        return redirect('boutique:dashboard')
    if request.method == 'POST':
        form = ShopForm(request.POST, request.FILES, instance=shop)
        if form.is_valid():
            new = shop is None
            shop = form.save(commit=False)
            if new:
                shop.owner = request.user
                shop.is_approved = _auto_approved(request.user)
            shop.save()
            if new and shop.is_approved:
                messages.success(request, _('Votre boutique est ouverte. Ajoutez vos articles.'))
            elif new:
                messages.success(request, _('Boutique créée. Ajoutez vos articles : elle sera visible de tous dès que Vazimba l\'aura validée.'))
            else:
                messages.success(request, _('Boutique mise à jour.'))
            return redirect('boutique:products', slug=shop.slug)
    else:
        initial = {} if shop else {
            'region': getattr(request.user, 'region', '') or '',
            'currency': currency_for_user(request.user),
            'phone': getattr(request.user, 'phone_number', '') or '',
        }
        form = ShopForm(instance=shop, initial=initial)
    return render(request, 'boutique/gerer/shop_form.html', {'form': form, 'shop': shop, 'tab': 'boutique'})


@login_required
@require_POST
def toggle_open(request, slug):
    shop = own_shop(request, slug)
    shop.is_open = not shop.is_open
    shop.save(update_fields=['is_open', 'updated_at'])
    messages.success(request, _('Boutique ouverte aux commandes.') if shop.is_open
                     else _('Commandes suspendues : votre boutique reste visible.'))
    return redirect('boutique:products', slug=shop.slug)


def _todo_count(shop):
    return shop.orders.filter(status__in=[Order.PENDING, Order.WAITING, Order.CONFIRMED,
                                           Order.READY, Order.SHIPPING]).count()


@login_required
def products(request, slug):
    shop = own_shop(request, slug)
    q = (request.GET.get('q') or '').strip()[:80]
    items = shop.products.select_related('section')
    if q:
        items = items.filter(name__icontains=q)
    page = Paginator(items, 60).get_page(request.GET.get('page'))
    return render(request, 'boutique/gerer/products.html', {
        'shop': shop, 'page_obj': page, 'q': q, 'tab': 'articles',
        'sections': shop.sections.annotate(n=Count('products')),
        'total': shop.products.count(), 'todo': _todo_count(shop),
    })


def announce_product(product, author):
    """Publie l'article dans le fil : une publication du commerçant qui porte la carte de
    l'article. La voient ses amis, ses abonnés et ceux qui suivent la boutique.
    Une annonce par article et par jour ; rien tant que la boutique n'est pas publiée."""
    from post.models import Post
    shop = product.shop
    if not (shop.is_visible and product.is_available):
        return None
    if Post.objects.filter(shop_product=product, post_date=timezone.localdate()).exists():
        return None
    body = f'{escape(product.name)} — {escape(product.price_label)}'
    if product.description:
        text = product.description.strip()
        body += '\n\n' + escape(text[:400] + ('…' if len(text) > 400 else ''))
    post = Post.objects.create(title='', body=body, author=author, shop_product=product)
    if product.image:
        # La photo de l'article devient celle de la publication (copie : supprimer l'un ne casse pas l'autre)
        try:
            import os
            from django.core.files.base import ContentFile
            from post.models import PostMedia
            with product.image.open('rb') as fh:
                data = fh.read()
            media = PostMedia(post=post, media_type='image', order=0)
            media.file.save('boutique-%d%s' % (product.pk, os.path.splitext(product.image.name)[1] or '.jpg'),
                            ContentFile(data), save=True)
        except Exception:
            import logging
            logging.getLogger(__name__).exception('boutique : photo de l’annonce')
    return post


@login_required
@require_POST
def product_announce(request, slug, pk):
    shop = own_shop(request, slug)
    product = get_object_or_404(Product, pk=pk, shop=shop)
    if not shop.is_visible:
        messages.error(request, _('Votre boutique n’est pas encore publiée : l’annonce sera possible après sa validation.'))
    elif not product.is_available:
        messages.error(request, _('Remettez d’abord cet article en vente.'))
    elif announce_product(product, request.user):
        messages.success(request, _('Article annoncé : il apparaît dans le fil de vos abonnés.'))
    else:
        messages.info(request, _('Cet article a déjà été annoncé aujourd’hui.'))
    return redirect('boutique:products', slug=shop.slug)


def _choice_image(request, field, name):
    """L'image envoyée pour un élément de la liste, contrôlée ; None si absente ou refusée
    (le commerçant est prévenu, l'élément est gardé sans image)."""
    from django.core.exceptions import ValidationError
    from bazar.uploads import clean_image
    upload = request.FILES.get(field)
    if not upload:
        return None
    try:
        return clean_image(upload)
    except ValidationError as e:
        messages.warning(request, f'{name} : {e.messages[0]}')
        return None


def save_choices(request, product):
    """Enregistre la liste au choix saisie dans la fiche : éléments existants (opt_name_<id>,
    opt_image_<id>, opt_del_<id>) puis nouveaux (new_name_<k>, new_image_<k>)."""
    kept = 0
    for choice in list(product.choices.all()):
        if f'opt_name_{choice.pk}' not in request.POST:      # formulaire sans cette ligne : on n'y touche pas
            kept += 1
            continue
        name = request.POST.get(f'opt_name_{choice.pk}', '').strip()[:80]
        if request.POST.get(f'opt_del_{choice.pk}') or not name:
            choice.delete()
            continue
        image = _choice_image(request, f'opt_image_{choice.pk}', name)
        if image is not None:
            choice.image = image
        choice.name = name
        choice.save()
        kept += 1
    position = (product.choices.order_by('-position').values_list('position', flat=True).first() or 0) + 1
    for k in range(MAX_CHOICES):
        name = request.POST.get(f'new_name_{k}', '').strip()[:80]
        if not name:
            continue
        if kept >= MAX_CHOICES:
            messages.warning(request, _('La liste est limitée à %(n)s éléments.') % {'n': MAX_CHOICES})
            break
        ProductOption.objects.create(product=product, name=name, position=position,
                                     image=_choice_image(request, f'new_image_{k}', name))
        position += 1
        kept += 1


def _promote_first_photo(product):
    """Sans photo principale, la première des autres photos prend sa place : c'est elle
    que montrent les cartes de la boutique."""
    if product.image:
        return
    first = product.photos.first()
    if first:
        product.image = first.image.name
        product.save(update_fields=['image', 'updated_at'])
        first.delete()          # la ligne seulement : le fichier sert maintenant de photo principale


def save_photos(request, product):
    """Photos supplémentaires de la fiche : retire celles qui sont cochées (photo_del_<id>),
    puis range les nouvelles (champ « photos », plusieurs fichiers) dans la limite permise."""
    from bazar.uploads import clean_images
    from post.media_utils import compress_image
    for photo in list(product.photos.all()):
        if request.POST.get(f'photo_del_{photo.pk}'):
            photo.image.delete(save=False)
            photo.delete()
    uploads = request.FILES.getlist('photos')
    if not uploads:
        _promote_first_photo(product)
        return
    room = ProductPhoto.MAX_PER_PRODUCT - product.photos.count()
    if len(uploads) > room:
        messages.warning(request, _('Un article garde au plus %(n)s photos en plus de la principale.') % {
            'n': ProductPhoto.MAX_PER_PRODUCT})
    images, errors = clean_images(uploads, room)
    for error in errors:
        messages.warning(request, error)
    position = (product.photos.order_by('-position').values_list('position', flat=True).first() or 0) + 1
    for image in images:
        ProductPhoto.objects.create(product=product, image=compress_image(image, max_dim=1600), position=position)
        position += 1
    _promote_first_photo(product)


@login_required
def product_form(request, slug, pk=None):
    shop = own_shop(request, slug)
    product = get_object_or_404(Product, pk=pk, shop=shop) if pk else None
    if product is None and shop.products.count() >= MAX_PRODUCTS:
        messages.error(request, _('Vous avez atteint le nombre maximum d\'articles.'))
        return redirect('boutique:products', slug=shop.slug)
    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES, instance=product, shop=shop)
        if form.is_valid():
            item = form.save(commit=False)
            item.shop = shop
            item.save()
            save_choices(request, item)
            save_photos(request, item)
            if item.is_service:           # devenu un service : il sort des paniers
                from .models import CartLine
                CartLine.objects.filter(product=item).delete()
            if product is None and request.POST.get('announce') and announce_product(item, request.user):
                messages.success(request, _('Article enregistré et annoncé à vos abonnés.'))
            else:
                messages.success(request, _('Article enregistré.'))
            if request.POST.get('again'):
                return redirect('boutique:product_new', slug=shop.slug)
            return redirect('boutique:products', slug=shop.slug)
    else:
        section = request.GET.get('rayon')
        form = ProductForm(instance=product, shop=shop,
                           initial={'section': section} if (section and not product) else None)
    return render(request, 'boutique/gerer/product_form.html', {
        'shop': shop, 'form': form, 'product': product, 'tab': 'articles', 'todo': _todo_count(shop),
        'max_photos': ProductPhoto.MAX_PER_PRODUCT,
        'new_choice_slots': range(max(0, MAX_CHOICES - (product.choices.count() if product else 0)))})


@login_required
@require_POST
def product_toggle(request, slug, pk):
    shop = own_shop(request, slug)
    product = get_object_or_404(Product, pk=pk, shop=shop)
    product.is_available = not product.is_available
    product.save(update_fields=['is_available', 'updated_at'])
    back = request.POST.get('next') or ''
    if back.startswith(f'/bazar/boutiques/{shop.slug}/gerer/') and '//' not in back:
        return redirect(back)
    return redirect('boutique:products', slug=shop.slug)


@login_required
@require_POST
def product_delete(request, slug, pk):
    shop = own_shop(request, slug)
    get_object_or_404(Product, pk=pk, shop=shop).delete()
    messages.success(request, _('Article supprimé.'))
    return redirect('boutique:products', slug=shop.slug)


@login_required
@require_POST
def section_save(request, slug):
    shop = own_shop(request, slug)
    name = (request.POST.get('name') or '').strip()[:80]
    pk = request.POST.get('pk')
    if not name:
        messages.error(request, _('Donnez un nom au rayon.'))
    elif pk:
        Section.objects.filter(pk=pk, shop=shop).update(name=name)
    elif shop.sections.count() >= MAX_SECTIONS:
        messages.error(request, _('Vous avez atteint le nombre maximum de rayons.'))
    else:
        Section.objects.create(shop=shop, name=name, order=shop.sections.count())
        messages.success(request, _('Rayon « %(name)s » ajouté.') % {'name': name})
    return redirect('boutique:products', slug=shop.slug)


@login_required
@require_POST
def section_delete(request, slug, pk):
    shop = own_shop(request, slug)
    get_object_or_404(Section, pk=pk, shop=shop).delete()   # les articles restent, sans rayon
    messages.success(request, _('Rayon supprimé. Ses articles sont conservés.'))
    return redirect('boutique:products', slug=shop.slug)


@login_required
def orders(request, slug):
    shop = own_shop(request, slug)
    which = request.GET.get('vue', 'encours')
    qs = shop.orders.select_related('customer').prefetch_related('lines')
    if which == 'terminees':
        qs = qs.filter(status__in=Order.FINAL)
    else:
        which = 'encours'
        qs = qs.filter(status__in=OPEN_ORDERS)
    page = Paginator(qs, 20).get_page(request.GET.get('page'))
    return render(request, 'boutique/gerer/orders.html', {
        'shop': shop, 'page_obj': page, 'vue': which, 'tab': 'commandes', 'todo': _todo_count(shop)})
