'''Phone-app SOS requests, and the hub laptop's side of them.

Residents send and follow a request under /api/app/sos. The hub collects requests and reports
progress under /api/device/v1/sos/. SOS is never behind the RESIDENT_ACCOUNTS_OPEN switch:
anyone with a valid sign-in can call for help. Every request is saved before the hub sees it.
'''
import math
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from . import appapi
from .deviceauth import device_required, reply
from .models import SCOPE_SYNC, HubHeartbeat, Resident
from .ratelimit import hit
from .residentapi import _body, _reply, resident_for, user_json
from .security import audit, client_ip
from .sos_models import SosRequest

HUB_STEPS = ('received', 'dispatched', 'arrived', 'resolved')
RANK = {'sent': 0, 'received': 1, 'dispatched': 2, 'arrived': 3}
CREATE_PER_HOUR = 10
KEEP_CLOSED = timedelta(minutes=15)


def _clean(value, limit):
    if not isinstance(value, str):
        return ''
    return ''.join(ch for ch in value if ch.isprintable() or ch == '\n').strip()[:limit]


def _number(value, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or not low <= value <= high:
        return None
    return float(value)


def hub_online():
    beat = HubHeartbeat.objects.filter(pk=1).first()
    return beat is not None and timezone.now() - beat.last_seen <= timedelta(minutes=settings.LIVE_STALE_MINUTES)


def sos_json(row):
    return {
        'id': row.pk, 'status': row.status, 'kind': row.kind, 'note': row.note,
        'lat': row.latitude, 'lng': row.longitude, 'accuracy': row.accuracy,
        'locationSource': row.location_source, 'createdAt': appapi.iso(row.created_at),
        'updatedAt': appapi.iso(row.updated_at), 'hubOnline': hub_online(),
    }


def active_for(resident):
    return SosRequest.objects.filter(resident=resident, status__in=SosRequest.ACTIVE).first()


@require_GET
def me(request):
    resident = resident_for(request)
    if resident is None:
        return appapi.not_signed_in(request)
    active = active_for(resident)
    return _reply({'user': user_json(resident), 'activeSos': sos_json(active) if active else None})


@csrf_exempt
@require_POST
def create(request):
    resident = resident_for(request)
    if resident is None:
        return appapi.not_signed_in(request)
    data = _body(request)
    if data is None:
        return _reply({'error': 'Send the request as JSON.'}, 400)
    kind = _clean(data.get('kind'), 40)
    lat = _number(data.get('lat'), -90, 90)
    lng = _number(data.get('lng'), -180, 180)
    if not kind:
        return _reply({'error': 'Choose what kind of help you need.'}, 400)
    if lat is None or lng is None:
        return _reply({'error': 'Your location is missing. Turn on GPS or set it on the map.'}, 400)
    existing = active_for(resident)
    if existing is not None:
        return _reply(sos_json(existing))
    if not hit('sos-create', resident.pk, CREATE_PER_HOUR, 3600):
        return _reply({'error': 'Too many requests. Call the barangay hotline.'}, 429)
    try:
        with transaction.atomic():
            row = SosRequest.objects.create(
                resident=resident, kind=kind, note=_clean(data.get('note'), 300),
                latitude=lat, longitude=lng, accuracy=_number(data.get('accuracy'), 0, 1000000),
                location_source=_clean(data.get('locationSource'), 20))
    except IntegrityError:
        row = active_for(resident)
        if row is None:
            raise
        return _reply(sos_json(row))
    audit('resident:' + resident.username, 'sos.create', target=str(row.pk), ip=client_ip(request), kind=kind)
    return _reply(sos_json(row), 201)


@csrf_exempt
@require_POST
def update(request, pk, action):
    resident = resident_for(request)
    if resident is None:
        return appapi.not_signed_in(request)
    row = SosRequest.objects.filter(pk=pk, resident=resident).first()
    if row is None:
        return _reply({'error': 'Request not found.'}, 404)
    if row.status not in SosRequest.ACTIVE:
        return _reply(sos_json(row))
    if action == 'location':
        data = _body(request) or {}
        lat = _number(data.get('lat'), -90, 90)
        lng = _number(data.get('lng'), -180, 180)
        if lat is None or lng is None:
            return _reply({'error': 'Location is missing.'}, 400)
        row.latitude, row.longitude = lat, lng
        row.accuracy = _number(data.get('accuracy'), 0, 1000000)
        row.updated_at = timezone.now()
        row.save(update_fields=['latitude', 'longitude', 'accuracy', 'updated_at'])
    else:
        row.status = 'cancelled' if action == 'cancel' else 'resolved'
        row.updated_at = timezone.now()
        row.save(update_fields=['status', 'updated_at'])
        audit('resident:' + resident.username, 'sos.' + row.status, target=str(row.pk), ip=client_ip(request))
    return _reply(sos_json(row))


def device_json(row):
    out = sos_json(row)
    out.pop('hubOnline')
    resident = row.resident
    out['resident'] = {'name': resident.name, 'phone': resident.phone,
                       'emergencyContact': resident.emergency_contact, 'address': resident.address}
    return out


@require_GET
@device_required(SCOPE_SYNC)
def device_list(request):
    since = timezone.now() - KEEP_CLOSED
    rows = (SosRequest.objects.select_related('resident')
            .filter(Q(status__in=SosRequest.ACTIVE) | Q(updated_at__gte=since)).order_by('created_at')[:200])
    return reply({'ok': True, 'requests': [device_json(r) for r in rows],
                  'server_time': timezone.now().isoformat(timespec='seconds')})


@csrf_exempt
@require_POST
@device_required(SCOPE_SYNC)
def device_status(request, pk):
    data = _body(request)
    new = data.get('status') if data else None
    if new not in HUB_STEPS:
        return reply({'ok': False, 'error': 'status must be received, dispatched, arrived or resolved'}, 400)
    with transaction.atomic():
        row = SosRequest.objects.select_for_update().filter(pk=pk).first()
        if row is None:
            return reply({'ok': False, 'error': 'not found'}, 404)
        if row.status in SosRequest.ACTIVE and (new == 'resolved' or RANK[new] > RANK[row.status]):
            row.status = new
            row.updated_at = timezone.now()
            row.save(update_fields=['status', 'updated_at'])
            audit(request.device.name, 'sos.' + new, target=str(row.pk), ip=client_ip(request))
    return reply({'ok': True, 'status': row.status})


RESIDENT_LIST_LIMIT = 2000


@require_GET
@device_required(SCOPE_SYNC)
def device_residents(request):
    '''Residents who signed up in the phone app, for the hub's Residents page. No passwords or sessions.'''
    rows = Resident.objects.order_by('created_at')[:RESIDENT_LIST_LIMIT]
    return reply({'ok': True, 'residents': [
        {'username': r.username, 'name': r.name, 'phone': r.phone, 'address': r.address,
         'phoneVerified': r.phone_verified, 'createdAt': r.created_at.isoformat(timespec='seconds')}
        for r in rows]})
