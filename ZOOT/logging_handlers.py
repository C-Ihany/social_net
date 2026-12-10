"""
Alerte par e-mail quand le site rencontre une erreur (500).

Django sait déjà écrire aux adresses de ADMINS ; sans frein, une panne répétée enverrait un
e-mail par requête. Ce gestionnaire n'envoie qu'un e-mail par heure pour une même erreur, et
jamais plus de MAX_PER_HOUR e-mails par heure au total.
"""
import hashlib

from django.core.cache import cache
from django.utils.log import AdminEmailHandler

SAME_ERROR_SECONDS = 3600
MAX_PER_HOUR = 20


def _signature(record):
    if record.exc_info and record.exc_info[2] is not None:
        tb = record.exc_info[2]
        while tb.tb_next:
            tb = tb.tb_next
        where = f"{tb.tb_frame.f_code.co_filename}:{tb.tb_lineno}:{record.exc_info[0].__name__}"
    else:
        where = f"{record.pathname}:{record.lineno}:{record.msg}"
    return hashlib.sha1(where.encode('utf-8', 'replace')).hexdigest()[:20]


class ThrottledAdminEmailHandler(AdminEmailHandler):
    def emit(self, record):
        try:
            if not cache.add('vz-err-mail:' + _signature(record), 1, SAME_ERROR_SECONDS):
                return
            cache.add('vz-err-mail-count', 0, 3600)
            if cache.incr('vz-err-mail-count') > MAX_PER_HOUR:
                return
        except Exception:
            pass    # cache indisponible : mieux vaut un e-mail de trop qu'une erreur passée sous silence
        try:
            super().emit(record)
        except Exception:
            self.handleError(record)
