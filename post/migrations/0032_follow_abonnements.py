import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    """Abonnements : les deux champs prennent un nom sans ambiguïté (follower suit
    followed), la date est gardée et un même abonnement ne peut exister deux fois."""

    dependencies = [
        ('post', '0031_alter_comment_options_alter_continent_options_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveIndex(model_name='follow', name='follow_pair_idx'),
        migrations.RenameField(model_name='follow', old_name='user', new_name='followed'),
        migrations.RenameField(model_name='follow', old_name='user_follower', new_name='follower'),
        migrations.AlterField(
            model_name='follow', name='followed',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='follower_links',
                                    to=settings.AUTH_USER_MODEL, verbose_name='membre suivi'),
        ),
        migrations.AlterField(
            model_name='follow', name='follower',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='following_links',
                                    to=settings.AUTH_USER_MODEL, verbose_name='abonné'),
        ),
        migrations.AddField(
            model_name='follow', name='created',
            field=models.DateTimeField(default=django.utils.timezone.now, verbose_name='depuis le'),
        ),
        migrations.AddIndex(
            model_name='follow',
            index=models.Index(fields=['followed', '-id'], name='follow_followed_idx'),
        ),
        migrations.AddConstraint(
            model_name='follow',
            constraint=models.UniqueConstraint(fields=('follower', 'followed'), name='follow_unique_pair'),
        ),
    ]
