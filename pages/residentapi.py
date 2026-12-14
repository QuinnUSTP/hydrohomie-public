'''Resident accounts for the phone app: /api/app/auth/register, login, logout and /api/app/me.

The routes stay closed (503) until RESIDENT_ACCOUNTS_OPEN=True is set. Phone verification codes
are not part of this module yet, so every account starts with phone_verified=False.
'''
import functools
import json
import os
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from . import appapi
from .models import Resident, ResidentSession, hash_secret
from .ratelimit import blocked, hit, record
from .security import audit, client_ip

MAX_BODY_BYTES = 4_000
SESSION_LIFETIME = timedelta(days=30)
REGISTER_PER_IP = 5
REGISTER_GLOBAL = 200
REGISTER_WINDOW = 60 * 60
LOGIN_PER_IP = 10
LOGIN_PER_NAME = 5
LOGIN_WINDOW = 15 * 60
USERNAME_RE = re.compile(r'^[a-z0-9_.]{3,30}$')

_dummy = {}


def accounts_open():
    value = getattr(settings, 'RESIDENT_ACCOUNTS_OPEN', None)
    if value is None:
        value = os.getenv('RESIDENT_ACCOUNTS_OPEN', 'False').strip().lower() == 'true'
    return bool(value)


def _open_only(view):
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if not accounts_open():
            return appapi.closed(request)
        return view(request, *args, **kwargs)
    return wrapper


def _reply(payload, status=200):
    response = JsonResponse(payload, status=status)
    response['Cache-Control'] = 'no-store'
    return response


def _body(request):
    try:
        declared = int(request.META.get('CONTENT_LENGTH') or 0)
    except ValueError:
        declared = 0
    if declared > MAX_BODY_BYTES:
        return None
    try:
        data = json.loads(request.body[:MAX_BODY_BYTES + 1])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _text(value, max_len):
    if not isinstance(value, str):
        return ''
    value = value.strip()
    if len(value) > max_len or not value.isprintable():
        return ''
    return value


def _flag(value, default):
    return value if isinstance(value, bool) else default


def normalize_phone(value):
    '''Philippine mobile number as +639XXXXXXXXX, or None if it is not one.'''
    if not isinstance(value, str):
        return None
    digits = re.sub(r'[ ()-]', '', value)
    if re.fullmatch(r'09[0-9]{9}', digits):
        return '+63' + digits[1:]
    if re.fullmatch(r'639[0-9]{9}', digits):
        return '+' + digits
    if re.fullmatch(r'[+]639[0-9]{9}', digits):
        return digits
    return None


def user_json(resident):
    return {
        'id': 'r%d' % resident.pk, 'username': resident.username, 'name': resident.name,
        'phone': resident.phone, 'address': resident.address,
        'emergencyContact': resident.emergency_contact, 'phoneVerified': resident.phone_verified,
        'shareLocation': resident.share_location, 'alertsEnabled': resident.alerts_enabled,
    }


def _new_session(resident):
    token = 'hr_' + secrets.token_urlsafe(32)
    ResidentSession.objects.create(
        resident=resident, token_hash=hash_secret(token),
        expires_at=timezone.now() + SESSION_LIFETIME)
    return token


def _token(request):
    header = request.META.get('HTTP_AUTHORIZATION', '')
    if not header.startswith('Bearer '):
        return ''
    token = header[7:].strip()
    return token if 0 < len(token) <= 200 else ''


def resident_for(request):
    token = _token(request)
    if not token:
        return None
    row = (ResidentSession.objects.select_related('resident')
           .filter(token_hash=hash_secret(token), expires_at__gt=timezone.now()).first())
    return row.resident if row else None


def _dummy_hash():
    if 'hash' not in _dummy:
        _dummy['hash'] = make_password('not-a-real-password')
    return _dummy['hash']


@csrf_exempt
@require_POST
@_open_only
def register(request):
    ip = client_ip(request)
    if not hit('resident-register', ip or 'unknown', REGISTER_PER_IP, REGISTER_WINDOW) or \
            not hit('resident-register', 'global', REGISTER_GLOBAL, REGISTER_WINDOW):
        return _reply({'error': 'Too many sign-up attempts. Try again later.'}, 429)
    data = _body(request)
    if data is None:
        return _reply({'error': 'Send the sign-up form as JSON.'}, 400)

    name = _text(data.get('name'), 80)
    username = _text(data.get('username'), 30).lower()
    address = _text(data.get('address'), 200)
    phone = normalize_phone(data.get('phone'))
    password = data.get('password')
    emergency = ''
    raw_emergency = data.get('emergencyContact')
    if raw_emergency not in (None, ''):
        emergency = normalize_phone(raw_emergency)
        if emergency is None:
            return _reply({'error': 'Enter the emergency contact as a Philippine mobile number.'}, 400)
    if not name:
        return _reply({'error': 'Enter your full name.'}, 400)
    if not USERNAME_RE.match(username):
        return _reply({'error': 'Username must be 3-30 letters, numbers, dots or underscores.'}, 400)
    if phone is None:
        return _reply({'error': 'Enter a Philippine mobile number, like 0917 123 4567.'}, 400)
    if not isinstance(password, str) or not 8 <= len(password) <= 128:
        return _reply({'error': 'Password must be 8 to 128 characters.'}, 400)

    try:
        with transaction.atomic():
            resident = Resident.objects.create(
                username=username, name=name, phone=phone, address=address,
                emergency_contact=emergency, password_hash=make_password(password),
                share_location=_flag(data.get('shareLocation'), True),
                alerts_enabled=_flag(data.get('alertsEnabled', data.get('alerts')), True))
            token = _new_session(resident)
    except IntegrityError:
        return _reply({'error': 'That username or phone number is already registered.'}, 409)
    audit('resident', 'resident.register', target=username, ip=ip)
    return _reply({'token': token, 'user': user_json(resident)}, 201)


@csrf_exempt
@require_POST
@_open_only
def login(request):
    ip = client_ip(request) or 'unknown'
    data = _body(request)
    if data is None:
        return _reply({'error': 'Send the sign-in form as JSON.'}, 400)
    ident = _text(data.get('username'), 40).lower()
    password = data.get('password') if isinstance(data.get('password'), str) else ''
    if blocked('resident-login', ip, LOGIN_PER_IP, LOGIN_WINDOW) or \
            blocked('resident-login-name', ident or 'blank', LOGIN_PER_NAME, LOGIN_WINDOW):
        return _reply({'error': 'Too many sign-in attempts. Try again in 15 minutes.'}, 429)

    resident = Resident.objects.filter(username=ident).first() if ident else None
    if resident is None and ident:
        phone = normalize_phone(ident)
        if phone:
            resident = Resident.objects.filter(phone=phone).first()
    hashed = resident.password_hash if resident else _dummy_hash()
    if not check_password(password, hashed) or resident is None:
        record('resident-login', ip, LOGIN_WINDOW)
        record('resident-login-name', ident or 'blank', LOGIN_WINDOW)
        audit('resident', 'resident.login.failed', target=ident[:40], ip=ip if ip != 'unknown' else '')
        return _reply({'error': 'Wrong username or password'}, 401)

    ResidentSession.objects.filter(resident=resident, expires_at__lt=timezone.now()).delete()
    return _reply({'token': _new_session(resident), 'user': user_json(resident)})


@csrf_exempt
@require_POST
def logout(request):
    token = _token(request)
    if token:
        ResidentSession.objects.filter(token_hash=hash_secret(token)).delete()
    return _reply({'ok': True})


@require_GET
def me(request):
    resident = resident_for(request) if accounts_open() else None
    if resident is None:
        return appapi.not_signed_in(request)
    return _reply({'user': user_json(resident), 'activeSos': None})
