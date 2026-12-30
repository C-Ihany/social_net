from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.utils import formats, timezone
from django.utils.html import format_html
from personal.admin_filters import RegionFilter
from account.models import Account, PhoneVerification, UserBlock
from django.contrib.auth.models import User



def titled(title):
	"""Filtre de liste standard, avec un intitulé en français (sans toucher au modèle)."""
	class _Titled(admin.FieldListFilter):
		def __new__(cls, *args, **kwargs):
			instance = admin.FieldListFilter.create(*args, **kwargs)
			instance.title = title
			return instance
	return _Titled


class AccountAdminForm(forms.ModelForm):
	class Meta:
		model = Account
		fields = '__all__'
		labels = {
			'username': "Nom d'utilisateur",
			'email': 'Adresse e-mail',
			'profile_image': 'Photo de profil',
			'cover_image': 'Photo de couverture',
			'location': 'Lieu',
			'is_active': 'Compte actif (décocher pour suspendre)',
			'is_admin': 'Administrateur',
			'is_staff': "Accès à l'administration",
			'is_superuser': 'Super-utilisateur (tous les droits)',
		}

	def clean_phone_number(self):
		"""Le numéro est rangé au format E.164 (+261341234567) : c'est sous cette forme que la
		connexion par numéro le cherche. Écrit autrement, il ne serait jamais retrouvé."""
		from account.sms import tidy_phone
		raw = (self.cleaned_data.get('phone_number') or '').strip()
		if not raw:
			return raw
		tidy = tidy_phone(raw)
		if not tidy:
			raise forms.ValidationError("Numéro illisible : écrivez-le avec l'indicatif du pays (+261…, +33…).")
		return tidy


class AccountAdmin(UserAdmin):
	form = AccountAdminForm
	list_display = (
		'avatar', 'membre', 'pays', 'inscrit_le', 'derniere_connexion',
		'statut',
	)
	list_display_links = ('avatar', 'membre')
	search_fields = ('email', 'username', 'phone_number',)
	readonly_fields = ('id', 'date_inscription', 'date_derniere_connexion', 'cgu_accepted_at')
	ordering = ('-date_joined',)
	date_hierarchy = 'date_joined'
	list_per_page = 50

	filter_horizontal = ()
	list_filter = (
		('is_active', titled('compte actif')),
		('is_staff', titled("accès à l'administration")),
		('phone_verified', titled('téléphone vérifié')),
		('email_verified', titled('e-mail confirmé')),
		('two_factor', titled('double authentification')),
		('date_joined', titled("date d'inscription")),
		RegionFilter,
	)
	actions = ('suspend_accounts', 'reactivate_accounts')

	@admin.display(description='')
	def avatar(self, obj):
		try:
			url = obj.profile_image.url
		except Exception:
			return ''
		return format_html(
			'<img src="{}" alt="" width="32" height="32" loading="lazy" '
			'style="border-radius:50%;object-fit:cover;display:block">', url)

	@admin.display(description='Pays', ordering='region')
	def pays(self, obj):
		from regions import REGION_LABELS
		return REGION_LABELS.get(obj.region, obj.region) if obj.region else '—'

	@admin.display(description='Membre', ordering='username')
	def membre(self, obj):
		badge = format_html(' <span class="vza-chip is-team">Équipe</span>') if obj.is_staff else ''
		return format_html('<span class="vza-cell-main">{}{}</span><span class="vza-cell-sub">{}</span>',
			obj.username, badge, obj.email)

	@staticmethod
	def _short_date(value, with_time=True):
		if not value:
			return '—'
		local = timezone.localtime(value)
		return format_html('<span class="vza-nowrap" title="{}">{}</span>',
			formats.date_format(local, 'l j F Y, H:i'),
			formats.date_format(local, 'j b Y, H:i' if with_time else 'j b Y'))

	@admin.display(description='Inscrit le', ordering='date_joined')
	def inscrit_le(self, obj):
		return self._short_date(obj.date_joined, with_time=False)

	@admin.display(description='Dernière connexion', ordering='last_login')
	def derniere_connexion(self, obj):
		return self._short_date(obj.last_login)

	@admin.display(description="Date d'inscription")
	def date_inscription(self, obj):
		return obj.date_joined

	@admin.display(description='Dernière connexion')
	def date_derniere_connexion(self, obj):
		return obj.last_login

	@admin.display(description='Statut', ordering='is_active')
	def statut(self, obj):
		if obj.is_active:
			return format_html('<span class="vza-chip is-ok">Actif</span>')
		return format_html('<span class="vza-chip is-off">Suspendu</span>')

	@admin.action(description='Suspendre les comptes sélectionnés')
	def suspend_accounts(self, request, queryset):
		# Jamais soi-même ni un super-utilisateur : on ne se ferme pas la porte de l'administration.
		n = queryset.exclude(pk=request.user.pk).exclude(is_superuser=True).update(is_active=False)
		self.message_user(request, f'{n} compte(s) suspendu(s).')

	@admin.action(description='Réactiver les comptes sélectionnés')
	def reactivate_accounts(self, request, queryset):
		n = queryset.update(is_active=True)
		self.message_user(request, f'{n} compte(s) réactivé(s).')
	fieldsets = (
		('Compte', {'fields': ('id', 'email', 'username', 'password')}),
		('Profil', {'fields': ('profile_image', 'cover_image', 'bio', 'location', 'region')}),
		('Téléphone', {'fields': ('phone_number', 'phone_verified')}),
		('Sécurité', {'fields': ('email_verified', 'email_verified_at', 'two_factor')}),
		('Permissions', {'fields': ('is_active', 'is_admin', 'is_staff', 'is_superuser')}),
		('Dates', {'fields': ('date_inscription', 'date_derniere_connexion')}),
		('CGU & Confidentialité', {'fields': ('cgu_accepted_at',)}),
	)


admin.site.register(Account, AccountAdmin)


@admin.register(PhoneVerification)
class PhoneVerificationAdmin(admin.ModelAdmin):
	list_display  = ('user', 'phone', 'verified', 'attempts', 'created_at')
	list_filter   = ('verified',)
	search_fields = ('user__username', 'user__email', 'phone')
	readonly_fields = ('user', 'phone', 'code', 'created_at', 'attempts', 'verified')
	ordering = ('-created_at',)





@admin.register(UserBlock)
class UserBlockAdmin(admin.ModelAdmin):
	list_display  = ('blocker', 'blocked', 'created_at')
	search_fields = ('blocker__username', 'blocked__username')
	raw_id_fields = ('blocker', 'blocked')
	date_hierarchy = 'created_at'
