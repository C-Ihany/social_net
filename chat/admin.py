from django.contrib import admin
from django.core.paginator import Paginator
from django.core.cache import cache

from chat.models import PrivateChatRoom, RoomChatMessage, UnreadChatRoomMessages

class PrivateChatRoomAdmin(admin.ModelAdmin):
	list_display = ['id','user1', 'user2', ]
	search_fields = ['id', 'user1__username', 'user2__username','user1__email', 'user2__email', ]
	readonly_fields = ['id',]

	class Meta:
		model = PrivateChatRoom


admin.site.register(PrivateChatRoom, PrivateChatRoomAdmin)


# Resource: http://masnun.rocks/2017/03/20/django-admin-expensive-count-all-queries/
class CachingPaginator(Paginator):
	def _get_count(self):
		if not hasattr(self, "_count"):
			self._count = None
		if self._count is None:
			try:
				key = "adm:{0}:count".format(hash(self.object_list.query.__str__()))
				self._count = cache.get(key, -1)
				if self._count == -1:
					self._count = super().count
					cache.set(key, self._count, 3600)
			except:
				self._count = len(self.object_list)
			return self._count

	count = property(_get_count)


class RoomChatMessageAdmin(admin.ModelAdmin):
	list_filter = ["timestamp", 'encrypted']
	list_display = ['room',  'user', 'content',"timestamp"]
	search_fields = ['user__username','content']
	readonly_fields = ['id', "user", "room", "timestamp"]

	show_full_result_count = False
	paginator = CachingPaginator

	class Meta:
		model = RoomChatMessage


admin.site.register(RoomChatMessage, RoomChatMessageAdmin)



class UnreadChatRoomMessagesAdmin(admin.ModelAdmin):
    list_display = ['room','user', 'count' ]
    search_fields = ['room__user1__username', 'room__user2__username', ]
    readonly_fields = ['id',]

    class Meta:
        model = UnreadChatRoomMessages


admin.site.register(UnreadChatRoomMessages, UnreadChatRoomMessagesAdmin)












# ── Conversations de groupe ──────────────────────────────────────────────────
# (on gère ici le groupe et ses membres ; le contenu des messages n'est pas exposé)
from chat.group_models import GroupChat, GroupChatMember


class GroupChatMemberInline(admin.TabularInline):
    model = GroupChatMember
    extra = 0
    fields = ('user', 'is_admin', 'joined_at')
    readonly_fields = ('joined_at',)
    autocomplete_fields = ()
    raw_id_fields = ('user',)


@admin.register(GroupChat)
class GroupChatAdmin(admin.ModelAdmin):
    list_display = ('name', 'creator', 'nb_membres', 'created_at')
    search_fields = ('name', 'creator__username', 'memberships__user__username')
    readonly_fields = ('created_at',)
    raw_id_fields = ('creator',)
    inlines = [GroupChatMemberInline]

    @admin.display(description='membres')
    def nb_membres(self, obj):
        return obj.memberships.count()
