from django.apps import AppConfig


class PersonalConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'personal'
    verbose_name = 'Accueil et annonces'

    def ready(self):
        # Intitulés français des champs dans l'administration (voir admin_labels.py)
        from . import admin_labels
        admin_labels.apply()
