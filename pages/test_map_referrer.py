from django.test import TestCase


class MapReferrerPolicyTests(TestCase):
    POLICY = "strict-origin-when-cross-origin"

    def test_flood_map_sends_an_origin_referrer_to_tile_servers(self):
        response = self.client.get("/flood-map/")
        self.assertEqual(response["Referrer-Policy"], self.POLICY)

    def test_phone_app_sends_an_origin_referrer_to_tile_servers(self):
        response = self.client.get("/app/")
        self.assertEqual(response["Referrer-Policy"], self.POLICY)

    def test_other_pages_keep_the_strict_policy(self):
        response = self.client.get("/")
        self.assertEqual(response["Referrer-Policy"], "same-origin")
