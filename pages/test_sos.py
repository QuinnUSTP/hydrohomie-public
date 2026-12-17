import json
from datetime import timedelta

from django.contrib.auth.hashers import make_password
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from pages.models import (SCOPE_INGEST, SCOPE_SYNC, AuditLog, DeviceToken, HubHeartbeat,
                          Resident)
from pages.residentapi import _new_session
from pages.sos_models import SosRequest

BODY = {'kind': 'Need evacuation', 'note': 'Water is rising', 'lat': 8.4963, 'lng': 124.6397,
        'accuracy': 12, 'locationSource': 'gps'}


def make_resident(username='ana', phone='+639170000001'):
    resident = Resident.objects.create(
        username=username, name='Ana Cruz', phone=phone, address='NHA, Kauswagan',
        emergency_contact='+639170000002', password_hash=make_password('not used'))
    return resident, _new_session(resident)


class SosBase(TestCase):
    def setUp(self):
        self.resident, self.token = make_resident()

    def auth(self, token):
        token = self.token if token == 'default' else token
        return {'HTTP_AUTHORIZATION': 'Bearer ' + token} if token else {}

    def send(self, name, data=None, token='default', **kwargs):
        return self.client.post(reverse(name, kwargs=kwargs or None),
                                data=json.dumps({} if data is None else data),
                                content_type='application/json', **self.auth(token))

    def sos(self, token='default', **changes):
        body = dict(BODY)
        body.update(changes)
        return self.send('app-sos', body, token=token)

    def me(self, token='default'):
        return self.client.get(reverse('app-me'), **self.auth(token))

    def hub_token(self, scopes=(SCOPE_SYNC,)):
        return DeviceToken.issue('Laptop 1', list(scopes))[1]

    def hub_list(self, token):
        return self.client.get(reverse('device-sos'), HTTP_AUTHORIZATION='Bearer ' + token)

    def hub_set(self, token, pk, status):
        return self.client.post(reverse('device-sos-status', kwargs={'pk': pk}),
                                data=json.dumps({'status': status}), content_type='application/json',
                                HTTP_AUTHORIZATION='Bearer ' + token)


class ResidentSideTests(SosBase):
    def test_signed_out_cannot_send(self):
        self.assertEqual(self.sos(token=None).status_code, 401)
        self.assertEqual(self.sos(token='hr_not-real').status_code, 401)
        self.assertEqual(SosRequest.objects.count(), 0)

    def test_request_is_saved_with_location_and_audited(self):
        response = self.sos()
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual((data['status'], data['kind'], data['lat'], data['lng']),
                         ('sent', 'Need evacuation', 8.4963, 124.6397))
        self.assertFalse(data['hubOnline'])
        row = SosRequest.objects.get()
        self.assertEqual((row.resident, row.note, row.accuracy, row.location_source),
                         (self.resident, 'Water is rising', 12.0, 'gps'))
        self.assertTrue(AuditLog.objects.filter(action='sos.create', target=str(row.pk)).exists())

    def test_bad_input_creates_nothing(self):
        for changes in ({'kind': ''}, {'kind': 5}, {'lat': None}, {'lat': 123}, {'lng': 'x'},
                        {'lat': True}, {'lng': 999}):
            self.assertEqual(self.sos(**changes).status_code, 400, changes)
        junk = self.client.post(reverse('app-sos'), data='nope', content_type='application/json',
                                **self.auth('default'))
        self.assertEqual(junk.status_code, 400)
        self.assertEqual(SosRequest.objects.count(), 0)

    def test_long_note_is_trimmed_not_refused(self):
        self.assertEqual(self.sos(note='x' * 900).status_code, 201)
        self.assertEqual(len(SosRequest.objects.get().note), 300)

    def test_second_send_returns_the_same_request(self):
        first = self.sos().json()
        second = self.sos(kind='Trapped')
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()['id'], first['id'])
        self.assertEqual(SosRequest.objects.count(), 1)

    def test_me_shows_the_active_request(self):
        self.assertIsNone(self.me().json()['activeSos'])
        sent = self.sos().json()
        self.assertEqual(self.me().json()['activeSos']['id'], sent['id'])
        self.assertEqual(self.me(token=None).status_code, 401)

    def test_location_update(self):
        pk = self.sos().json()['id']
        response = self.send('app-sos-action', {'lat': 8.5, 'lng': 124.7, 'accuracy': 5}, pk=pk, action='location')
        self.assertEqual(response.status_code, 200)
        row = SosRequest.objects.get()
        self.assertEqual((row.latitude, row.longitude, row.accuracy), (8.5, 124.7, 5.0))
        bad = self.send('app-sos-action', {'lat': 'x'}, pk=pk, action='location')
        self.assertEqual(bad.status_code, 400)

    def test_another_resident_cannot_touch_it(self):
        pk = self.sos().json()['id']
        _, other = make_resident('ben', '+639170000003')
        for action in ('location', 'cancel', 'found'):
            response = self.send('app-sos-action', BODY, token=other, pk=pk, action=action)
            self.assertEqual(response.status_code, 404, action)
        self.assertEqual(SosRequest.objects.get().status, 'sent')

    def test_cancel_and_found_close_it_and_allow_a_new_one(self):
        pk = self.sos().json()['id']
        self.assertEqual(self.send('app-sos-action', pk=pk, action='cancel').json()['status'], 'cancelled')
        self.assertIsNone(self.me().json()['activeSos'])
        pk2 = self.sos().json()['id']
        self.assertNotEqual(pk, pk2)
        self.assertEqual(self.send('app-sos-action', pk=pk2, action='found').json()['status'], 'resolved')

    def test_works_even_when_sign_ups_are_closed(self):
        with self.settings(RESIDENT_ACCOUNTS_OPEN=False):
            self.assertEqual(self.sos().status_code, 201)
            self.assertEqual(self.me().status_code, 200)

    def test_hub_online_flag_follows_the_heartbeat(self):
        HubHeartbeat.objects.create(pk=1, last_seen=timezone.now())
        self.assertTrue(self.sos().json()['hubOnline'])
        HubHeartbeat.objects.filter(pk=1).update(last_seen=timezone.now() - timedelta(minutes=30))
        self.assertFalse(self.me().json()['activeSos']['hubOnline'])

    def test_hourly_limit(self):
        for _ in range(10):
            pk = self.sos().json()['id']
            self.send('app-sos-action', pk=pk, action='found')
        self.assertEqual(self.sos().status_code, 429)


class HubSideTests(SosBase):
    def test_hub_needs_the_sync_scope(self):
        self.assertEqual(self.client.get(reverse('device-sos')).status_code, 401)
        weak = self.hub_token(scopes=(SCOPE_INGEST,))
        self.assertEqual(self.hub_list(weak).status_code, 403)

    def test_list_has_resident_details_and_location(self):
        self.sos()
        rows = self.hub_list(self.hub_token()).json()['requests']
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row['status'], row['kind'], row['lat'], row['lng']),
                         ('sent', 'Need evacuation', 8.4963, 124.6397))
        self.assertEqual(row['resident'], {'name': 'Ana Cruz', 'phone': '+639170000001',
                                           'emergencyContact': '+639170000002', 'address': 'NHA, Kauswagan'})

    def test_old_closed_requests_drop_out_of_the_list(self):
        pk = self.sos().json()['id']
        self.send('app-sos-action', pk=pk, action='cancel')
        token = self.hub_token()
        self.assertEqual(len(self.hub_list(token).json()['requests']), 1)
        SosRequest.objects.update(updated_at=timezone.now() - timedelta(minutes=30))
        self.assertEqual(self.hub_list(token).json()['requests'], [])

    def test_status_moves_forward_and_the_resident_sees_it(self):
        pk = self.sos().json()['id']
        token = self.hub_token()
        for step in ('received', 'dispatched', 'arrived'):
            self.assertEqual(self.hub_set(token, pk, step).json()['status'], step)
            self.assertEqual(self.me().json()['activeSos']['status'], step)
        self.assertTrue(AuditLog.objects.filter(action='sos.arrived', target=str(pk)).exists())

    def test_status_never_moves_backward(self):
        pk = self.sos().json()['id']
        token = self.hub_token()
        self.hub_set(token, pk, 'dispatched')
        self.assertEqual(self.hub_set(token, pk, 'received').json()['status'], 'dispatched')

    def test_closed_request_stays_closed(self):
        pk = self.sos().json()['id']
        self.send('app-sos-action', pk=pk, action='cancel')
        self.assertEqual(self.hub_set(self.hub_token(), pk, 'arrived').json()['status'], 'cancelled')

    def test_hub_can_resolve(self):
        pk = self.sos().json()['id']
        self.assertEqual(self.hub_set(self.hub_token(), pk, 'resolved').json()['status'], 'resolved')
        self.assertIsNone(self.me().json()['activeSos'])

    def test_bad_status_unknown_id_and_weak_token(self):
        pk = self.sos().json()['id']
        token = self.hub_token()
        self.assertEqual(self.hub_set(token, pk, 'sent').status_code, 400)
        self.assertEqual(self.hub_set(token, pk, 'banana').status_code, 400)
        self.assertEqual(self.hub_set(token, pk + 99, 'received').status_code, 404)
        weak = self.hub_token(scopes=(SCOPE_INGEST,))
        self.assertEqual(self.hub_set(weak, pk, 'received').status_code, 403)


class HubResidentListTests(SosBase):
    def hub_residents(self, token):
        return self.client.get(reverse('device-residents'), HTTP_AUTHORIZATION='Bearer ' + token)

    def test_needs_the_sync_scope(self):
        self.assertEqual(self.client.get(reverse('device-residents')).status_code, 401)
        self.assertEqual(self.hub_residents(self.hub_token(scopes=(SCOPE_INGEST,))).status_code, 403)

    def test_lists_app_residents_without_secrets(self):
        make_resident(username='ben', phone='+639170000009')
        rows = self.hub_residents(self.hub_token()).json()['residents']
        self.assertEqual([r['username'] for r in rows], ['ana', 'ben'])
        self.assertEqual(rows[0]['name'], 'Ana Cruz')
        self.assertEqual(rows[0]['phone'], '+639170000001')
        self.assertFalse(rows[0]['phoneVerified'])
        self.assertEqual(set(rows[0]), {'username', 'name', 'phone', 'address', 'phoneVerified', 'createdAt'})
