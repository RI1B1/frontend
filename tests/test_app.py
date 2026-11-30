import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import httpx
from starlette.requests import Request

from app.config import Settings
from app.main import app, settings
from app.router.auth import get_application
from app.services.api_client import (
    api_accept_order,
    api_apply_driver,
    api_get_available_orders,
    api_get_driver_availability,
    api_update_driver_availability,
    create_api_client,
)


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

    async def test_auth_login_route_uses_shared_stylesheet(self):
        response = await self.client.get("/auth/login")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Masuk ke AnterinDong", response.text)
        self.assertIn('href="/static/css/style.css"', response.text)

    async def test_login_reports_missing_backend_configuration(self):
        with patch(
            "app.router.auth.api_login",
            side_effect=RuntimeError("backend URL missing"),
        ):
            response = await self.client.post(
                "/auth/login",
                data={"email": "test@mail.ugm.ac.id", "password": "test-password"},
            )

        self.assertEqual(response.status_code, 503)
        self.assertIn("APP_BACKEND_API_BASE_URL", response.text)

    async def test_signed_out_navigation_shows_login_and_register(self):
        response = await self.client.get("/")

        self.assertIn('class="navbar"', response.text)
        self.assertIn('class="container nav-wrapper"', response.text)
        self.assertIn('class="nav-menu"', response.text)
        self.assertIn('href="/auth/login">Masuk</a>', response.text)
        self.assertIn('href="/auth/register">Daftar</a>', response.text)

    async def test_legacy_auth_urls_redirect_to_prefixed_routes(self):
        for path, target in (
            ("/login", "/auth/login"),
            ("/register", "/auth/register"),
        ):
            with self.subTest(path=path):
                response = await self.client.get(path)

                self.assertEqual(response.status_code, 307)
                self.assertEqual(response.headers["location"], target)

    async def test_role_pages_redirect_unauthenticated_users(self):
        protected_pages = (
            "/customer/",
            "/customer/antar-jemput",
            "/driver/",
            "/chat/",
            "/admin/",
        )

        for path in protected_pages:
            with self.subTest(path=path):
                response = await self.client.get(path)

                self.assertEqual(response.status_code, 303)
                self.assertEqual(response.headers["location"], "/auth/login")

    async def test_role_pages_allow_the_matching_role(self):
        protected_pages = (
            ("/customer/", "CUSTOMER"),
            ("/driver/", "DRIVER"),
            ("/chat/", "CUSTOMER"),
            ("/admin/", "ADMIN"),
        )

        for path, role in protected_pages:
            with self.subTest(path=path, role=role):
                response_from_api = httpx.Response(
                    200,
                    json={
                        "id": 1,
                        "name": "Test User",
                        "email": "test@mail.ugm.ac.id",
                        "role": role,
                    },
                )
                with (
                    patch("app.router.auth.api_me", return_value=response_from_api),
                    patch(
                        "app.router.driver.api_get_driver_availability",
                        return_value=httpx.Response(
                            200,
                            json={
                                "success": True,
                                "data": {"availability_status": "INACTIVE"},
                            },
                        ),
                    ),
                    patch(
                        "app.router.driver.api_get_available_orders",
                        return_value=httpx.Response(
                            200,
                            json={"success": True, "data": []},
                        ),
                    ),
                ):
                    response = await self.client.get(
                        path, cookies={"access_token": "test-token"}
                    )

                self.assertEqual(response.status_code, 200)

    async def test_customer_order_submission_matches_backend_contract(self):
        response_from_api = httpx.Response(
            200,
            json={
                "id": 1,
                "name": "Test User",
                "email": "test@mail.ugm.ac.id",
                "role": "CUSTOMER",
            },
        )
        backend_client = MagicMock()
        backend_client.__enter__.return_value = backend_client
        backend_client.post.return_value = httpx.Response(201)

        with (
            patch("app.router.auth.api_me", return_value=response_from_api),
            patch(
                "app.router.customer._fetch_locations",
                return_value=[{"id": 1, "name": "Lokasi A"}, {"id": 2, "name": "Lokasi B"}],
            ),
            patch(
                "app.router.customer.create_api_client",
                return_value=backend_client,
            ),
        ):
            response = await self.client.post(
                "/customer/antar-jemput",
                cookies={"access_token": "test-token"},
                data={
                    "pickup_location_id": "1",
                    "destination_location_id": "2",
                    "passenger_count": "2",
                    "expected_cost": "15000",
                    "notes": "Tunggu di gerbang",
                },
            )

        self.assertEqual(response.status_code, 303)
        backend_client.post.assert_called_once_with(
            "orders",
            json={
                "service_type": "ANTAR_JEMPUT",
                "pickup_location_id": 1,
                "destination_location_id": 2,
                "description": "Antar-jemput 2 penumpang. Catatan: Tunggu di gerbang",
                "expected_cost": 15000.0,
            },
            headers={"Authorization": "Bearer test-token"},
        )

    def test_driver_application_reads_backend_data_envelope(self):
        response = httpx.Response(
            200,
            request=httpx.Request(
                "GET",
                "https://backend.example.test/api/v1/driver/application",
            ),
            json={
                "success": True,
                "data": {
                    "status": "PENDING",
                    "application_note": "Motor pribadi",
                    "created_at": "2026-11-30T00:00:00",
                    "user": {"id": 1, "name": "Test"},
                },
                "meta": None,
            },
        )
        request_scope = {
            "type": "http",
            "method": "GET",
            "path": "/auth/driver-application",
            "headers": [(b"cookie", b"access_token=test-token")],
            "query_string": b"",
            "server": ("testserver", 80),
            "client": ("testclient", 123),
            "scheme": "http",
            "http_version": "1.1",
        }

        with patch("app.router.auth.api_get_application", return_value=response):
            application = get_application(Request(request_scope))

        self.assertEqual(application["status"], "PENDING")
        self.assertEqual(application["application_note"], "Motor pribadi")

    def test_driver_application_request_uses_backend_contract(self):
        with patch("app.services.api_client._request") as request:
            api_apply_driver("test-token", "Motor pribadi")

        request.assert_called_once_with(
            "POST",
            "driver/applications",
            json={"application_note": "Motor pribadi"},
            headers={"Authorization": "Bearer test-token"},
        )

    def test_driver_api_requests_match_backend_contract(self):
        with patch("app.services.api_client._request") as request:
            api_get_driver_availability("test-token")
            api_get_available_orders("test-token")
            api_update_driver_availability("test-token", "ACTIVE")
            api_accept_order("test-token", 17)

        self.assertEqual(
            request.call_args_list,
            [
                call(
                    "GET",
                    "driver/availability",
                    headers={"Authorization": "Bearer test-token"},
                ),
                call(
                    "GET",
                    "orders/available",
                    headers={"Authorization": "Bearer test-token"},
                ),
                call(
                    "PATCH",
                    "driver/availability",
                    json={"availability_status": "ACTIVE"},
                    headers={"Authorization": "Bearer test-token"},
                ),
                call(
                    "POST",
                    "orders/17/accept",
                    headers={"Authorization": "Bearer test-token"},
                ),
            ],
        )

    async def test_driver_dashboard_loads_active_orders(self):
        me_response = httpx.Response(
            200,
            json={
                "id": 4,
                "name": "Driver Test",
                "email": "driver@mail.ugm.ac.id",
                "role": "DRIVER",
            },
        )
        availability_response = httpx.Response(
            200,
            json={"success": True, "data": {"availability_status": "ACTIVE"}},
        )
        orders_response = httpx.Response(
            200,
            json={
                "success": True,
                "data": [
                    {
                        "id": 17,
                        "status": "OPEN",
                        "service_type": {"name": "Antar-Jemput", "code": "ANTAR_JEMPUT"},
                        "customer": {"id": 8, "name": "Customer Test"},
                        "pickup_location": {"id": 1, "name": "Gerbang Utama"},
                        "destination_location": {"id": 2, "name": "Perpustakaan"},
                        "passenger_count": 2,
                        "optional_cost_expectation": "15000",
                        "item_description": None,
                        "notes": None,
                    }
                ],
            },
        )

        with (
            patch("app.router.auth.api_me", return_value=me_response),
            patch(
                "app.router.driver.api_get_driver_availability",
                return_value=availability_response,
            ),
            patch(
                "app.router.driver.api_get_available_orders",
                return_value=orders_response,
            ) as get_orders,
        ):
            response = await self.client.get(
                "/driver/",
                cookies={"access_token": "test-token"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Order #17", response.text)
        self.assertIn("Customer Test", response.text)
        self.assertIn("Gerbang Utama", response.text)
        self.assertIn("Terima Order", response.text)
        get_orders.assert_called_once_with("test-token")

    async def test_driver_dashboard_does_not_fetch_orders_when_inactive(self):
        me_response = httpx.Response(
            200,
            json={
                "id": 4,
                "name": "Driver Test",
                "email": "driver@mail.ugm.ac.id",
                "role": "DRIVER",
            },
        )
        availability_response = httpx.Response(
            200,
            json={"success": True, "data": {"availability_status": "INACTIVE"}},
        )

        with (
            patch("app.router.auth.api_me", return_value=me_response),
            patch(
                "app.router.driver.api_get_driver_availability",
                return_value=availability_response,
            ),
            patch("app.router.driver.api_get_available_orders") as get_orders,
        ):
            response = await self.client.get(
                "/driver/",
                cookies={"access_token": "test-token"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Kamu sedang tidak aktif", response.text)
        get_orders.assert_not_called()

    async def test_driver_can_update_availability_using_backend_field(self):
        me_response = httpx.Response(
            200,
            json={
                "id": 4,
                "name": "Driver Test",
                "email": "driver@mail.ugm.ac.id",
                "role": "DRIVER",
            },
        )
        availability_response = httpx.Response(
            200,
            json={"success": True, "data": {"availability_status": "ACTIVE"}},
        )
        update_response = httpx.Response(
            200,
            json={"success": True, "data": {"availability_status": "ACTIVE"}},
        )

        with (
            patch("app.router.auth.api_me", return_value=me_response),
            patch(
                "app.router.driver.api_update_driver_availability",
                return_value=update_response,
            ) as update_availability,
            patch(
                "app.router.driver.api_get_driver_availability",
                return_value=availability_response,
            ),
            patch(
                "app.router.driver.api_get_available_orders",
                return_value=httpx.Response(200, json={"success": True, "data": []}),
            ),
        ):
            response = await self.client.post(
                "/driver/availability",
                cookies={"access_token": "test-token"},
                data={"availability_status": "ACTIVE"},
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/driver/")
        update_availability.assert_called_once_with("test-token", "ACTIVE")

    async def test_driver_accept_order_posts_without_a_body(self):
        me_response = httpx.Response(
            200,
            json={
                "id": 4,
                "name": "Driver Test",
                "email": "driver@mail.ugm.ac.id",
                "role": "DRIVER",
            },
        )
        accept_response = httpx.Response(
            200,
            json={"success": True, "data": {"id": 17}},
        )

        with (
            patch("app.router.auth.api_me", return_value=me_response),
            patch(
                "app.router.driver.api_accept_order",
                return_value=accept_response,
            ) as accept_order,
        ):
            response = await self.client.post(
                "/driver/orders/17/accept",
                cookies={"access_token": "test-token"},
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/driver/?accepted=17")
        accept_order.assert_called_once_with("test-token", 17)

    async def test_static_stylesheet_is_served(self):
        response = await self.client.get("/static/css/style.css")

        self.assertEqual(response.status_code, 200)
        self.assertIn(".feature-list", response.text)
        self.assertIn(".navbar {", response.text)
        self.assertIn(".nav-wrapper {", response.text)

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
            backend_api_base_url="https://backend.example.test/",
        )
        api_client = create_api_client(configured_settings)

        try:
            self.assertEqual(
                str(api_client.base_url), "https://backend.example.test/api/v1/"
            )
        finally:
            api_client.close()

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
