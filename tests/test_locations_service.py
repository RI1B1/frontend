import unittest
from unittest.mock import patch

import httpx

from app.services.location_api import (
    Location,
    LocationAPIError,
    get_active_locations,
    get_location,
    validate_location_pair,
)

LOCATIONS_BODY = {
    "locations": [
        {"id": 1, "name": "Fakultas Teknik", "description": "Area Fakultas Teknik", "is_active": True},
        {"id": 2, "name": "Perpustakaan Pusat", "description": "Area Perpustakaan Pusat", "is_active": True},
        {"id": 3, "name": "Lokasi Lama", "description": "Nonaktif", "is_active": False},
    ]
}


def make_client(handler):
    """Client sinkron dengan transport tiruan, menggantikan create_api_client().

    base_url SENGAJA berakhiran /api/v1/ seperti client asli (lihat
    app/services/api_client.py). Dengan begitu tes ini gagal bila service
    salah memakai path berawalan /api/v1 (jadi /api/v1/api/v1/locations).
    """
    return httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url="http://backend.test/api/v1/",
    )


def patched_client(handler):
    return patch(
        "app.services.location_api.create_api_client",
        side_effect=lambda: make_client(handler),
    )


class GetActiveLocationsTests(unittest.TestCase):
    def test_returns_only_active_locations_with_bearer_header(self):
        seen = {}

        def handler(request):
            seen["path"] = request.url.path
            seen["auth"] = request.headers.get("Authorization")
            return httpx.Response(200, json=LOCATIONS_BODY)

        with patched_client(handler):
            locations = get_active_locations("tok123")

        self.assertEqual([loc.id for loc in locations], [1, 2])
        self.assertEqual(seen["path"], "/api/v1/locations")
        self.assertEqual(seen["auth"], "Bearer tok123")

    def test_empty_list_is_valid_not_an_error(self):
        with patched_client(lambda request: httpx.Response(200, json={"locations": []})):
            self.assertEqual(get_active_locations("tok"), [])

    def test_missing_token_is_unauthorized_without_calling_backend(self):
        with patch("app.services.location_api.create_api_client") as factory:
            for token in (None, ""):
                with self.subTest(token=token):
                    with self.assertRaises(LocationAPIError) as ctx:
                        get_active_locations(token)
                    self.assertEqual(ctx.exception.kind, "unauthorized")
            factory.assert_not_called()

    def test_http_errors_are_mapped_to_friendly_kinds(self):
        cases = (
            (401, "unauthorized", 401),
            (403, "forbidden", 403),
            (404, "not_found", 404),
            (500, "unavailable", 503),
            (503, "unavailable", 503),
            (418, "unexpected", 502),
        )
        for status, kind, page_status in cases:
            with self.subTest(status=status):
                with patched_client(lambda request, s=status: httpx.Response(s, json={"detail": "x"})):
                    with self.assertRaises(LocationAPIError) as ctx:
                        get_active_locations("tok")
                self.assertEqual(ctx.exception.kind, kind)
                self.assertEqual(ctx.exception.http_status, page_status)

    def test_backend_down_and_timeout_are_unavailable(self):
        for exc in (httpx.ConnectError("refused"), httpx.ReadTimeout("slow")):
            with self.subTest(exc=type(exc).__name__):
                def handler(request, error=exc):
                    raise error

                with patched_client(handler):
                    with self.assertRaises(LocationAPIError) as ctx:
                        get_active_locations("tok")
                self.assertEqual(ctx.exception.kind, "unavailable")

    def test_unconfigured_backend_url_is_unavailable(self):
        with patch("app.services.location_api.create_api_client", side_effect=RuntimeError("belum diisi")):
            with self.assertRaises(LocationAPIError) as ctx:
                get_active_locations("tok")
        self.assertEqual(ctx.exception.kind, "unavailable")

    def test_invalid_json_or_shape_is_unexpected(self):
        bad_responses = (
            httpx.Response(200, content=b"bukan json"),
            httpx.Response(200, json=[]),
            httpx.Response(200, json={"data": []}),
            httpx.Response(200, json={"locations": "x"}),
            httpx.Response(200, json={"locations": [{"id": 1}]}),
        )
        for response in bad_responses:
            with self.subTest(body=response.content[:30]):
                with patched_client(lambda request, r=response: r):
                    with self.assertRaises(LocationAPIError) as ctx:
                        get_active_locations("tok")
                self.assertEqual(ctx.exception.kind, "unexpected")

    def test_is_active_must_be_boolean_true(self):
        body = {"locations": [{"id": 1, "name": "A", "description": None, "is_active": "true"}]}
        with patched_client(lambda request: httpx.Response(200, json=body)):
            self.assertEqual(get_active_locations("tok"), [])


class GetLocationTests(unittest.TestCase):
    def test_returns_location_even_when_inactive(self):
        body = {"id": 3, "name": "Lama", "description": "d", "is_active": False}
        seen = {}

        def handler(request):
            seen["path"] = request.url.path
            return httpx.Response(200, json=body)

        with patched_client(handler):
            location = get_location(3, "tok")

        self.assertEqual(seen["path"], "/api/v1/locations/3")
        self.assertFalse(location.is_active)

    def test_404_is_not_found(self):
        with patched_client(lambda request: httpx.Response(404, json={"detail": "x"})):
            with self.assertRaises(LocationAPIError) as ctx:
                get_location(999, "tok")
        self.assertEqual(ctx.exception.kind, "not_found")

    def test_non_numeric_id_never_reaches_backend(self):
        with patch("app.services.location_api.create_api_client") as factory:
            with self.assertRaises(LocationAPIError) as ctx:
                get_location("1/../../admin", "tok")
            factory.assert_not_called()
        self.assertEqual(ctx.exception.kind, "not_found")


class ValidateLocationPairTests(unittest.TestCase):
    def setUp(self):
        self.active = [Location(1, "A", "", True), Location(2, "B", "", True)]

    def test_valid_pair_returns_integers(self):
        self.assertEqual(validate_location_pair("1", "2", self.active), (1, 2, {}))

    def test_trims_whitespace(self):
        self.assertEqual(validate_location_pair(" 2 ", "1", self.active)[:2], (2, 1))

    def test_empty_values_are_required_errors(self):
        pickup, destination, errors = validate_location_pair("", None, self.active)
        self.assertIsNone(pickup)
        self.assertIsNone(destination)
        self.assertEqual(set(errors), {"pickup_location_id", "destination_location_id"})
        self.assertIn("wajib", errors["pickup_location_id"])

    def test_inactive_or_garbage_ids_are_rejected(self):
        _, _, errors = validate_location_pair("3", "abc", self.active)
        self.assertIn("tidak tersedia", errors["pickup_location_id"])
        self.assertIn("tidak tersedia", errors["destination_location_id"])

    def test_same_location_only_rejected_when_requested(self):
        self.assertEqual(validate_location_pair("1", "1", self.active)[2], {})
        _, _, errors = validate_location_pair("1", "1", self.active, reject_same=True)
        self.assertEqual(list(errors), ["destination_location_id"])


if __name__ == "__main__":
    unittest.main()
