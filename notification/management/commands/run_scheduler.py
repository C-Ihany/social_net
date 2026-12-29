"""
Management command : run_scheduler
Lance un processus bloquant APScheduler qui exécute les tâches périodiques.

Utilisation (Procfile) :
    worker: python manage.py run_scheduler

Railway : ajouter ce worker comme service séparé dans le dashboard
          OU via Procfile si le plan le permet.

Tâches planifiées :
    - send_daily_digest  : tous les jours à 08h00 (heure serveur = UTC)
    - backup_db          : tous les jours à 01h30 UTC, si un seau privé est configuré
    - rappels santé      : toutes les 30 minutes (rendez-vous du lendemain)
"""

import logging

from django.core.management.base import BaseCommand

logger = logging.getLogger(__name__)


def _run_daily_digest():
    """Wrapper appelé par le scheduler — importe Django tard pour éviter les cycles."""
    try:
        from django.core.management import call_command
        logger.info("[scheduler] Lancement du digest quotidien…")
        call_command("send_daily_digest")
        logger.info("[scheduler] Digest terminé.")
    except Exception as exc:
        logger.exception("[scheduler] Erreur lors du digest : %s", exc)


def _run_backup():
    """Sauvegarde quotidienne de la base. Un échec est journalisé en erreur : les
    adresses de ADMIN_EMAILS reçoivent un e-mail (logger 'vazimba.backup')."""
    backup_log = logging.getLogger('vazimba.backup')
    try:
        from django.core.management import call_command
        from personal.management.commands.backup_db import backup_bucket
        if not backup_bucket():
            backup_log.warning("[scheduler] Pas de seau privé (R2_BACKUP_BUCKET_NAME) : sauvegarde non faite.")
            return
        call_command("backup_db")
    except Exception as exc:
        backup_log.exception("[scheduler] La sauvegarde de la base a échoué : %s", exc)


def _run_sante_reminders():
    """Rappels des rendez-vous Santé qui ont lieu dans les 24 heures."""
    try:
        from sante.reminders import send_reminders
        sent = send_reminders()
        if sent:
            logger.info("[scheduler] Rappels santé envoyés : %s", sent)
    except Exception as exc:
        logger.exception("[scheduler] Erreur lors des rappels santé : %s", exc)


def _run_replay_purge():
    """Efface les rediffusions de live arrivées à échéance (30 jours)."""
    try:
        from video.replay import purge
        removed = purge()
        if removed:
            logger.info("[scheduler] Rediffusions effacées : %s", removed)
    except Exception as exc:
        logger.exception("[scheduler] Erreur lors du nettoyage des rediffusions : %s", exc)


class Command(BaseCommand):
    help = "Démarre le scheduler APScheduler (tâches périodiques)."

    def handle(self, *args, **options):
        from apscheduler.schedulers.blocking import BlockingScheduler
        from apscheduler.triggers.cron import CronTrigger

        scheduler = BlockingScheduler(timezone="UTC")

        # ── Digest quotidien à 08h00 UTC ─────────────────────────────────────
        scheduler.add_job(
            _run_daily_digest,
            trigger=CronTrigger(hour=8, minute=0),
            id="daily_digest",
            name="Digest Push Quotidien",
            replace_existing=True,
        )

        # ── Sauvegarde de la base à 01h30 UTC ────────────────────────────────
        scheduler.add_job(
            _run_backup,
            trigger=CronTrigger(hour=1, minute=30),
            id="backup_db",
            name="Sauvegarde de la base",
            replace_existing=True,
        )

        # ── Rappels des rendez-vous Santé, toutes les 30 minutes ─────────────
        scheduler.add_job(
            _run_sante_reminders,
            trigger=CronTrigger(minute='5,35'),
            id="sante_reminders",
            name="Rappels de rendez-vous Santé",
            replace_existing=True,
        )

        # ── Rediffusions de live arrivées à échéance, chaque nuit à 02h15 UTC ──
        scheduler.add_job(
            _run_replay_purge,
            trigger=CronTrigger(hour=2, minute=15),
            id="replay_purge",
            name="Nettoyage des rediffusions de live",
            replace_existing=True,
        )

        self.stdout.write(self.style.SUCCESS(
            "Scheduler démarré — sauvegarde à 01h30 UTC, digest à 08h00 UTC chaque jour."
        ))
        logger.info("[scheduler] Démarré.")

        try:
            scheduler.start()
        except (KeyboardInterrupt, SystemExit):
            self.stdout.write("Scheduler arrêté.")
            logger.info("[scheduler] Arrêté.")
