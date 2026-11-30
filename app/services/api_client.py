import httpx

from app.config import Settings, get_settings


def _get_api_client_config(settings: Settings | None = None) -> tuple[str, float]:
    configured_settings = settings or get_settings()
    if configured_settings.backend_api_base_url is None:
        raise RuntimeError("APP_BACKEND_API_BASE_URL harus dikonfigurasi.")

    base_url = str(configured_settings.backend_api_base_url).rstrip("/")
    if base_url.endswith("/api"):
        base_url += "/v1"
    elif not base_url.endswith("/api/v1"):
        base_url += "/api/v1"

    return (
        f"{base_url}/",
        configured_settings.backend_api_timeout_seconds,
    )


def create_api_client(settings: Settings | None = None) -> httpx.Client:
    base_url, timeout = _get_api_client_config(settings)
    return httpx.Client(base_url=base_url, timeout=timeout)


def create_async_api_client(settings: Settings | None = None) -> httpx.AsyncClient:
    base_url, timeout = _get_api_client_config(settings)
    return httpx.AsyncClient(base_url=base_url, timeout=timeout)


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _request(method: str, path: str, **kwargs) -> httpx.Response:
    with create_api_client() as client:
        return client.request(method, path, **kwargs)


def api_login(email: str, password: str):
    """POST /api/v1/auth/login."""
    return _request(
        "POST",
        "auth/login",
        json={"email": email, "password": password},
    )


def api_me(token: str):
    """GET /api/v1/auth/me."""
    return _request("GET", "auth/me", headers=_headers(token))


def api_register(name: str, email: str, password: str):
    """POST /api/v1/auth/register."""
    return _request(
        "POST",
        "auth/register",
        json={"name": name, "email": email, "password": password},
    )


def api_get_application(token: str):
    """GET /api/v1/driver/application."""
    return _request("GET", "driver/application", headers=_headers(token))


def api_get_active_driver_count(token: str):
    """GET /api/v1/drivers/active-count."""
    return _request("GET", "drivers/active-count", headers=_headers(token))


def api_get_my_orders(token: str):
    """GET /api/v1/orders/my."""
    return _request("GET", "orders/my", headers=_headers(token))


def api_get_order(token: str, order_id: int):
    """GET /api/v1/orders/{order_id}."""
    return _request("GET", f"orders/{order_id}", headers=_headers(token))


def api_get_location(token: str, location_id: int):
    """GET /api/v1/locations/{location_id}."""
    return _request("GET", f"locations/{location_id}", headers=_headers(token))


def api_get_order_status_history(token: str, order_id: int):
    """GET /api/v1/orders/{order_id}/status-history."""
    return _request(
        "GET",
        f"orders/{order_id}/status-history",
        headers=_headers(token),
    )


def api_cancel_order(token: str, order_id: int):
    """POST /api/v1/orders/{order_id}/cancel."""
    return _request(
        "POST",
        f"orders/{order_id}/cancel",
        headers=_headers(token),
    )


def api_apply_driver(token: str, application_note: str):
    """POST /api/v1/driver/applications."""
    body = {"application_note": application_note} if application_note else {}
    return _request(
        "POST",
        "driver/applications",
        json=body,
        headers=_headers(token),
    )


def api_get_available_orders(token: str):
    """GET /api/v1/orders/available."""
    return _request("GET", "orders/available", headers=_headers(token))


def api_get_driver_availability(token: str):
    """GET /api/v1/driver/availability."""
    return _request("GET", "driver/availability", headers=_headers(token))


def api_get_driver_order_history(token: str, page: int = 1, limit: int = 100):
    """GET /api/v1/driver/orders/history."""
    return _request(
        "GET",
        "driver/orders/history",
        params={"page": page, "limit": limit},
        headers=_headers(token),
    )


def api_update_driver_availability(token: str, availability_status: str):
    """PATCH /api/v1/driver/availability."""
    return _request(
        "PATCH",
        "driver/availability",
        json={"availability_status": availability_status},
        headers=_headers(token),
    )


def api_accept_order(token: str, order_id: int):
    """POST /api/v1/orders/{order_id}/accept."""
    return _request(
        "POST",
        f"orders/{order_id}/accept",
        headers=_headers(token),
    )


def api_get_order_messages(token: str, order_id: int):
    """GET /api/v1/orders/{order_id}/messages."""
    return _request(
        "GET",
        f"orders/{order_id}/messages",
        headers=_headers(token),
    )


def api_send_order_message(token: str, order_id: int, message: str):
    """POST /api/v1/orders/{order_id}/messages."""
    return _request(
        "POST",
        f"orders/{order_id}/messages",
        json={"message": message},
        headers=_headers(token),
    )
