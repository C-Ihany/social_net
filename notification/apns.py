"""
Notifications push de l'application iPhone (APNs).

Le navigateur intégré d'iOS (WKWebView) n'a pas le Web Push : l'application
s'enregistre auprès d'Apple, reçoit un jeton d'appareil, et la page l'envoie
ici (voir `DeviceToken`, `static/js/vz-native.js`). L'envoi passe par l'API
HTTP/2 d'Apple, authentifiée par une clé « .p8 » (jeton JWT ES256).

Réglages (variables d'environnement, voir ZOOT/settings.py) :
    APNS_KEY_ID    identifiant de la clé (10 caractères, portail développeur Apple)
    APNS_TEAM_ID   identifiant de l'équipe (10 caractères)
    APNS_AUTH_KEY  contenu du fichier AuthKey_XXXX.p8 (tel quel, avec des « \\n »
                   à la place des retours à la ligne, ou encodé en base64)
    APNS_TOPIC     identifiant de l'application (com.vazimba.io)

Tant que ces réglages sont vides, rien n'est envoyé (et rien ne casse).
"""
import base64
import json
import logging
import threading
import time

from django.conf import settings

logger = logging.getLogger(__name__)

HOST_PRODUCTION = 'https://api.push.apple.com'
HOST_SANDBOX = 'https://api.sandbox.push.apple.com'      # applications lancées depuis Xcode

# Raisons pour lesquelles un jeton ne servira plus jamais : on l'oublie
_DEAD_TOKEN = {'BadDeviceToken', 'Unregistered', 'DeviceTokenNotForTopic'}

_lock = threading.Lock()
_provider = {'token': None, 'at': 0.0}


def is_configured():
    return bool(getattr(settings, 'APNS_KEY_ID', '') and getattr(settings, 'APNS_TEAM_ID', '')
                and getattr(settings, 'APNS_AUTH_KEY', ''))


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=')


def _pem():
    """La clé .p8 telle qu'elle a été collée dans la variable d'environnement."""
    raw = (settings.APNS_AUTH_KEY or '').strip()
    if 'BEGIN' not in raw:
        try:
            raw = base64.b64decode(raw).decode()
        except Exception:
            pass
    return raw.replace('\\n', '\n')


def provider_token(now=None):
    """Jeton d'authentification auprès d'Apple (valable une heure : renouvelé toutes les 45 min)."""
    now = now or time.time()
    with _lock:
        if _provider['token'] and now - _provider['at'] < 45 * 60:
            return _provider['token']
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
        key = serialization.load_pem_private_key(_pem().encode(), password=None)
        head = _b64(json.dumps({'alg': 'ES256', 'kid': settings.APNS_KEY_ID}).encode())
        body = _b64(json.dumps({'iss': settings.APNS_TEAM_ID, 'iat': int(now)}).encode())
        signing_input = head + b'.' + body
        r, s = decode_dss_signature(key.sign(signing_input, ec.ECDSA(hashes.SHA256())))
        token = (signing_input + b'.' + _b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))).decode()
        _provider.update(token=token, at=now)
        return token


def _forget_provider_token():
    with _lock:
        _provider.update(token=None, at=0.0)


def build_payload(data, badge=None):
    """Charge utile APNs à partir des données déjà préparées pour le Web Push
    (title, body, url, type…). L'adresse à ouvrir voyage dans `url`."""
    aps = {
        'alert': {'title': str(data.get('title') or 'Vazimba'), 'body': str(data.get('body') or '')},
        'sound': 'default',
    }
    if badge is not None:
        aps['badge'] = int(badge)
    kind = str(data.get('type') or '')
    if kind:
        aps['thread-id'] = kind
    if kind == 'incoming_call':
        aps['interruption-level'] = 'time-sensitive'
    payload = {'aps': aps, 'url': str(data.get('url') or '/')}
    for key in ('type', 'room_id', 'call_mode'):
        if data.get(key):
            payload[key] = str(data[key])
    return payload


def send(devices, data, badge=None, client=None):
    """Envoie `data` à chaque appareil (objets DeviceToken). Renvoie le nombre d'envois acceptés.
    Un jeton refusé pour de bon est supprimé ; un jeton d'une application lancée
    depuis Xcode (bac à sable) est reconnu et retenu."""
    devices = list(devices)
    if not devices or not is_configured():
        return 0
    payload = json.dumps(build_payload(data, badge), ensure_ascii=False).encode()
    is_call = data.get('type') == 'incoming_call'
    own_client = client is None
    if own_client:
        try:
            import httpx
        except ImportError:
            logger.warning('[APNs] httpx absent : pip install "httpx[http2]"')
            return 0
        client = httpx.Client(http2=True, timeout=10)
    sent = 0
    try:
        for device in devices:
            # Hôte déjà connu pour cet appareil d'abord, l'autre ensuite si le jeton n'y est pas reconnu
            hosts = [HOST_SANDBOX, HOST_PRODUCTION] if device.sandbox else [HOST_PRODUCTION, HOST_SANDBOX]
            for attempt, host in enumerate(hosts):
                headers = {
                    'authorization': 'bearer ' + provider_token(),
                    'apns-topic': settings.APNS_TOPIC,
                    'apns-push-type': 'alert',
                    'apns-priority': '10',
                    # Un appel qui sonne 30 s plus tard ne sert à rien ; le reste attend jusqu'à un jour
                    'apns-expiration': str(int(time.time()) + (30 if is_call else 86400)),
                }
                try:
                    response = client.post(f'{host}/3/device/{device.token}', content=payload, headers=headers)
                except Exception as exc:
                    logger.warning('[APNs] envoi impossible : %s', exc)
                    break
                if response.status_code == 200:
                    sent += 1
                    is_sandbox = host == HOST_SANDBOX
                    if device.sandbox != is_sandbox and device.pk:
                        type(device).objects.filter(pk=device.pk).update(sandbox=is_sandbox)
                    break
                try:
                    reason = response.json().get('reason', '')
                except Exception:
                    reason = ''
                if reason == 'BadDeviceToken' and attempt == 0:
                    continue                                  # peut-être un jeton de l'autre environnement
                if response.status_code == 410 or reason in _DEAD_TOKEN:
                    if device.pk:
                        device.delete()
                elif response.status_code == 403:
                    _forget_provider_token()
                    logger.error('[APNs] refusé par Apple (%s) : vérifier APNS_KEY_ID / APNS_TEAM_ID / APNS_AUTH_KEY', reason)
                else:
                    logger.warning('[APNs] réponse %s %s', response.status_code, reason)
                break
    finally:
        if own_client:
            client.close()
    return sent
