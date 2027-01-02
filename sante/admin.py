"""Administration : uniquement la vérification des professionnels. Les dossiers patients,
consultations, documents et rendez-vous n'y figurent pas : l'administration du site ne lit
pas de données de santé."""
from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext as _

from .models import Practitioner
from .services import notify, send_verified_email


def notify_verified(pro, by_user=None, request=None):
    """La fiche vient d'être vérifiée : e-mail de félicitations, cloche et notification."""
    send_verified_email(pro, request)
    return notify(pro.user, by_user,
                  _('Votre fiche professionnelle est vérifiée : elle est visible dans l\'annuaire Santé et ouverte aux rendez-vous.'),
                  reverse('sante:dashboard'), pro)


@admin.register(Practitioner)
class PractitionerAdmin(admin.ModelAdmin):
    list_display = ('display_name', 'speciality', 'country', 'city', 'licence_number', 'is_verified', 'is_active', 'created_at')
    list_filter = ('is_verified', 'is_active', 'speciality')
    list_editable = ('is_verified',)
    search_fields = ('display_name', 'user__username', 'user__email', 'licence_number', 'city')
    raw_id_fields = ('user',)
    readonly_fields = ('justificatif', 'created_at', 'updated_at')
    exclude = ('licence_document',)
    actions = ['verify']

    @admin.display(description='Justificatif')
    def justificatif(self, obj):
        if not obj.pk or not obj.licence_document:
            return '—'
        return format_html('<a href="{}" target="_blank" rel="noopener">Ouvrir le justificatif</a>',
                           reverse('sante:licence', args=[obj.pk]))

    def save_model(self, request, obj, form, change):
        was = bool(change and obj.pk and Practitioner.objects.filter(pk=obj.pk, is_verified=True).exists())
        super().save_model(request, obj, form, change)
        if obj.is_verified and not was:
            notify_verified(obj, request.user, request)

    @admin.action(description='Vérifier (publier dans l\'annuaire)')
    def verify(self, request, queryset):
        pros = list(queryset.filter(is_verified=False).select_related('user'))
        queryset.update(is_verified=True)
        for pro in pros:
            notify_verified(pro, request.user, request)
        self.message_user(request, f'{len(pros)} fiche(s) vérifiée(s).')
