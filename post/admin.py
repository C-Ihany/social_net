from django.contrib import admin
from post.models import Post, Continent, Country, Follow, PostMedia, Report

admin.site.register(Post)
admin.site.register(Continent)
admin.site.register(Country)
admin.site.register(Follow)

@admin.register(PostMedia)
class PostMediaAdmin(admin.ModelAdmin):
    list_display  = ('id', 'post', 'media_type', 'order', 'file')
    list_filter   = ('media_type',)
    raw_id_fields = ('post',)


@admin.register(Report)
class ReportAdmin(admin.ModelAdmin):
    list_display   = ('id', 'reporter', 'content_type', 'object_id', 'reason', 'status', 'created_at')
    list_filter    = ('status', 'reason', 'content_type')
    search_fields  = ('reporter__username',)
    readonly_fields = ('reporter', 'content_type', 'object_id', 'reason', 'comment', 'created_at')
    date_hierarchy = 'created_at'
    actions        = ['takedown_and_suspend', 'takedown_only', 'mark_reviewed', 'mark_dismissed']

    def _takedown(self, request, queryset, suspend):
        from django.utils import timezone
        from post.moderation import takedown
        removed = suspended = 0
        for report in queryset:
            r, s = takedown(report, suspend_author=suspend)
            removed += r
            suspended += s
            # Les autres signalements du même contenu sont clos du même coup.
            Report.objects.filter(
                content_type=report.content_type, object_id=report.object_id,
            ).update(status=Report.STATUS_REVIEWED, reviewed_at=timezone.now())
        self.message_user(request, f'{removed} contenu(s) retiré(s), {suspended} compte(s) suspendu(s).')

    def takedown_and_suspend(self, request, queryset):
        self._takedown(request, queryset, suspend=True)
    takedown_and_suspend.short_description = 'Retirer le contenu ET suspendre son auteur'

    def takedown_only(self, request, queryset):
        self._takedown(request, queryset, suspend=False)
    takedown_only.short_description = 'Retirer le contenu (sans suspendre)'

    def mark_reviewed(self, request, queryset):
        from django.utils import timezone
        queryset.update(status='reviewed', reviewed_at=timezone.now())
    mark_reviewed.short_description = 'Marquer comme traité'

    def mark_dismissed(self, request, queryset):
        from django.utils import timezone
        queryset.update(status='dismissed', reviewed_at=timezone.now())
    mark_dismissed.short_description = 'Rejeter le signalement'





























