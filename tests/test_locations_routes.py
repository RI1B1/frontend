import unittest
from unittest.mock import MagicMock, patch

import httpx

from app.main import app
from app.services.location_api import Location, LocationAPIError

CUSTOMER = {"name": "Customer", "role": "CUSTOMER"}
LOCS = [
    Location(1, "Fakultas Teknik", "Area Fakultas Teknik", True),
    Location(2, "Toko Sekitar Kampus", "", True),
]


class LocationRoutesTests(unittest.IsolatedAsyncioTestCase):
    """Pola yang sama dengan tests/test_customer_order_flows.py: cek_akses dan token di-patch."""

    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        )
        for target, kwargs in (
            ("app.router.locations.cek_akses", {"return_value": (CUSTOMER, None)}),
            ("app.router.locations._get_token", {"return_value": "tok123"}),
        ):
            patcher = patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_catalog_lists_locations_with_name_and_description(self):
        with patch("app.router.locations.get_active_locations", return_value=LOCS) as svc:
            response = await self.client.get("/locations")
        svc.assert_called_once_with("tok123")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Area fitur: Lokasi", response.text)
        self.assertIn("Fakultas Teknik", response.text)
        self.assertIn("Area Fakultas Teknik", response.text)
        self.assertIn("Belum ada deskripsi.", response.text)
        self.assertIn('href="/locations/1"', response.text)

    async def test_catalog_page_shows_navbar_for_logged_in_customer(self):
        with patch("app.router.locations.get_active_locations", return_value=LOCS):
            response = await self.client.get("/locations")
        self.assertIn("Customer (CUSTOMER)", response.text)
        self.assertIn('href="/locations"', response.text)  # link menu "Lokasi" di base.html

    async def test_catalog_empty_state(self):
        with patch("app.router.locations.get_active_locations", return_value=[]):
            response = await self.client.get("/locations")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Belum ada lokasi aktif", response.text)

    async def test_catalog_shows_friendly_message_when_backend_unavailable(self):
        error = LocationAPIError("unavailable")
        with patch("app.router.locations.get_active_locations", side_effect=error):
            response = await self.client.get("/locations")
        self.assertEqual(response.status_code, 503)
        self.assertIn("Coba lagi", response.text)
        self.assertNotIn("Traceback", response.text)

    async def test_catalog_redirects_to_login_when_backend_says_401(self):
        error = LocationAPIError("unauthorized", 401)
        with patch("app.router.locations.get_active_locations", side_effect=error):
            response = await self.client.get("/locations")
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/auth/login")

    async def test_detail_shows_location(self):
        with patch("app.router.locations.get_location", return_value=LOCS[0]) as svc:
            response = await self.client.get("/locations/1")
        svc.assert_called_once_with(1, "tok123")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Aktif, dapat dipilih", response.text)
        self.assertIn('href="/locations"', response.text)

    async def test_detail_inactive_location_warns_it_cannot_be_selected(self):
        inactive = Location(3, "Lokasi Lama", "x", False)
        with patch("app.router.locations.get_location", return_value=inactive):
            response = await self.client.get("/locations/3")
        self.assertEqual(response.status_code, 200)
        self.assertIn("tidak dapat dipilih untuk pesanan baru", response.text)

    async def test_detail_404_is_friendly(self):
        error = LocationAPIError("not_found", 404)
        with patch("app.router.locations.get_location", side_effect=error):
            response = await self.client.get("/locations/999")
        self.assertEqual(response.status_code, 404)
        self.assertIn("Lokasi tidak ditemukan", response.text)

    async def test_detail_non_numeric_id_is_404_without_calling_backend(self):
        with patch("app.router.locations.get_location", MagicMock()) as svc:
            response = await self.client.get("/locations/abc")
        self.assertEqual(response.status_code, 404)
        svc.assert_not_called()


class LocationAccessTests(unittest.IsolatedAsyncioTestCase):
    """Tanpa patch: memakai cek_akses asli, jadi cookie yang tidak ada tidak memanggil Backend."""

    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        )

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_catalog_without_login_redirects_to_login(self):
        response = await self.client.get("/locations")
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/auth/login")

    async def test_detail_without_login_redirects_to_login(self):
        response = await self.client.get("/locations/1")
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/auth/login")

    async def test_unknown_role_gets_403(self):
        with patch("app.router.auth.get_user", return_value={"name": "X", "role": "TAMU"}):
            response = await self.client.get("/locations", headers={"Cookie": "access_token=t"})
        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
