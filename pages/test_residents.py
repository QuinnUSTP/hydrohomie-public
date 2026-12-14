import json
from datetime import timedelta

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from pages.models import RateLimitBucket, Resident, ResidentSession

FORM = {
    'name': 'Quinn Castro',
    'username': 'Nardandersen',
    'phone': '+639665891429',
    'address': 'NHA, Kauswagan, Cagayan de Oro City',
    'emergencyContact': '09665891429',
    'password': 'correct horse 42',
}


class ResidentTestCase(TestCase):
    def post(self, name, data, token=None):
        extra = {'HTTP_AUTHORIZATION': 'Bearer ' + token} if token else {}
        return self.client.post(reverse(name), data=json.dumps(data),
                                content_type='application/json', **extra)

    def signup(self, **changes):
        body = dict(FORM)
        body.update(changes)
        return self.post('app-register', body)

    def me(self, token=None):
        extra = {'HTTP_AUTHORIZATION': 'Bearer ' + token} if token else {}
        return self.client.get(reverse('app-me'), **extra)


@override_settings(RESIDENT_ACCOUNTS_OPEN=True)
class SignUpTests(ResidentTestCase):
    def test_sign_up_returns_token_and_safe_user(self):
        response = self.signup()
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertTrue(data['token'].startswith('hr_'))
        user = data['user']
        self.assertEqual((user['username'], user['phone'], user['emergencyContact']),
                         ('nardandersen', '+639665891429', '+639665891429'))
        self.assertFalse(user['phoneVerified'])
        self.assertNotIn('password', json.dumps(data).lower())

    def test_password_is_hashed_and_token_is_not_stored(self):
        data = self.signup().json()
        self.assertNotIn('correct horse', Resident.objects.get().password_hash)
        self.assertNotEqual(ResidentSession.objects.get().token_hash, data['token'])

    def test_local_number_formats_are_normalised(self):
        self.signup(phone='0966 589 1429')
        self.assertEqual(Resident.objects.get().phone, '+639665891429')

    def test_bad_input_is_rejected(self):
        for changes in ({'name': ''}, {'username': 'a b'}, {'username': 'ab'}, {'phone': '12345'},
                        {'emergencyContact': 'abc'}, {'password': 'short'}, {'password': 12345678}):
            RateLimitBucket.objects.all().delete()
            self.assertEqual(self.signup(**changes).status_code, 400, changes)
        self.assertEqual(Resident.objects.count(), 0)

    def test_non_json_body_is_rejected(self):
        response = self.client.post(reverse('app-register'), data='nope', content_type='application/json')
        self.assertEqual(response.status_code, 400)

    def test_duplicate_username_or_phone(self):
        self.assertEqual(self.signup().status_code, 201)
        self.assertEqual(self.signup(phone='09171234567').status_code, 409)
        self.assertEqual(self.signup(username='someone').status_code, 409)
        self.assertEqual(Resident.objects.count(), 1)

    def test_sign_up_is_rate_limited_per_address(self):
        for i in range(5):
            response = self.signup(username='resident%d' % i, phone='0966589142%d' % i)
            self.assertEqual(response.status_code, 201)
        self.assertEqual(self.signup(username='resident9', phone='09171234567').status_code, 429)


@override_settings(RESIDENT_ACCOUNTS_OPEN=True)
class SignInTests(ResidentTestCase):
    def setUp(self):
        self.token = self.signup().json()['token']

    def login(self, ident, password=FORM['password']):
        return self.post('app-login', {'username': ident, 'password': password})

    def test_sign_in_by_username_or_phone(self):
        for ident in ('Nardandersen', 'nardandersen', '+639665891429', '09665891429'):
            response = self.login(ident)
            self.assertEqual(response.status_code, 200, ident)
            self.assertTrue(response.json()['token'].startswith('hr_'))

    def test_wrong_password_and_unknown_user(self):
        self.assertEqual(self.login('nardandersen', 'wrong password').status_code, 401)
        self.assertEqual(self.login('nobody-here').status_code, 401)

    def test_lockout_after_five_failures(self):
        for _ in range(5):
            self.assertEqual(self.login('nardandersen', 'wrong password').status_code, 401)
        self.assertEqual(self.login('nardandersen').status_code, 429)

    def test_me_and_logout(self):
        self.assertEqual(self.me().status_code, 401)
        self.assertEqual(self.me('hr_not-a-real-token').status_code, 401)
        response = self.me(self.token)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['user']['username'], 'nardandersen')
        self.assertEqual(self.post('app-logout', {}, token=self.token).status_code, 200)
        self.assertEqual(self.me(self.token).status_code, 401)

    def test_expired_session_is_refused(self):
        ResidentSession.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.me(self.token).status_code, 401)


@override_settings(RESIDENT_ACCOUNTS_OPEN=False)
class ClosedByDefaultTests(ResidentTestCase):
    def test_routes_stay_closed_and_create_nothing(self):
        self.assertEqual(self.signup().status_code, 503)
        self.assertEqual(self.post('app-login', {'username': 'x', 'password': 'y'}).status_code, 503)
        self.assertEqual(Resident.objects.count(), 0)
        self.assertEqual(self.me().status_code, 401)
