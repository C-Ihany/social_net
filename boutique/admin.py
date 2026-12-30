"""Administration des boutiques : validation des boutiques, regard sur les articles et commandes."""
from django.contrib import admin
from django.utils.translation import gettext as _

from .models import ProductOption, Order, OrderLine, Product, ProductPhoto, Section, Shop, ShopFollow, ShopReview
from .views import notify


def notify_approved(shop, by_user=None):
    notify(shop.owner, by_user,
           _('Votre boutique « %(s)s » est validée : elle est visible de tous dans le Bazar.') % {'s': shop.name},
           shop.get_absolute_url(), shop)


@admin.register(Shop)
class ShopAdmin(admin.ModelAdmin):
    list_display = ('name', 'owner', 'category', 'region', 'is_approved', 'is_active', 'is_open', 'created_at')
    list_filter = ('is_approved', 'is_active', 'category')
    list_editable = ('is_approved',)
    search_fields = ('name', 'owner__username', 'owner__email', 'address', 'phone')
    raw_id_fields = ('owner',)
    readonly_fields = ('slug', 'views_count', 'created_at', 'updated_at')
    actions = ['approve']

    def save_model(self, request, obj, form, change):
        was = bool(change and obj.pk and Shop.objects.filter(pk=obj.pk, is_approved=True).exists())
        super().save_model(request, obj, form, change)
        if obj.is_approved and not was:
            notify_approved(obj, request.user)

    @admin.action(description='Valider (publier dans le Bazar)')
    def approve(self, request, queryset):
        shops = list(queryset.filter(is_approved=False).select_related('owner'))
        queryset.update(is_approved=True)
        for shop in shops:
            notify_approved(shop, request.user)
        self.message_user(request, f'{len(shops)} boutique(s) validée(s).')


class ProductOptionInline(admin.TabularInline):
    model = ProductOption
    extra = 0


class ProductPhotoInline(admin.TabularInline):
    model = ProductPhoto
    extra = 0


@admin.register(ShopReview)
class ShopReviewAdmin(admin.ModelAdmin):
    list_display = ('shop', 'product', 'author', 'rating', 'is_hidden', 'updated_at')
    list_filter = ('is_hidden', 'rating')
    list_editable = ('is_hidden',)
    search_fields = ('shop__name', 'author__username', 'comment', 'reply')
    raw_id_fields = ('shop', 'product', 'author')


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    inlines = [ProductOptionInline, ProductPhotoInline]
    list_display = ('name', 'shop', 'section', 'price', 'stock', 'is_available', 'created_at')
    list_filter = ('is_available',)
    search_fields = ('name', 'shop__name')
    raw_id_fields = ('shop', 'section')


@admin.register(Section)
class SectionAdmin(admin.ModelAdmin):
    list_display = ('name', 'shop', 'order')
    search_fields = ('name', 'shop__name')
    raw_id_fields = ('shop',)


class OrderLineInline(admin.TabularInline):
    model = OrderLine
    extra = 0
    can_delete = False
    fields = ('name', 'unit_price', 'ordered_quantity', 'available', 'quantity', 'line_total')
    readonly_fields = fields


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ('number', 'shop', 'customer', 'status', 'mode', 'total', 'currency', 'created_at')
    list_filter = ('status', 'mode')
    search_fields = ('number', 'shop__name', 'customer__username', 'customer_phone')
    raw_id_fields = ('customer', 'shop')
    readonly_fields = ('number', 'subtotal', 'delivery_fee', 'total', 'currency', 'created_at',
                       'confirmed_at', 'ready_at', 'delivered_at', 'closed_at')
    inlines = [OrderLineInline]


@admin.register(ShopFollow)
class ShopFollowAdmin(admin.ModelAdmin):
    list_display = ('shop', 'user', 'created')
    raw_id_fields = ('shop', 'user')
    search_fields = ('shop__name', 'user__username')
