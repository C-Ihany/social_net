"""Accord du membre sur les textes de la section Santé (Conditions d'utilisation et Politique
de confidentialité des données de santé, sante/templates/sante/legal/).

Rien de personnel ne se fait dans la section Santé sans cet accord : prendre un rendez-vous,
ouvrir « Mes rendez-vous santé », créer ou utiliser un espace professionnel. L'annuaire et les
fiches publiques restent lisibles sans compte, comme les textes eux-mêmes.
"""
import functools

from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import urlencode

from .models import Consent

# À changer quand les textes changent sur le fond : chaque membre devra alors les accepter à nouveau.
TERMS_VERSION = '2026-12'
TERMS_DATE = {'fr': 'décembre 2026', 'en': 'December 2026', 'mg': 'Desambra 2026'}


def has_accepted(user):
    if not getattr(user, 'is_authenticated', False):
        return False
    cached = getattr(user, '_sante_terms', None)
    if cached is None:
        cached = Consent.objects.filter(user=user, version=TERMS_VERSION).exists()
        user._sante_terms = cached
    return cached


def accept(user):
    Consent.objects.get_or_create(user=user, version=TERMS_VERSION)
    user._sante_terms = True


def accept_url(next_url):
    return reverse('sante:accepter') + '?' + urlencode({'next': next_url})


def terms_required(view):
    """À poser sous `login_required` : renvoie vers la page d'acceptation tant que la version
    courante des textes n'est pas acceptée, puis ramène à la page demandée."""
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if not has_accepted(request.user):
            target = request.get_full_path() if request.method == 'GET' else reverse('sante:home')
            return redirect(accept_url(target))
        return view(request, *args, **kwargs)
    return wrapper
