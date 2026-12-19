from django.urls import path
from . import views

urlpatterns = [
    path('sw.js',         views.service_worker, name='service-worker'),
    path('manifest.json', views.manifest,        name='manifest'),
    path('offline/',      views.offline,         name='offline'),
    path('.well-known/apple-app-site-association', views.apple_app_site_association, name='apple-app-site-association'),
    path('.well-known/assetlinks.json', views.assetlinks, name='assetlinks'),
]
