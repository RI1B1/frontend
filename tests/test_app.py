import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from app.config import Settings
from app.main import app, settings
from app.services.api_client import create_api_client


class ApplicationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        )

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_homepage_renders_configured_app_name(self):
        response = await self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(settings.app_name, response.text)

    async def test_each_feature_has_a_rendered_starter_page(self):
        feature_pages = (
            ("/auth/login", "Selamat Datang!"),
            ("/customer/", "Area fitur: Customer"),
            ("/driver/", "Area fitur: Driver"),
            ("/chat/", "Area fitur: Chat"),
            ("/admin/", "Area fitur: Admin"),
        )

        for path, heading in feature_pages:
            with self.subTest(path=path):
                response = await self.client.get(path)

                self.assertEqual(response.status_code, 200)
                self.assertIn(heading, response.text)

    async def test_driver_order_detail_renders_api_order_fields(self):
        order = {
            "id": 42,
            "status": "OPEN",
            "service_type": {"id": 1, "name": "Antar-Jemput", "code": "ANTAR_JEMPUT"},
            "customer": {"id": 7, "name": "Nadia"},
            "driver": None,
            "pickup_location": {
                "id": 1,
                "name": "Gerbang Utama UGM",
                "category": "Gerbang",
                "latitude": None,
                "longitude": None,
            },
            "destination_location": {
                "id": 2,
                "name": "Perpustakaan UGM",
                "category": "Gedung",
                "latitude": None,
                "longitude": None,
            },
            "service_request_type": None,
            "item_description": "Antar ke perpustakaan",
            "passenger_count": 2,
            "optional_cost_expectation": "50000",
            "notes": "Saya membawa dua tas.",
        }

        def backend_handler(request):
            self.assertEqual(request.url.path, "/api/v1/orders/42")
            self.assertEqual(request.headers["Authorization"], "Bearer driver-token")
            return httpx.Response(200, json=order            )

        api_client = httpx.AsyncClient(
            base_url="https://backend.example.test",
            transport=httpx.MockTransport(backend_handler),
        )
        self.client.cookies.set("access_token", "driver-token")
        with patch("app.router.driver.create_api_client", return_value=api_client):
            response = await self.client.get("/driver/orders/42")

        self.assertEqual(response.status_code, 200)
        for expected_text in (
            "Detail Order #42",
            "Nadia",
            "Antar-Jemput",
            "Gerbang Utama UGM",
            "Perpustakaan UGM",
            "Antar ke perpustakaan",
            "Saya membawa dua tas.",
            "Rp 50.000",
            "Terima Order",
        ):
            with self.subTest(expected_text=expected_text):
                self.assertIn(expected_text, response.text)

    async def test_driver_order_detail_redirects_without_login(self):
        response = await self.client.get("/driver/orders/42")

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/auth/login")

    async def test_driver_order_detail_hides_accept_button_for_non_open_order(self):
        order = {
            "id": 42,
            "status": "ACCEPTED",
            "service_type": {"id": 1, "name": "Antar-Jemput", "code": "ANTAR_JEMPUT"},
            "customer": {"id": 7, "name": "Nadia"},
            "pickup_location": None,
            "destination_location": None,
            "service_request_type": None,
            "item_description": None,
            "passenger_count": None,
            "optional_cost_expectation": None,
            "notes": None,
        }
        api_client = httpx.AsyncClient(
            base_url="https://backend.example.test",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json=order)
            ),
        )
        self.client.cookies.set("access_token", "driver-token")
        with patch("app.router.driver.create_api_client", return_value=api_client):
            response = await self.client.get("/driver/orders/42")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Sudah Diterima", response.text)
        self.assertNotIn("Terima Order", response.text)
        self.assertIn("Belum dicantumkan", response.text)

    async def test_driver_can_accept_an_order_through_backend_api(self):
        def backend_handler(request):
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url.path, "/api/v1/orders/42/accept")
            self.assertEqual(request.headers["Authorization"], "Bearer driver-token")
            return httpx.Response(200, json={"success": True, "data": None, "meta": None})

        api_client = httpx.AsyncClient(
            base_url="https://backend.example.test",
            transport=httpx.MockTransport(backend_handler),
        )
        self.client.cookies.set("access_token", "driver-token")
        with patch("app.router.driver.create_api_client", return_value=api_client):
            response = await self.client.post("/driver/orders/42/accept")

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/driver/orders/42?accepted=1")

    async def test_static_stylesheet_is_served(self):
        response = await self.client.get("/static/css/style.css")

        self.assertEqual(response.status_code, 200)
        self.assertIn(".feature-list", response.text)

    def test_api_client_requires_a_configured_backend_url(self):
        settings_without_api = Settings(
            _env_file=None,
            backend_api_base_url=None,
        )

        with self.assertRaisesRegex(RuntimeError, "APP_BACKEND_API_BASE_URL"):
            create_api_client(settings_without_api)

    async def test_api_client_uses_the_configured_backend_url(self):
        configured_settings = Settings(
            _env_file=None,
            backend_api_base_url="https://backend.example.test/api/",
        )
        api_client = create_api_client(configured_settings)

        try:
            self.assertEqual(str(api_client.base_url), "https://backend.example.test/api/")
        finally:
            await api_client.aclose()

    def test_settings_read_the_documented_environment_variables(self):
        with patch.dict(
            "os.environ",
            {
                "APP_NAME": "Test App",
                "APP_ENV": "test",
                "APP_DEBUG": "false",
            },
        ):
            configured_settings = Settings(_env_file=None)

        self.assertEqual(configured_settings.app_name, "Test App")
        self.assertEqual(configured_settings.environment, "test")
        self.assertFalse(configured_settings.debug)

    def test_example_environment_file_can_be_copied_as_is(self):
        example_settings = Settings(
            _env_file=Path(__file__).resolve().parents[1] / ".env.example",
        )

        self.assertEqual(example_settings.app_name, "AnterinDong")
        self.assertTrue(example_settings.debug)
        self.assertEqual(
            str(example_settings.backend_api_base_url),
            "https://backend-rab7.onrender.com/",
        )


if __name__ == "__main__":
    unittest.main()
