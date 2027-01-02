from django.contrib import admin

from django.db.models import Count
from django.utils.html import format_html

from .models import Group, GroupMembership, Page


class GroupMembershipInline(admin.TabularInline):
    model = GroupMembership
    extra = 0
    raw_id_fields = ('user',)


class PageProgramInline(admin.TabularInline):
    """Grille des programmes d'une chaîne de télévision ou d'une radio."""
    from .models import PageProgram as model
    extra = 0
    fields = ('weekday', 'start', 'end', 'title', 'description')


@admin.register(Group)
class GroupAdmin(admin.ModelAdmin):
    """Les groupes seulement : les pages ont leur propre rubrique (PageAdmin)."""
    list_display = ('name', 'creator', 'category', 'privacy', 'member_count', 'created_at')
    list_filter = ('category', 'privacy', 'created_at')
    search_fields = ('name', 'description', 'creator__username')
    prepopulated_fields = {'slug': ('name',)}
    raw_id_fields = ('creator',)
    inlines = [GroupMembershipInline]

    def get_queryset(self, request):
        return super().get_queryset(request).filter(kind=Group.KIND_GROUP)


@admin.register(Page)
class PageAdmin(admin.ModelAdmin):
    list_display = ('name', 'is_official', 'creator', 'category', 'followers', 'publications', 'comments_open', 'created_at', 'on_site')
    list_filter = ('category', 'comments_open', 'created_at')
    search_fields = ('name', 'description', 'slug', 'creator__username', 'creator__email')
    raw_id_fields = ('creator',)
    readonly_fields = ('created_at', 'on_site')
    date_hierarchy = 'created_at'
    fields = ('name', 'slug', 'is_official', 'description', 'avatar', 'cover', 'creator', 'category', 'region',
              'comments_open', 'post_signature', 'stream_kind', 'stream_url', 'tz', 'created_at', 'on_site')
    inlines = [GroupMembershipInline, PageProgramInline]

    def get_queryset(self, request):
        return (super().get_queryset(request).filter(kind=Group.KIND_PAGE)
                .annotate(_followers=Count('memberships', distinct=True),
                          _posts=Count('posts', distinct=True)))

    def save_model(self, request, obj, form, change):
        obj.kind = Group.KIND_PAGE
        obj.privacy = Group.PUBLIC
        super().save_model(request, obj, form, change)
        # Le créateur administre sa page (comme à la création depuis le site).
        GroupMembership.objects.get_or_create(
            group=obj, user=obj.creator, defaults={'role': GroupMembership.ADMIN})

    @admin.display(description='Abonnés', ordering='_followers')
    def followers(self, obj):
        return obj._followers

    @admin.display(description='Publications', ordering='_posts')
    def publications(self, obj):
        return obj._posts

    @admin.display(description='Sur le site')
    def on_site(self, obj):
        if not obj.pk:
            return '—'
        return format_html('<a href="{}" target="_blank" rel="noopener">Voir la page</a>', obj.get_absolute_url())


@admin.register(GroupMembership)
class GroupMembershipAdmin(admin.ModelAdmin):
    list_display = ('user', 'group', 'role', 'joined_at')
    list_filter = ('role', 'joined_at')
    search_fields = ('user__username', 'group__name')
    raw_id_fields = ('user', 'group')


from .models import GroupEvent


@admin.register(GroupEvent)
class GroupEventAdmin(admin.ModelAdmin):
    list_display   = ('title', 'group', 'organizer', 'event_date', 'location')
    search_fields  = ('title', 'group__name', 'organizer__username')
    raw_id_fields  = ('group', 'organizer')
    date_hierarchy = 'event_date'
