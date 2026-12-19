from django.contrib import admin
from django.utils import timezone

from stories.models import Story


@admin.register(Story)
class StoryAdmin(admin.ModelAdmin):
    list_display   = ('user', 'story_type', 'apercu', 'created_at', 'expires_at', 'en_ligne')
    list_filter    = ('story_type', 'created_at')
    search_fields  = ('user__username', 'caption')
    raw_id_fields  = ('user',)
    date_hierarchy = 'created_at'
    ordering       = ('-created_at',)
    list_select_related = ('user',)

    @admin.display(description='Légende')
    def apercu(self, obj):
        return (obj.caption or '')[:60]

    @admin.display(description='En ligne', boolean=True)
    def en_ligne(self, obj):
        return bool(obj.expires_at and obj.expires_at > timezone.now())
