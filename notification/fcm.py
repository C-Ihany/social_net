"""
Notifications push de l'application Android (Firebase Cloud Messaging, API HTTP v1).

L'application s'enregistre auprès de Google, reçoit un jeton d'appareil, et la page l'envoie au
serveur (voir `DeviceToken`, `static/js/vz-native.js`). L'envoi est authentifié par le compte de
service du projet Firebase : on signe une demande (JWT RS256), Google rend un jeton d'accès
valable une heure.

Réglage (variable d'environnement, voir ZOOT/settings.py) :
    FCM_SERVICE_ACCOUNT   contenu du fichier « clé privée » du compte de service Firebase
                          (le JSON tel quel, ou encodé en base64)

Tant que ce réglage est vide, rien n'est envoyé (et rien ne casse).
"""
import base64
import json
import logging
import threading
import time

from django.conf import settings

logger = logging.getLogger(__name__)

SCOPE = 'https://www.googleapis.com/auth/firebase.messaging'
CHANNEL_ID = 'vz-default'           # (créé par l'application : static/js/vz-native.js)
# Réponses de Google pour un jeton qui ne servira plus jamais : on l'oublie
_DEAD = {'UNREGISTERED', 'INVALID_ARGUMENT', 'SENDER_ID_MISMATCH'}

_lock = threading.Lock()
_access = {'token': None, 'until': 0.0}
_account_cache = {'raw': None, 'data': None}


def _account():
    raw = (getattr(settings, 'FCM_SERVICE_ACCOUNT', '') or '').strip()
    if not raw:
        return None
    if _account_cache['raw'] == raw:
        return _account_cache['data']
    text = raw
    if not text.startswith('{'):
        try:
            text = base64.b64decode(text).decode()
        except Exception:
            text = ''
    try:
        data = json.loads(text)
        if not (data.get('client_email') and data.get('private_key') and data.get('project_id')):
            data = None
    except ValueError:
        data = None
    if data is None:
        logger.error('[FCM] FCM_SERVICE_ACCOUNT illisible : attendu le JSON du compte de service')
    _account_cache.update(raw=raw, data=data)
    return data


def is_configured():
    return _account() is not None


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=')


def _assertion(account, now):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    key = serialization.load_pem_private_key(account['private_key'].encode(), password=None)
    head = _b64(json.dumps({'alg': 'RS256', 'typ': 'JWT'}).encode())
    body = _b64(json.dumps({
        'iss': account['client_email'], 'scope': SCOPE,
        'aud': account.get('token_uri') or 'https://oauth2.googleapis.com/token',
        'iat': int(now), 'exp': int(now) + 3600,
    }).encode())
    signing_input = head + b'.' + body
    signature = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return (signing_input + b'.' + _b64(signature)).decode()


def access_token(client, now=None):
    """Jeton d'accès Google (valable une heure : renouvelé cinq minutes avant la fin)."""
    now = now or time.time()
    with _lock:
        if _access['token'] and now < _access['until']:
            return _access['token']
        account = _account()
        response = client.post(account.get('token_uri') or 'https://oauth2.googleapis.com/token', data={
            'grant_type': 'urn:ietf:params:oauth:grant-type:jwt-bearer',
            'assertion': _assertion(account, now),
        })
        if response.status_code != 200:
            logger.error('[FCM] jeton d\'accès refusé par Google (%s) : vérifier FCM_SERVICE_ACCOUNT',
                         response.status_code)
            return None
        data = response.json()
        _access.update(token=data.get('access_token'), until=now + int(data.get('expires_in', 3600)) - 300)
        return _access['token']


def _forget_access_token():
    with _lock:
        _access.update(token=None, until=0.0)


def build_message(token, data, badge=None):
    """Message FCM à partir des données déjà préparées pour le Web Push (title, body, url, type…).
    L'adresse à ouvrir voyage dans `data.url` (toutes les valeurs de `data` sont des textes)."""
    is_call = data.get('type') == 'incoming_call'
    extra = {'url': str(data.get('url') or '/')}
    for key in ('type', 'room_id', 'call_mode'):
        if data.get(key):
            extra[key] = str(data[key])
    android_notification = {'channel_id': CHANNEL_ID, 'sound': 'default'}
    if badge:
        # Nombre affiché sur l'icône par les écrans d'accueil qui savent le faire
        android_notification['notification_count'] = int(badge)
    return {'message': {
        'token': token,
        'notification': {'title': str(data.get('title') or 'Vazimba'), 'body': str(data.get('body') or '')},
        'data': extra,
        'android': {
            'priority': 'HIGH',
            # Un appel qui sonne 30 s plus tard ne sert à rien ; le reste attend jusqu'à un jour
            'ttl': '30s' if is_call else '86400s',
            'notification': android_notification,
        },
    }}


def send(devices, data, badge=None, client=None):
    """Envoie `data` à chaque appareil Android (objets DeviceToken). Renvoie le nombre d'envois
    acceptés. Un jeton que Google ne reconnaît plus est supprimé."""
    devices = list(devices)
    account = _account()
    if not devices or account is None:
        return 0
    own_client = client is None
    if own_client:
        try:
            import httpx
        except ImportError:
            logger.warning('[FCM] httpx absent')
            return 0
        client = httpx.Client(timeout=10)
    url = f"https://fcm.googleapis.com/v1/projects/{account['project_id']}/messages:send"
    sent = 0
    try:
        for device in devices:
            token = access_token(client)
            if not token:
                break
            try:
                response = client.post(url, json=build_message(device.token, data, badge),
                                       headers={'authorization': 'Bearer ' + token})
            except Exception as exc:
                logger.warning('[FCM] envoi impossible : %s', exc)
                continue
            if response.status_code == 200:
                sent += 1
                continue
            try:
                status = response.json().get('error', {}).get('status', '')
                details = response.json().get('error', {}).get('details', [])
                code = next((d.get('errorCode') for d in details if d.get('errorCode')), '') or status
                # « INVALID_ARGUMENT » peut aussi viser le message lui-même : on n'oublie l'appareil
                # que si Google désigne le jeton.
                fields = [v.get('field') for d in details for v in d.get('fieldViolations', [])]
                if code == 'INVALID_ARGUMENT' and 'message.token' not in fields:
                    code = 'BAD_MESSAGE'
            except Exception:
                code = ''
            if response.status_code == 404 or code in _DEAD:
                if device.pk:
                    device.delete()
            elif response.status_code in (401, 403):
                _forget_access_token()
                logger.error('[FCM] refusé par Google (%s %s) : vérifier FCM_SERVICE_ACCOUNT', response.status_code, code)
                break
            else:
                logger.warning('[FCM] réponse %s %s', response.status_code, code)
    finally:
        if own_client:
            client.close()
    return sent
