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
            ("/auth/login", "Area fitur: Auth"),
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

    async def test_driver_availability_reads_and_updates_backend_status(self):
        requests = []

        def handle_api_request(request):
            requests.append(request)
            self.assertEqual(request.headers["authorization"], "Bearer test-token")
            if request.method == "GET":
                return httpx.Response(
                    200,
                    json={"success": True, "data": {"availability_status": "INACTIVE"}},
                )
            self.assertEqual(request.method, "PATCH")
            self.assertEqual(
                request.read(),
                b'{"availability_status":"ACTIVE"}',
            )
            return httpx.Response(
                200,
                json={"success": True, "data": {"availability_status": "ACTIVE"}},
            )

        self.client.cookies.set("access_token", "test-token")
        with patch(
            "app.router.driver.create_api_client",
            side_effect=lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(handle_api_request),
                base_url="https://backend.test",
            ),
        ):
            page = await self.client.get("/driver/")
            update = await self.client.post(
                "/driver/availability",
                data={"availability_status": "ACTIVE"},
            )

        self.assertEqual(page.status_code, 200)
        self.assertIn("Status saat ini:", page.text)
        self.assertIn("Nonaktif", page.text)
        self.assertEqual(update.status_code, 200)
        self.assertIn("Aktif", update.text)
        self.assertIn("berhasil diperbarui", update.text)
        self.assertEqual([request.method for request in requests], ["GET", "PATCH"])

    async def test_driver_order_status_uses_current_order_and_updates_via_api(self):
        requests = []
        order = {
            "id": 12,
            "status": "ACCEPTED",
            "destination_location": {"name": "Kampus UGM"},
            "created_at": "2026-11-30T10:00:00Z",
            "updated_at": "2026-11-30T10:00:00Z",
        }

        def handle_api_request(request):
            requests.append(request)
            self.assertEqual(request.headers["authorization"], "Bearer test-token")
            if request.method == "GET":
                return httpx.Response(
                    200,
                    json={"success": True, "data": [order]},
                )
            self.assertEqual(request.url.path, "/api/v1/orders/12/status")
            self.assertEqual(request.read(), b'{"status":"ON_THE_WAY"}')
            return httpx.Response(200, json={"success": True})

        self.client.cookies.set("access_token", "test-token")
        with patch(
            "app.router.driver.create_api_client",
            side_effect=lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(handle_api_request),
                base_url="https://backend.test",
            ),
        ):
            page = await self.client.get("/driver/status")
            update = await self.client.post(
                "/driver/status/12",
                data={"target_status": "ON_THE_WAY"},
            )

        self.assertEqual(page.status_code, 200)
        self.assertIn("ORD-012", page.text)
        self.assertIn("Kampus UGM", page.text)
        self.assertIn("Pesanan diterima", page.text)
        self.assertIn("Ubah status: Dalam perjalanan", page.text)
        self.assertEqual(update.status_code, 303)
        self.assertEqual(update.headers["location"], "/driver/status")
        self.assertEqual([request.method for request in requests], ["GET", "GET", "PATCH"])

    async def test_driver_rejects_skipped_order_status_transition(self):
        requests = []
        order = {
            "id": 12,
            "status": "ACCEPTED",
            "destination_location": {"name": "Kampus UGM"},
        }

        def handle_api_request(request):
            requests.append(request)
            return httpx.Response(200, json={"success": True, "data": [order]})

        self.client.cookies.set("access_token", "test-token")
        with patch(
            "app.router.driver.create_api_client",
            side_effect=lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(handle_api_request),
                base_url="https://backend.test",
            ),
        ):
            response = await self.client.post(
                "/driver/status/12",
                data={"target_status": "COMPLETED"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Perubahan status order tidak sesuai urutan.", response.text)
        self.assertEqual([request.method for request in requests], ["GET"])

    async def test_driver_history_renders_api_orders_and_empty_state(self):
        requests = []
        history = [
            {
                "id": 4,
                "status": "COMPLETED",
                "destination_location": {"name": "Perpustakaan"},
                "created_at": "2026-11-28T04:30:00Z",
                "updated_at": "2026-11-28T05:00:00Z",
            }
        ]

        def handle_api_request(request):
            requests.append(request)
            if len(requests) == 1:
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "data": history,
                        "meta": {"page": 1, "limit": 100, "total": 1},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [],
                    "meta": {"page": 1, "limit": 100, "total": 0},
                },
            )

        self.client.cookies.set("access_token", "test-token")
        with patch(
            "app.router.driver.create_api_client",
            side_effect=lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(handle_api_request),
                base_url="https://backend.test",
            ),
        ):
            page_with_orders = await self.client.get("/driver/history")
            empty_page = await self.client.get("/driver/history")

        self.assertEqual(page_with_orders.status_code, 200)
        self.assertIn("ORD-004", page_with_orders.text)
        self.assertIn("Perpustakaan", page_with_orders.text)
        self.assertIn("Selesai", page_with_orders.text)
        self.assertEqual(empty_page.status_code, 200)
        self.assertIn("Belum ada riwayat pesanan.", empty_page.text)
        self.assertTrue(all(request.url.params["limit"] == "100" for request in requests))

    async def test_driver_history_loads_every_page_from_backend(self):
        requests = []
        orders = [
            {
                "id": order_id,
                "status": "COMPLETED",
                "destination_location": {"name": f"Tujuan {order_id}"},
                "created_at": "2026-11-28T04:30:00Z",
                "updated_at": "2026-11-28T05:00:00Z",
            }
            for order_id in range(1, 102)
        ]

        def handle_api_request(request):
            requests.append(request)
            page_number = int(request.url.params["page"])
            start = (page_number - 1) * 100
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": orders[start : start + 100],
                    "meta": {"page": page_number, "limit": 100, "total": 101},
                },
            )

        self.client.cookies.set("access_token", "test-token")
        with patch(
            "app.router.driver.create_api_client",
            side_effect=lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(handle_api_request),
                base_url="https://backend.test",
            ),
        ):
            response = await self.client.get("/driver/history")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Tujuan 101", response.text)
        self.assertEqual([request.url.params["page"] for request in requests], ["1", "2"])

    async def test_driver_pages_show_session_and_backend_errors(self):
        response_requests = []

        def unauthorized_request(request):
            response_requests.append(request)
            return httpx.Response(401, json={"detail": "Unauthorized"})

        with patch(
            "app.router.driver.create_api_client",
            side_effect=lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(unauthorized_request),
                base_url="https://backend.test",
            ),
        ):
            no_session = await self.client.get("/driver/")
            self.client.cookies.set("access_token", "expired-token")
            expired_session = await self.client.get("/driver/history")

        self.assertEqual(no_session.status_code, 200)
        self.assertIn("Sesi login tidak ditemukan", no_session.text)
        self.assertEqual(expired_session.status_code, 200)
        self.assertIn("Sesi login tidak valid atau sudah berakhir", expired_session.text)
        self.assertEqual(len(response_requests), 1)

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
