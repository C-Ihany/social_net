from django.db import migrations


class Migration(migrations.Migration):
    """La liste au choix écrite en texte a été reprise en éléments par 0005 : le champ disparaît."""

    dependencies = [
        ('boutique', '0005_choix_en_cartes'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='product',
            name='options',
        ),
    ]
