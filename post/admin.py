from django.contrib import admin
from django.urls import NoReverseMatch, reverse
from django.utils.html import format_html
from django.utils.text import Truncator

from post.models import Post, Comment, Hashtag, Continent, Country, Follow, PostMedia, Report

admin.site.register(Continent)
admin.site.register(Country)


@admin.register(Follow)
class FollowAdmin(admin.ModelAdmin):
    list_display  = ('follower', 'followed', 'created')
    search_fields = ('follower__username', 'followed__username')
    raw_id_fields = ('follower', 'followed')
    date_hierarchy = 'created'


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    list_display   = ('extrait', 'author', 'status', 'post_type', 'group', 'is_pinned', 'created_at')
    list_filter    = ('status', 'post_type', 'is_pinned', 'created_at')
    search_fields  = ('title', 'body', 'author__username', 'author__email')
    raw_id_fields  = ('author', 'group', 'lieu', 'annonce', 'menu_item')
    date_hierarchy = 'created_at'
    ordering       = ('-created_at',)
    list_per_page  = 50
    list_select_related = ('author', 'group')
    actions        = ('unpublish', 'publish')

    @admin.display(description='Publication')
    def extrait(self, obj):
        text = obj.title or obj.snippet or obj.body or ''
        return Truncator(text).chars(70) or f'(sans texte) n° {obj.pk}'

    @admin.action(description='Retirer du site (repasser en brouillon)')
    def unpublish(self, request, queryset):
        n = queryset.update(status='draft')
        self.message_user(request, f'{n} publication(s) retirée(s) du site.')

    @admin.action(description='Remettre en ligne')
    def publish(self, request, queryset):
        n = queryset.update(status='published')
        self.message_user(request, f'{n} publication(s) remise(s) en ligne.')


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    list_display   = ('extrait', 'author', 'post', 'created_at')
    search_fields  = ('body', 'author__username')
    raw_id_fields  = ('author', 'post', 'parent')
    date_hierarchy = 'created_at'
    ordering       = ('-created_at',)
    list_per_page  = 50
    list_select_related = ('author', 'post')

    @admin.display(description='Commentaire')
    def extrait(self, obj):
        return Truncator(obj.body or '').chars(80)


@admin.register(Hashtag)
class HashtagAdmin(admin.ModelAdmin):
    list_display  = ('tag', 'count')
    search_fields = ('tag',)
    ordering      = ('-count',)

@admin.register(PostMedia)
class PostMediaAdmin(admin.ModelAdmin):
    list_display  = ('id', 'post', 'media_type', 'order', 'file')
    list_filter   = ('media_type',)
    raw_id_fields = ('post',)


class ReportedTypeFilter(admin.SimpleListFilter):
    """Filtre « type de contenu » des signalements : seulement les types réellement signalés."""
    title = 'type de contenu signalé'
    parameter_name = 'type'

    def lookups(self, request, model_admin):
        from django.contrib.contenttypes.models import ContentType
        ids = Report.objects.order_by().values_list('content_type_id', flat=True).distinct()
        return sorted(((str(ct.pk), str(ct.model_class()._meta.verbose_name).capitalize() if ct.model_class() else ct.model)
                       for ct in ContentType.objects.filter(pk__in=ids)), key=lambda x: x[1])

    def queryset(self, request, queryset):
        return queryset.filter(content_type_id=self.value()) if self.value() else queryset


@admin.register(Report)
class ReportAdmin(admin.ModelAdmin):
    list_display   = ('id', 'reporter', 'cible', 'reason', 'status', 'created_at')
    list_select_related = ('reporter', 'content_type')
    ordering       = ('-created_at',)
    list_filter    = ('status', 'reason', ReportedTypeFilter)
    search_fields  = ('reporter__username',)
    readonly_fields = ('reporter', 'content_type', 'object_id', 'reason', 'comment', 'created_at')
    date_hierarchy = 'created_at'
    actions        = ['takedown_and_suspend', 'takedown_only', 'mark_reviewed', 'mark_dismissed']

    @admin.display(description='Contenu signalé')
    def cible(self, obj):
        """Lien direct vers le contenu signalé dans l'administration."""
        label = f'{obj.content_type.name.capitalize()} n° {obj.object_id}'
        try:
            url = reverse(
                f'admin:{obj.content_type.app_label}_{obj.content_type.model}_change',
                args=[obj.object_id],
            )
        except NoReverseMatch:
            return label
        return format_html('<a href="{}">{}</a>', url, label)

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
