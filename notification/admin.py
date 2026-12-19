from django.contrib import admin

from django.contrib import admin

from notification.models import Notification

class NotificationAdmin(admin.ModelAdmin):
    list_filter = ['content_type',]
    list_display = ['target', 'content_type', 'timestamp']
    search_fields = ['target__username',]
    readonly_fields = []
    raw_id_fields = ['target', 'from_user']
    date_hierarchy = 'timestamp'

    class Meta:
        model = Notification


admin.site.register(Notification, NotificationAdmin)







from notification.models import DeviceToken


@admin.register(DeviceToken)
class DeviceTokenAdmin(admin.ModelAdmin):
    list_display = ('user', 'platform', 'sandbox', 'created', 'updated')
    list_filter = ('platform', 'sandbox')
    search_fields = ('user__username', 'user__email', 'token')
    raw_id_fields = ('user',)
