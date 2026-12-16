"""Water theme (phase 4): the home page gauge, zone gauge tubes, the theme switch and CSP safety."""
import re
from datetime import timedelta

from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone

from pages.models import HubHeartbeat, ZoneStatus

STATIC = settings.BASE_DIR / "static"


def zone(key, state, level=100.0, minutes_ago=1):
    return ZoneStatus.objects.create(key=key, name=key.upper(), state=state, level_cm=level,
                                     measured_at=timezone.now() - timedelta(minutes=minutes_ago))


def hub_live():
    HubHeartbeat.objects.update_or_create(pk=1, defaults={"last_seen": timezone.now()})


@override_settings(DEBUG=False)
class HeroGaugeTests(TestCase):
    def test_no_data_shows_a_calm_gauge(self):
        html = self.client.get("/").content.decode()
        self.assertIn('class="hero-section level-none"', html)
        self.assertIn("Waiting for the first sensor reading", html)
        self.assertIn("No live reading", html)

    def test_gauge_follows_the_highest_risk_zone(self):
        hub_live()
        zone("z1", "normal", 70)
        zone("z2", "watch", 140)
        zone("z3", "alert", 170)
        html = self.client.get("/").content.decode()
        self.assertIn('class="hero-section level-alert"', html)
        self.assertIn("Z3", html)
        self.assertIn("170 cm", html)
        self.assertIn("Live readings, updated", html)

    def test_stale_hub_never_shows_a_risk_level(self):
        HubHeartbeat.objects.create(last_seen=timezone.now() - timedelta(hours=2))
        zone("z3", "alert", 170, minutes_ago=120)
        html = self.client.get("/").content.decode()
        self.assertIn('class="hero-section level-none"', html)
        self.assertIn("Readings delayed since", html)


@override_settings(DEBUG=False)
class ZoneTubeTests(TestCase):
    def test_tube_only_for_fresh_readings(self):
        hub_live()
        zone("z1", "normal", 70)
        zone("z4", "offline", None)
        html = self.client.get("/water-levels/").content.decode()
        cards = re.findall(r'<li class="zone zone-(\w+)">(.*?)</li>', html, re.S)
        tubes = {state: "zone-tube" in body for state, body in cards}
        self.assertEqual(tubes, {"normal": True, "offline": False})


@override_settings(DEBUG=False)
class ThemeSwitchTests(TestCase):
    def test_theme_script_loads_without_blocking(self):
        html = self.client.get("/").content.decode()
        head = html.split("</head>")[0]
        self.assertRegex(head, r'<script src="[^"]*js/theme\.js" defer>')
        self.assertIn('class="theme-switch"', html)
        for value in ("auto", "light", "dark"):
            self.assertIn(f'data-theme-value="{value}"', html)

    def test_dark_theme_tokens_exist(self):
        css = (STATIC / "css/site.css").read_text()
        self.assertIn(':root[data-theme="dark"]', css)
        # Auto works with no script at all: the device setting picks dark unless Light was chosen.
        self.assertIn("@media (prefers-color-scheme: dark)", css)
        self.assertIn(':root:not([data-theme="light"])', css)
        self.assertIn("prefers-reduced-motion: reduce", css)

    def test_pages_stay_within_the_content_security_policy(self):
        """style-src and script-src are 'self' only, so no inline styles or scripts."""
        hub_live()
        zone("z3", "alert", 170)
        for path in ("/", "/water-levels/", "/flood-map/", "/alerts-events/"):
            response = self.client.get(path)
            html = response.content.decode()
            self.assertNotRegex(html, r'\sstyle="', path)
            scripts = re.findall(r"<script(?![^>]*\ssrc=)(?![^>]*application/ld\+json)[^>]*>", html)
            self.assertEqual(scripts, [], path)
            self.assertNotIn("unsafe-inline", response["Content-Security-Policy"])
