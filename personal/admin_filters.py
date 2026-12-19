"""Filtres de liste partagés par les pages d'administration."""
from django.contrib import admin


class RegionFilter(admin.SimpleListFilter):
    """Filtre « pays » : affiche le nom du pays (et non son code), et seulement
    les pays réellement présents dans la liste."""
    title = 'pays'
    parameter_name = 'region'

    def lookups(self, request, model_admin):
        from regions import REGION_LABELS
        codes = (
            model_admin.get_queryset(request)
            .exclude(region='').exclude(region__isnull=True)
            .order_by().values_list('region', flat=True).distinct()
        )
        return sorted(((c, str(REGION_LABELS.get(c, c))) for c in codes), key=lambda x: x[1].lower())

    def queryset(self, request, queryset):
        return queryset.filter(region=self.value()) if self.value() else queryset
