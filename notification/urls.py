from django.urls import path
from . import views

app_name = 'notification'

urlpatterns = [
    path('push/key/',         views.vapid_public_key,      name='push-key'),
    path('push/subscribe/',   views.push_subscribe,        name='push-subscribe'),
    path('push/unsubscribe/', views.push_unsubscribe,      name='push-unsubscribe'),
    path('push/device/',        views.device_register,   name='device-register'),
    path('push/device/remove/', views.device_unregister, name='device-unregister'),
    path('counts/',           views.unread_counts,         name='unread-counts'),
    path('read/<int:pk>/',    views.mark_read,             name='mark-read'),
    path('seen/',             views.mark_seen,             name='mark-seen'),
    path('journal/',          views.notification_journal,  name='journal'),
    path('preferences/',      views.preferences,           name='preferences'),
    path('sourdine/',         views.mute_thread,           name='mute'),
]
