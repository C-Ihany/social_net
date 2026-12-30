from django.urls import path

from ZOOT.ratelimit import ratelimit

from . import views, views_gerer

app_name = 'boutique'

# Les adresses fixes passent avant « <slug>/ » ; Shop.save() refuse ces mots comme adresse de boutique.
urlpatterns = [
    path('',                         views.index,      name='index'),
    path('mes-commandes/',           views.my_orders,  name='my_orders'),
    path('commande/<str:number>/',   views.order_detail, name='order'),
    path('commande/<str:number>/action/', ratelimit('120/h')(views.order_action), name='order_action'),

    # Espace du commerçant
    path('ma-boutique/',             views_gerer.dashboard,   name='dashboard'),
    path('ouvrir/',                  ratelimit('10/h')(views_gerer.shop_form), name='shop_new'),
    path('<slug:slug>/gerer/',                 views_gerer.products,     name='products'),
    path('<slug:slug>/gerer/boutique/',        views_gerer.shop_form,    name='shop_edit'),
    path('<slug:slug>/gerer/ouverture/',       views_gerer.toggle_open,  name='toggle_open'),
    path('<slug:slug>/gerer/commandes/',       views_gerer.orders,       name='shop_orders'),
    path('<slug:slug>/gerer/rayons/',          views_gerer.section_save, name='section_save'),
    path('<slug:slug>/gerer/rayons/<int:pk>/supprimer/', views_gerer.section_delete, name='section_delete'),
    path('<slug:slug>/gerer/article/',         ratelimit('200/h')(views_gerer.product_form), name='product_new'),
    path('<slug:slug>/gerer/article/<int:pk>/', views_gerer.product_form,  name='product_edit'),
    path('<slug:slug>/gerer/article/<int:pk>/vente/', views_gerer.product_toggle, name='product_toggle'),
    path('<slug:slug>/gerer/article/<int:pk>/supprimer/', views_gerer.product_delete, name='product_delete'),
    path('<slug:slug>/gerer/article/<int:pk>/annoncer/', ratelimit('40/h')(views_gerer.product_announce), name='product_announce'),

    # Boutique publique, panier, commande
    path('<slug:slug>/',                       views.shop_detail,    name='shop'),
    path('<slug:slug>/suivre/',                ratelimit('60/h')(views.shop_follow), name='shop_follow'),
    path('<slug:slug>/avis/',                  ratelimit('20/h')(views.shop_review), name='shop_review'),
    path('<slug:slug>/avis/<int:pk>/repondre/', ratelimit('60/h')(views.shop_review_reply), name='shop_review_reply'),
    path('<slug:slug>/article/<int:pk>/',      views.product_detail, name='product'),
    path('<slug:slug>/article/<int:pk>/avis/', ratelimit('20/h')(views.shop_review), name='product_review'),
    path('<slug:slug>/partager/',              ratelimit('20/h')(views.share_to_feed), name='share'),
    path('<slug:slug>/panier/',                views.cart_view,      name='cart'),
    path('<slug:slug>/panier/ajouter/<int:pk>/', ratelimit('300/h')(views.cart_add), name='cart_add'),
    path('<slug:slug>/panier/ligne/<int:pk>/', views.cart_update,    name='cart_update'),
    path('<slug:slug>/commander/',             ratelimit('20/h')(views.checkout), name='checkout'),
]
