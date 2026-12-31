from ZOOT.ratelimit import ratelimit
"""
URL configuration for ZOOT project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/4.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include, re_path
from django.conf import settings
from django.conf.urls.static import static
from django.views.static import serve
from django.contrib.auth import views as auth_views



from account import views_security as account_security
from account.views import (
    register_view,
    login_view,
    phone_login_view,
    logout_view,
    account_view,
    account_search_view,
)
from post.views import global_search_view
from personal.views import landing_view
from django.views.generic import RedirectView

urlpatterns = [
    path('admin/', admin.site.urls),
    # ── Internationalisation ───────────────────────────────────────────────────
    # Fournit /i18n/set_language/ (vue POST) pour changer la langue depuis le JS/form
    path('i18n/', include('django.conf.urls.i18n')),
    path('', landing_view, name='landing'),       # Page d'accueil = landing page
    # ── Pages légales (accessibles sans login — requises par les stores) ──────
    # Ancienne page (URL déclarée sur Google Play) → politique unique et traduite
    path('privacy/', RedirectView.as_view(pattern_name='legal:confidentialite', permanent=False), name='privacy-policy'),
    path('feed/', include('post.urls')),           # Le fil d'actualité est déplacé ici
    path('personal/', include('personal.urls')),
    path('account/', include('account.urls', namespace='account')),
    path('friend/', include('friend.urls', namespace='friend')),
    path('chat/', include('chat.urls', namespace='chat')),
    path('e2ee/', include('e2ee.urls', namespace='e2ee')),
    path('api/pola/', include('account.pola_urls', namespace='pola')),   # messagerie de Pola
    path('stories/', include('stories.urls', namespace='stories')),
    path('notif/', include('notification.urls', namespace='notification')),
    path('groups/', include('group.urls', namespace='group')),
    path('live/',   include('video.urls', namespace='video')),
    path('legal/',  include('legal.urls', namespace='legal')),
    path('bazar/boutiques/', include('boutique.urls', namespace='boutique')),   # avant « bazar/ »
    path('bazar/',    include('bazar.urls', namespace='bazar')),
    path('tourisme/', include('tourisme.urls', namespace='tourisme')),
    path('resto/',    include('resto.urls', namespace='resto')),
    path('sante/',    include('sante.urls', namespace='sante')),
    path('',          include('pwa.urls')),  # /sw.js, /manifest.json, /offline/

    path('register/', ratelimit('5/h', key='ip')(register_view), name="register"),
    path('login/', ratelimit('10/5m', key='ip')(login_view), name="login"),
    # Connexion par numéro : 10 demandes par heure et par adresse IP (envois de codes et essais
    # confondus), en plus des 3 codes par numéro et par heure et des 5 essais par code.
    path('connexion-telephone/', ratelimit('10/h', key='ip')(phone_login_view), name="phone-login"),
    # Deuxième étape de la connexion (code par e-mail) et sécurité du compte
    path('login/code/', ratelimit('20/h', key='ip')(account_security.login_code_view), name="login-code"),
    path('email/confirmer/<str:token>/', account_security.email_verify_confirm, name="email-verify"),
    path('email/en-attente/', ratelimit('30/h', key='user')(account_security.email_pending), name="email-pending"),
    path('email/renvoyer/', ratelimit('6/h', key='user')(account_security.email_verify_send), name="email-verify-send"),
    path('securite/double-authentification/', ratelimit('10/h', key='user')(account_security.two_factor_toggle), name="two-factor"),
    path('logout/', logout_view, name="logout"),
    path('search/', account_search_view, name="search"),
    path('recherche/', global_search_view, name="recherche"),



    # ── Password reset / change ────────────────────────────────────────────────
    path('password_change/',
        auth_views.PasswordChangeView.as_view(
            template_name='password_reset/password_change.html',
        ),
        name='password_change'),

    path('password_change/done/',
        auth_views.PasswordChangeDoneView.as_view(
            template_name='password_reset/password_change_done.html',
        ),
        name='password_change_done'),

    path('password_reset/',
        ratelimit('5/h', key='ip')(auth_views.PasswordResetView.as_view(
            template_name='password_reset/password_reset_form.html',
            email_template_name='password_reset/password_reset_email.html',
            subject_template_name='password_reset/password_reset_subject.txt',
        )),
        name='password_reset'),

    # NOTE: cette URL s'appelle password_reset_done (email envoyé) → PasswordResetDoneView
    path('password_reset/done/',
        auth_views.PasswordResetDoneView.as_view(
            template_name='password_reset/password_reset_done.html',
        ),
        name='password_reset_done'),

    path('reset/<uidb64>/<token>/',
        auth_views.PasswordResetConfirmView.as_view(
            template_name='password_reset/password_reset_confirm.html',
        ),
        name='password_reset_confirm'),

    path('reset/done/',
        auth_views.PasswordResetCompleteView.as_view(
            template_name='password_reset/password_reset_complete.html',
        ),
        name='password_reset_complete'),





]

# --- Fichiers media ---
# IMPORTANT : django.conf.urls.static.static() retourne [] quand DEBUG=False,
# donc les médias ne sont JAMAIS servis en production avec cette fonction.
# On utilise re_path + serve pour que la route existe dans tous les environnements.
# En production avec Cloudinary, les URLs sont externes (res.cloudinary.com),
# donc cette route ne sera pas utilisée pour les images uploadées via Cloudinary.
# Elle reste utile en dev sans Cloudinary, ou comme fallback.
urlpatterns += [
    re_path(r'^media/(?P<path>.*)$', serve, {'document_root': settings.MEDIA_ROOT}),
]

if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
