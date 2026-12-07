"""
Accueil : Vazimba s'adresse à tout le monde. Le titre et l'accroche du Hero
(textes par défaut ou saisis dans l'admin) qui visent encore une population
ou une région du monde sont remplacés par un texte neutre. Un texte déjà
neutre, réécrit par le propriétaire, n'est pas touché.
"""
from django.db import migrations

MOTS = ('afri', 'continent', 'diaspora', 'madagas', 'malgache', 'malagasy')
TITRE = "Le réseau social ouvert à *tout le monde*."
ACCROCHE = "Un fil d'actualité, une messagerie, une place de marché et des idées de voyage — au même endroit."


def appliquer(apps, schema_editor):
    HeroSettings = apps.get_model('personal', 'HeroSettings')
    for hero in HeroSettings.objects.all():
        maj = {}
        if any(m in (hero.title or '').lower() for m in MOTS):
            maj['title'] = TITRE
        if any(m in (hero.subtitle or '').lower() for m in MOTS):
            maj['subtitle'] = ACCROCHE
        if maj:
            HeroSettings.objects.filter(pk=hero.pk).update(**maj)


class Migration(migrations.Migration):

    dependencies = [
        ('personal', '0013_hero_afrique_textes_saisis'),
    ]

    operations = [
        migrations.RunPython(appliquer, migrations.RunPython.noop),
    ]
