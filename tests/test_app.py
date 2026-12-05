import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call, patch
    
import httpx
from starlette.requests import Request

from app.config import Settings
from app.main import app, settings
from app.router.admin import _admin_api_request
from app.router.auth import get_application
from app.services.api_client import (
    api_accept_order,
    api_apply_driver,
    api_get_active_driver_count,
    api_get_available_orders,
    api_get_driver_availability,
    api_get_driver_order_history,
    api_get_my_orders,
    api_get_order_messages,
    api_send_order_message,
    api_update_driver_availability,
    create_api_client,
    create_async_api_client,
)


def _driver_me_response():
    return httpx.Response(
        200,
        json={
            "id": 4,
            "name": "Driver Test",
            "email": "driver@mail.ugm.ac.id",
            "role": "DRIVER",
        },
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
        self.assertIn('pattern=".+@mail\\.ugm\\.ac\\.id"', response.text)
        self.assertIn("Wajib menggunakan email yang berakhiran", response.text)

    async def test_register_page_requires_ugm_email(self):
        response = await self.client.get("/auth/register")

        self.assertEqual(response.status_code, 200)
        self.assertIn('pattern=".+@mail\\.ugm\\.ac\\.id"', response.text)
        self.assertIn("Wajib menggunakan email yang berakhiran", response.text)

    async def test_login_rejects_non_ugm_email_before_backend_request(self):
        with patch("app.router.auth.api_login") as login:
            response = await self.client.post(
                "/auth/login",
                data={"email": "user@example.com", "password": "test-password"},
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn("Email harus berakhiran @mail.ugm.ac.id", response.text)
        login.assert_not_called()

    async def test_register_rejects_non_ugm_email_before_backend_request(self):
        with patch("app.router.auth.api_register") as register:
            response = await self.client.post(
                "/auth/register",
                data={
                    "name": "Test User",
                    "email": "user@example.com",
                    "password": "test-password",
                },
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn("Email harus berakhiran @mail.ugm.ac.id", response.text)
        register.assert_not_called()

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
                        "app.router.admin._admin_api_request",
                        new=AsyncMock(
                            side_effect=[{"summary": {}}, {"orders": []}]
                        ),
                    ),
                    patch(
                        "app.router.customer.api_get_active_driver_count",
                        return_value=httpx.Response(
                            200,
                            json={
                                "success": True,
                                "data": {"active_driver_count": 1},
                            },
                            request=httpx.Request(
                                "GET",
                                "https://backend.example.test/api/v1/drivers/active-count",
                            ),
                        ),
                    ),
                    patch(
                        "app.router.customer.api_get_my_orders",
                        return_value=httpx.Response(
                            200,
                            json={"success": True, "data": []},
                            request=httpx.Request(
                                "GET",
                                "https://backend.example.test/api/v1/orders/my",
                            ),
                        ),
                    ),
                    patch(
                        "app.router.chat.api_get_my_orders",
                        return_value=httpx.Response(
                            200,
                            json={"success": True, "data": []},
                            request=httpx.Request(
                                "GET",
                                "https://backend.example.test/api/v1/orders/my",
                            ),
                        ),
                    ),
                    patch(
                        "app.router.driver.api_get_available_orders",
                        return_value=httpx.Response(
                            200,
                            json={"success": True, "data": []},
                            request=httpx.Request(
                                "GET",
                                "https://backend.example.test/api/v1/orders/available",
                            ),
                        ),
                    ),
                    patch(
                        "app.router.driver.api_get_driver_availability",
                        return_value=httpx.Response(
                            200,
                            json={
                                "success": True,
                                "data": {"availability_status": "ACTIVE"},
                            },
                            request=httpx.Request(
                                "GET",
                                "https://backend.example.test/api/v1/driver/availability",
                            ),
                        ),
                    ),
                    patch(
                        "app.router.driver.api_get_driver_order_history",
                        return_value=httpx.Response(
                            200,
                            json={
                                "success": True,
                                "data": [],
                                "meta": {"page": 1, "limit": 100, "total": 0},
                            },
                            request=httpx.Request(
                                "GET",
                                "https://backend.example.test/api/v1/driver/orders/history",
                            ),
                        ),
                    ),
                ):
                    response = await self.client.get(
                        path, cookies={"access_token": "test-token"}
                    )

                self.assertEqual(response.status_code, 200)
                if path == "/customer/":
                    self.assertIn('href="/customer/orders"', response.text)
                    self.assertIn('href="/chat/"', response.text)
                if path == "/driver/":
                    self.assertIn('href="/driver/status"', response.text)
                    self.assertIn('href="/driver/history"', response.text)
                    self.assertIn('href="/chat/"', response.text)
                if path == "/admin/":
                    self.assertIn("/admin/driver-applications", response.text)
                    self.assertIn("/admin/locations", response.text)

    async def test_admin_pages_render_with_shared_admin_navigation(self):
        admin_response = httpx.Response(
            200,
            json={
                "id": 9,
                "name": "Admin Test",
                "email": "admin@mail.ugm.ac.id",
                "role": "ADMIN",
            },
        )
        admin_api_results = [
            {"summary": {"total_orders": 2}},
            {
                "orders": [
                    {
                        "id": 12,
                        "customer_id": 4,
                        "driver_id": None,
                        "service_type": "JASA_TITIP",
                        "status": "OPEN",
                    }
                ]
            },
            {
                "applications": [
                    {
                        "id": 7,
                        "user_id": 4,
                        "vehicle_type": "Motor",
                        "vehicle_description": "Motor pribadi",
                        "status": "PENDING",
                    }
                ]
            },
            {
                "locations": [
                    {
                        "id": 1,
                        "name": "Gerbang Utama",
                        "description": "Pintu masuk",
                        "is_active": True,
                    }
                ]
            },
        ]

        with (
            patch("app.router.auth.api_me", return_value=admin_response),
            patch(
                "app.router.admin._admin_api_request",
                new=AsyncMock(side_effect=admin_api_results),
            ),
        ):
            self.client.cookies.set("access_token", "admin-token")
            dashboard = await self.client.get("/admin/")
            applications = await self.client.get("/admin/driver-applications")
            locations = await self.client.get("/admin/locations")

        for response in (dashboard, applications, locations):
            self.assertEqual(response.status_code, 200)
            self.assertIn('class="customer-shell"', response.text)
            self.assertIn("admin-app-page", response.text)
            self.assertIn('href="/admin/driver-applications"', response.text)
            self.assertIn('href="/admin/locations"', response.text)

        self.assertIn("Pesanan terbaru", dashboard.text)
        self.assertIn("JASA_TITIP", dashboard.text)
        self.assertIn("Motor pribadi", applications.text)
        self.assertIn("Gerbang Utama", locations.text)

    async def test_chat_page_loads_order_messages_with_authenticated_user(self):
        me_response = httpx.Response(
            200,
            json={
                "id": 4,
                "name": "Customer Test",
                "email": "customer@mail.ugm.ac.id",
                "role": "CUSTOMER",
            },
        )
        messages_response = httpx.Response(
            200,
            json={
                "messages": [
                    {
                        "id": 3,
                        "order_id": 17,
                        "sender_id": 4,
                        "message": "Saya sudah sampai.",
                        "created_at": "2026-11-30T10:00:00",
                    },
                    {
                        "id": 4,
                        "order_id": 17,
                        "sender_id": 9,
                        "message": "Baik, saya menuju lokasi.",
                        "created_at": "2026-11-30T10:01:00",
                    },
                ]
            },
            request=httpx.Request(
                "GET",
                "https://backend.example.test/api/v1/orders/17/messages",
            ),
        )

        with (
            patch("app.router.auth.api_me", return_value=me_response),
            patch(
                "app.router.chat.api_get_order_messages",
                return_value=messages_response,
            ) as get_messages,
        ):
            response = await self.client.get(
                "/chat/17",
                cookies={"access_token": "test-token"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Chat #17", response.text)
        self.assertIn("Saya sudah sampai.", response.text)
        self.assertIn("Baik, saya menuju lokasi.", response.text)
        self.assertIn("<strong>Anda</strong>", response.text)
        self.assertIn("<strong>Pengguna #9</strong>", response.text)
        get_messages.assert_called_once_with("test-token", 17)

    async def test_chat_home_lists_only_orders_accepted_by_a_driver(self):
        me_response = httpx.Response(
            200,
            json={
                "id": 4,
                "name": "Customer Test",
                "email": "customer@mail.ugm.ac.id",
                "role": "CUSTOMER",
            },
        )
        orders_response = httpx.Response(
            200,
            json={
                "success": True,
                "data": [
                    {
                        "id": 17,
                        "status": "ACCEPTED",
                        "destination_location": {"name": "Perpustakaan"},
                    },
                    {
                        "id": 18,
                        "status": "OPEN",
                        "destination_location": {"name": "Gedung Kuliah"},
                    },
                ],
            },
            request=httpx.Request(
                "GET",
                "https://backend.example.test/api/v1/orders/my",
            ),
        )

        with (
            patch("app.router.auth.api_me", return_value=me_response),
            patch(
                "app.router.chat.api_get_my_orders",
                return_value=orders_response,
            ),
        ):
            response = await self.client.get(
                "/chat/",
                cookies={"access_token": "test-token"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Pesanan #17", response.text)
        self.assertIn("Perpustakaan", response.text)
        self.assertIn("/chat/17", response.text)
        self.assertNotIn("Pesanan #18", response.text)
        self.assertNotIn("/chat/18", response.text)

    async def test_chat_for_an_order_without_driver_is_read_only(self):
        me_response = httpx.Response(
            200,
            json={
                "id": 4,
                "name": "Customer Test",
                "email": "customer@mail.ugm.ac.id",
                "role": "CUSTOMER",
            },
        )
        denied_response = httpx.Response(
            403,
            json={"detail": "Order belum diterima Driver."},
            request=httpx.Request(
                "GET",
                "https://backend.example.test/api/v1/orders/18/messages",
            ),
        )

        with (
            patch("app.router.auth.api_me", return_value=me_response),
            patch(
                "app.router.chat.api_get_order_messages",
                return_value=denied_response,
            ),
        ):
            response = await self.client.get(
                "/chat/18",
                cookies={"access_token": "test-token"},
            )

        self.assertEqual(response.status_code, 403)
        self.assertIn("Kamu tidak memiliki akses ke chat order ini.", response.text)
        self.assertNotIn('name="message"', response.text)

    async def test_chat_message_submission_uses_backend_contract(self):
        me_response = httpx.Response(
            200,
            json={
                "id": 4,
                "name": "Customer Test",
                "email": "customer@mail.ugm.ac.id",
                "role": "CUSTOMER",
            },
        )
        sent_response = httpx.Response(
            201,
            json={
                "message": "Pesan berhasil dikirim",
                "data": {
                    "id": 5,
                    "order_id": 17,
                    "sender_id": 4,
                    "message": "Saya sudah sampai.",
                    "created_at": "2026-11-30T10:00:00",
                },
            },
            request=httpx.Request(
                "POST",
                "https://backend.example.test/api/v1/orders/17/messages",
            ),
        )

        with (
            patch("app.router.auth.api_me", return_value=me_response),
            patch(
                "app.router.chat.api_send_order_message",
                return_value=sent_response,
            ) as send_message,
        ):
            response = await self.client.post(
                "/chat/17",
                cookies={"access_token": "test-token"},
                data={"message": "  Saya sudah sampai.  "},
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/chat/17?sent=1")
        send_message.assert_called_once_with("test-token", 17, "Saya sudah sampai.")

    async def test_chat_rejects_empty_and_overlong_messages_before_sending(self):
        me_response = httpx.Response(
            200,
            json={
                "id": 4,
                "name": "Customer Test",
                "email": "customer@mail.ugm.ac.id",
                "role": "CUSTOMER",
            },
        )
        messages_response = httpx.Response(
            200,
            json={"messages": []},
            request=httpx.Request(
                "GET",
                "https://backend.example.test/api/v1/orders/17/messages",
            ),
        )

        for invalid_message, expected_error in (
            ("   ", "Pesan tidak boleh kosong."),
            ("x" * 2001, "Pesan tidak boleh lebih dari 2000 karakter."),
        ):
            with self.subTest(message_length=len(invalid_message)):
                with (
                    patch("app.router.auth.api_me", return_value=me_response),
                    patch("app.router.chat.api_get_order_messages", return_value=messages_response),
                    patch("app.router.chat.api_send_order_message") as send_message,
                ):
                    response = await self.client.post(
                        "/chat/17",
                        cookies={"access_token": "test-token"},
                        data={"message": invalid_message},
                    )

                self.assertEqual(response.status_code, 400)
                self.assertIn(expected_error, response.text)
                send_message.assert_not_called()

    async def test_chat_conflict_disables_composer_for_terminal_order(self):
        me_response = httpx.Response(
            200,
            json={
                "id": 4,
                "name": "Customer Test",
                "email": "customer@mail.ugm.ac.id",
                "role": "CUSTOMER",
            },
        )
        conflict_response = httpx.Response(
            409,
            request=httpx.Request(
                "POST",
                "https://backend.example.test/api/v1/orders/17/messages",
            ),
        )
        messages_response = httpx.Response(
            200,
            json={"messages": []},
            request=httpx.Request(
                "GET",
                "https://backend.example.test/api/v1/orders/17/messages",
            ),
        )

        with (
            patch("app.router.auth.api_me", return_value=me_response),
            patch(
                "app.router.chat.api_send_order_message",
                return_value=conflict_response,
            ),
            patch(
                "app.router.chat.api_get_order_messages",
                return_value=messages_response,
            ),
        ):
            response = await self.client.post(
                "/chat/17",
                cookies={"access_token": "test-token"},
                data={"message": "Pesan"},
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn("Chat hanya dapat dibaca", response.text)
        self.assertIn("chat-read-only", response.text)
        self.assertNotIn('name="message"', response.text)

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

    async def test_customer_dashboard_loads_api_data(self):
        response_from_api = httpx.Response(
            200,
            json={
                "id": 1,
                "name": "Test User",
                "email": "test@mail.ugm.ac.id",
                "role": "CUSTOMER",
            },
        )
        orders: list[dict[str, object]] = [
            {"id": 101, "service_type": "ANTAR_JEMPUT", "status": "OPEN"},
            {"id": 102, "service_type": "JASA_TITIP", "status": "COMPLETED"},
        ]

        with (
            patch("app.router.auth.api_me", return_value=response_from_api),
            patch(
                "app.router.customer.api_get_active_driver_count",
                return_value=httpx.Response(
                    200,
                    request=httpx.Request(
                        "GET",
                        "https://backend.example.test/api/v1/drivers/active-count",
                    ),
                    json={
                        "success": True,
                        "data": {"active_driver_count": 0},
                        "meta": None,
                    },
                ),
            ) as get_active_driver_count,
            patch(
                "app.router.customer.api_get_my_orders",
                return_value=httpx.Response(
                    200,
                    request=httpx.Request(
                        "GET",
                        "https://backend.example.test/api/v1/orders/my",
                    ),
                    json={"orders": orders},
                ),
            ) as get_my_orders,
        ):
            response = await self.client.get(
                "/customer/",
                cookies={"access_token": "test-token"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Selamat datang, Test User!", response.text)
        self.assertIn('<p class="stat-value">0</p>', response.text)
        self.assertIn("Antar-Jemput", response.text)
        self.assertIn("Jasa Titip", response.text)
        self.assertIn('href="/customer/jastip/"', response.text)
        self.assertIn("Pilih Jasa Titip", response.text)
        self.assertIn('href="/auth/driver-application"', response.text)
        self.assertIn("Jadi Driver", response.text)
        self.assertIn("Lihat pengajuan", response.text)
        self.assertIn("COMPLETED", response.text)
        self.assertIn('href="/chat/102"', response.text)
        self.assertNotIn('href="/chat/101"', response.text)
        get_active_driver_count.assert_called_once_with("test-token")
        get_my_orders.assert_called_once_with("test-token")

    async def test_customer_dashboard_shows_api_errors_without_hiding_other_data(self):
        response_from_api = httpx.Response(
            200,
            json={
                "id": 1,
                "name": "Test User",
                "email": "test@mail.ugm.ac.id",
                "role": "CUSTOMER",
            },
        )

        with (
            patch("app.router.auth.api_me", return_value=response_from_api),
            patch(
                "app.router.customer.api_get_active_driver_count",
                return_value=httpx.Response(
                    503,
                    request=httpx.Request(
                        "GET",
                        "https://backend.example.test/api/v1/drivers/active-count",
                    ),
                ),
            ),
            patch(
                "app.router.customer.api_get_my_orders",
                return_value=httpx.Response(
                    200,
                    request=httpx.Request(
                        "GET",
                        "https://backend.example.test/api/v1/orders/my",
                    ),
                    json={"success": True, "data": [], "meta": None},
                ),
            ),
        ):
            response = await self.client.get(
                "/customer/",
                cookies={"access_token": "test-token"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("HTTP 503", response.text)
        self.assertIn("Belum ada pesanan", response.text)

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

    def test_customer_dashboard_requests_use_documented_endpoints(self):
        with patch("app.services.api_client._request") as request:
            api_get_active_driver_count("test-token")
            api_get_my_orders("test-token")

        self.assertEqual(
            request.call_args_list,
            [
                call(
                    "GET",
                    "drivers/active-count",
                    headers={"Authorization": "Bearer " + "test-token"},
                ),
                call(
                    "GET",
                    "orders/my",
                    headers={"Authorization": "Bearer " + "test-token"},
                ),
            ],
        )

    def test_driver_api_requests_match_backend_contract(self):
        with patch("app.services.api_client._request") as request:
            api_get_available_orders("test-token")
            api_get_driver_availability("test-token")
            api_get_driver_order_history("test-token", page=2, limit=25)
            api_update_driver_availability("test-token", "ACTIVE")
            api_accept_order("test-token", 17)

        self.assertEqual(
            request.call_args_list,
            [
                call(
                    "GET",
                    "orders/available",
                    headers={"Authorization": "Bearer test-token"},
                ),
                call(
                    "GET",
                    "driver/availability",
                    headers={"Authorization": "Bearer test-token"},
                ),
                call(
                    "GET",
                    "driver/orders/history",
                    params={"page": 2, "limit": 25},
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

    def test_chat_api_requests_match_backend_contract(self):
        with patch("app.services.api_client._request") as request:
            api_get_order_messages("test-token", 17)
            api_send_order_message("test-token", 17, "Halo")

        self.assertEqual(
            request.call_args_list,
            [
                call(
                    "GET",
                    "orders/17/messages",
                    headers={"Authorization": "Bearer test-token"},
                ),
                call(
                    "POST",
                    "orders/17/messages",
                    json={"message": "Halo"},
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
            request=httpx.Request(
                "GET",
                "https://backend.example.test/api/v1/orders/available",
            ),
        )
        availability_response = httpx.Response(
            200,
            json={
                "success": True,
                "data": {"availability_status": "ACTIVE"},
            },
            request=httpx.Request(
                "GET",
                "https://backend.example.test/api/v1/driver/availability",
            ),
        )
        current_orders_response = httpx.Response(
            200,
            json={
                "success": True,
                "data": [
                    {
                        "id": 16,
                        "status": "ACCEPTED",
                        "destination_location": {"name": "Gedung Kuliah"},
                    },
                    {
                        "id": 18,
                        "status": "OPEN",
                        "destination_location": {"name": "Order belum diambil"},
                    },
                ],
                "meta": {"page": 1, "limit": 100, "total": 2},
            },
            request=httpx.Request(
                "GET",
                "https://backend.example.test/api/v1/driver/orders/history",
            ),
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
            patch(
                "app.router.driver.api_get_driver_order_history",
                return_value=current_orders_response,
            ),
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
        self.assertIn("Ketersediaan Driver", response.text)
        self.assertIn("Nonaktifkan Driver", response.text)
        self.assertIn("Pesanan yang Kamu Ambil", response.text)
        self.assertIn("ORD-016", response.text)
        self.assertIn("/chat/16", response.text)
        self.assertNotIn("ORD-018", response.text)
        get_orders.assert_called_once_with("test-token")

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
            request=httpx.Request(
                "POST",
                "https://backend.example.test/api/v1/orders/17/accept",
            ),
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

    async def test_driver_availability_reads_and_updates_backend_status(self):
        me_response = httpx.Response(
            200,
            json={
                "id": 4,
                "name": "Driver Test",
                "email": "driver@mail.ugm.ac.id",
                "role": "DRIVER",
            },
        )
        inactive_response = httpx.Response(
            200,
            json={
                "success": True,
                "data": {"availability_status": "INACTIVE"},
            },
            request=httpx.Request(
                "GET",
                "https://backend.example.test/api/v1/driver/availability",
            ),
        )
        active_response = httpx.Response(
            200,
            json={
                "success": True,
                "data": {"availability_status": "ACTIVE"},
            },
            request=httpx.Request(
                "PATCH",
                "https://backend.example.test/api/v1/driver/availability",
            ),
        )

        with (
            patch("app.router.auth.api_me", return_value=me_response),
            patch(
                "app.router.driver.api_get_driver_availability",
                return_value=inactive_response,
            ) as get_availability,
            patch(
                "app.router.driver.api_update_driver_availability",
                return_value=active_response,
            ) as update_availability,
            patch(
                "app.router.driver.api_get_driver_order_history",
                return_value=httpx.Response(
                    200,
                    json={
                        "success": True,
                        "data": [],
                        "meta": {"page": 1, "limit": 100, "total": 0},
                    },
                    request=httpx.Request(
                        "GET",
                        "https://backend.example.test/api/v1/driver/orders/history",
                    ),
                ),
            ),
            patch("app.router.driver.api_get_available_orders") as get_orders,
        ):
            page = await self.client.get(
                "/driver/",
                cookies={"access_token": "test-token"},
            )
            update = await self.client.post(
                "/driver/availability",
                cookies={"access_token": "test-token"},
                data={"availability_status": "ACTIVE"},
            )

        self.assertEqual(page.status_code, 200)
        self.assertIn("Status saat ini:", page.text)
        self.assertIn("Nonaktif", page.text)
        self.assertEqual(update.status_code, 303)
        self.assertEqual(update.headers["location"], "/driver/?availability_updated=1")
        get_availability.assert_called_once_with("test-token")
        update_availability.assert_called_once_with("test-token", "ACTIVE")
        get_orders.assert_not_called()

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
                self.assertEqual(
                    request.url.path,
                    "/api/v1/driver/orders/history",
                )
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "data": [order],
                        "meta": {"page": 1, "limit": 100, "total": 1},
                    },
                )
            self.assertEqual(request.url.path, "/api/v1/orders/12/status")
            self.assertEqual(request.read(), b'{"status":"ON_THE_WAY"}')
            return httpx.Response(200, json={"success": True})

        self.client.cookies.set("access_token", "test-token")
        with (
            patch("app.router.auth.api_me", return_value=_driver_me_response()),
            patch(
                "app.router.driver.create_async_api_client",
                side_effect=lambda: httpx.AsyncClient(
                    transport=httpx.MockTransport(handle_api_request),
                    base_url="https://backend.test/api/v1/",
                ),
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
        self.assertEqual(update.headers["location"], "/driver/status?updated=1")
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
            self.assertEqual(
                request.url.path,
                "/api/v1/driver/orders/history",
            )
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [order],
                    "meta": {"page": 1, "limit": 100, "total": 1},
                },
            )

        self.client.cookies.set("access_token", "test-token")
        with (
            patch("app.router.auth.api_me", return_value=_driver_me_response()),
            patch(
                "app.router.driver.create_async_api_client",
                side_effect=lambda: httpx.AsyncClient(
                    transport=httpx.MockTransport(handle_api_request),
                    base_url="https://backend.test/api/v1/",
                ),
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
        with (
            patch("app.router.auth.api_me", return_value=_driver_me_response()),
            patch(
                "app.router.driver.create_async_api_client",
                side_effect=lambda: httpx.AsyncClient(
                    transport=httpx.MockTransport(handle_api_request),
                    base_url="https://backend.test/api/v1/",
                ),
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
        with (
            patch("app.router.auth.api_me", return_value=_driver_me_response()),
            patch(
                "app.router.driver.create_async_api_client",
                side_effect=lambda: httpx.AsyncClient(
                    transport=httpx.MockTransport(handle_api_request),
                    base_url="https://backend.test/api/v1/",
                ),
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

        with (
            patch(
                "app.router.auth.api_me",
                return_value=_driver_me_response(),
            ),
            patch(
                "app.router.driver.create_async_api_client",
                side_effect=lambda: httpx.AsyncClient(
                    transport=httpx.MockTransport(unauthorized_request),
                    base_url="https://backend.test/api/v1/",
                ),
            ),
        ):
            no_session = await self.client.get("/driver/")
            self.client.cookies.set("access_token", "expired-token")
            expired_session = await self.client.get("/driver/history")

        self.assertEqual(no_session.status_code, 303)
        self.assertEqual(no_session.headers["location"], "/auth/login")
        self.assertEqual(expired_session.status_code, 200)
        self.assertIn("Sesi login tidak valid atau sudah berakhir", expired_session.text)
        self.assertEqual(len(response_requests), 1)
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
            return httpx.Response(200, json=order, request=request)

        api_client = httpx.AsyncClient(
            base_url="https://backend.example.test/api/v1/",
            transport=httpx.MockTransport(backend_handler),
        )
        self.client.cookies.set("access_token", "driver-token")
        with (
            patch("app.router.auth.api_me", return_value=_driver_me_response()),
            patch(
                "app.router.driver.create_async_api_client",
                return_value=api_client,
            ),
        ):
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

    async def test_driver_order_detail_maps_compact_backend_order_fields(self):
        order = {
            "id": 43,
            "status": "OPEN",
            "service_type": "ANTAR_JEMPUT",
            "customer_id": 8,
            "pickup_location_id": 3,
            "destination_location_id": 4,
            "description": "Antar-jemput 2 penumpang. Catatan: Tunggu di gerbang.",
            "expected_cost": "25000",
        }

        def backend_handler(request):
            self.assertEqual(
                request.headers["Authorization"], "Bearer driver-token"
            )
            if request.url.path == "/api/v1/orders/43":
                return httpx.Response(
                    200,
                    json={"data": {"order": order}},
                    request=request,
                )
            if request.url.path == "/api/v1/locations/3":
                return httpx.Response(
                    200,
                    json={"data": {"location": {"id": 3, "name": "Gerbang Utama"}}},
                    request=request,
                )
            if request.url.path == "/api/v1/locations/4":
                return httpx.Response(
                    200,
                    json={"data": {"location": {"id": 4, "name": "Perpustakaan"}}},
                    request=request,
                )
            self.fail(f"Unexpected backend request: {request.url.path}")

        def create_api_client():
            return httpx.AsyncClient(
                base_url="https://backend.example.test/api/v1/",
                transport=httpx.MockTransport(backend_handler),
            )

        self.client.cookies.set("access_token", "driver-token")
        with (
            patch("app.router.auth.api_me", return_value=_driver_me_response()),
            patch(
                "app.router.driver.create_async_api_client",
                side_effect=create_api_client,
            ),
        ):
            response = await self.client.get("/driver/orders/43")

        self.assertEqual(response.status_code, 200)
        for expected_text in (
            "Antar-Jemput",
            "ID Customer #8",
            "Gerbang Utama",
            "Perpustakaan",
            "Antar-jemput 2 penumpang. Catatan: Tunggu di gerbang.",
            "Rp 25.000",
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
            base_url="https://backend.example.test/api/v1/",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json=order)
            ),
        )
        self.client.cookies.set("access_token", "driver-token")
        with (
            patch("app.router.auth.api_me", return_value=_driver_me_response()),
            patch(
                "app.router.driver.create_async_api_client",
                return_value=api_client,
            ),
        ):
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
            base_url="https://backend.example.test/api/v1/",
            transport=httpx.MockTransport(backend_handler),
        )
        self.client.cookies.set("access_token", "driver-token")
        with (
            patch("app.router.auth.api_me", return_value=_driver_me_response()),
            patch(
                "app.router.driver.create_async_api_client",
                return_value=api_client,
            ),
        ):
            response = await self.client.post(
                "/driver/orders/42/accept-from-detail"
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/driver/orders/42?accepted=1")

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

    async def test_admin_api_request_uses_async_api_client(self):
        requests = []

        def respond(request):
            requests.append(request)
            return httpx.Response(200, json={"summary": {}}, request=request)

        api_client = httpx.AsyncClient(
            transport=httpx.MockTransport(respond),
            base_url="https://backend.example.test/api/v1/",
        )
        with patch(
            "app.router.admin.create_async_api_client",
            return_value=api_client,
        ) as create_client:
            response = await _admin_api_request(
                "GET",
                "/admin/summary",
                {"Authorization": "Bearer test-token"},
            )

        self.assertEqual(response, {"summary": {}})
        create_client.assert_called_once_with()
        self.assertEqual(len(requests), 1)
        self.assertEqual(
            str(requests[0].url),
            "https://backend.example.test/api/v1/admin/summary",
        )
        self.assertEqual(
            requests[0].headers["Authorization"],
            "Bearer test-token",
        )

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

    async def test_async_api_client_uses_the_configured_backend_url(self):
        configured_settings = Settings(
            _env_file=None,
            backend_api_base_url="https://backend.example.test/",
        )
        api_client = create_async_api_client(configured_settings)

        try:
            self.assertEqual(
                str(api_client.base_url), "https://backend.example.test/api/v1/"
            )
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
