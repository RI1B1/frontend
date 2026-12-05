from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from app.config import get_settings
from app.router.auth import COOKIE_NAME, cek_akses
from app.services.api_client import (
    api_accept_order,
    api_get_available_orders,
    api_get_driver_availability,
    api_get_driver_order_history,
    api_update_driver_availability,
    create_async_api_client,
)
from app.templating import templates

router = APIRouter(prefix="/driver", tags=["driver"])

ORDER_STATUS_LABELS = {
    "OPEN": "Menunggu Driver",
    "ACCEPTED": "Pesanan diterima",
    "ON_THE_WAY": "Dalam perjalanan",
    "COMPLETED": "Selesai",
    "CANCELLED": "Dibatalkan",
}
ORDER_STATUS_FLOW = [
    ("ACCEPTED", ORDER_STATUS_LABELS["ACCEPTED"]),
    ("ON_THE_WAY", ORDER_STATUS_LABELS["ON_THE_WAY"]),
    ("COMPLETED", ORDER_STATUS_LABELS["COMPLETED"]),
]
ACTIVE_ORDER_STATUSES = {"ACCEPTED", "ON_THE_WAY"}
NEXT_ORDER_STATUS = {
    "ACCEPTED": "ON_THE_WAY",
    "ON_THE_WAY": "COMPLETED",
}
AVAILABILITY_STATUSES = {"ACTIVE", "INACTIVE"}
SERVICE_REQUEST_LABELS = {
    "AMBIL_BARANG": "Ambil Barang",
    "BELIKAN_BARANG": "Belikan Barang",
}
SERVICE_TYPE_LABELS = {
    "ANTAR_JEMPUT": "Antar-Jemput",
    "JASA_TITIP": "Jasa Titip",
}


def _get_access_token(request: Request) -> str | None:
    if "session" in request.scope:
        token = request.session.get(COOKIE_NAME)
        if token:
            return token
    return request.cookies.get(COOKIE_NAME)


def _authorization_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _get_response_detail(response: httpx.Response, fallback: str) -> str:
    try:
        body = response.json()
    except ValueError:
        return fallback

    if isinstance(body, dict):
        detail = body.get("detail")
        if isinstance(detail, str) and detail:
            return detail
    return fallback


def _response_payload(response: httpx.Response) -> Any:
    response.raise_for_status()
    if not response.content:
        return None
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError("Respons API bukan JSON yang valid.") from exc
    if isinstance(payload, dict) and payload.get("success") is False:
        detail = payload.get("detail") or payload.get("message")
        raise ValueError(
            detail if isinstance(detail, str) else "Backend menolak permintaan."
        )
    return payload


def _error_message(exc: Exception) -> str:
    if isinstance(exc, RuntimeError):
        return "URL backend belum dikonfigurasi. Periksa APP_BACKEND_API_BASE_URL."
    if isinstance(exc, httpx.TimeoutException):
        return "Server terlalu lama merespons. Coba lagi sebentar."
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        detail = _get_response_detail(exc.response, "")
        if code == 401:
            return "Sesi login tidak valid atau sudah berakhir. Silakan login kembali."
        if code == 403:
            return "Kamu tidak memiliki izin untuk mengakses data Driver ini."
        if code == 404:
            return "Data order atau status Driver tidak ditemukan."
        if code in (400, 409):
            return detail or "Perubahan status ditolak oleh server."
        if code == 422:
            return "Data perubahan status tidak sesuai dengan kontrak API."
        if code >= 500:
            return "Terjadi masalah pada server. Coba lagi nanti."
        return "Permintaan ke server gagal."
    if isinstance(exc, httpx.RequestError):
        return "Tidak dapat terhubung ke server API. Periksa koneksi lalu coba lagi."
    if isinstance(exc, ValueError):
        return str(exc) or "Format respons API tidak sesuai dengan yang diharapkan."
    return "Terjadi kesalahan saat memproses data Driver."


def _availability_from_response(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise ValueError("Respons ketersediaan bukan objek.")
    data = payload.get("data", payload)
    if not isinstance(data, dict):
        raise ValueError("Data ketersediaan tidak ditemukan.")
    status = data.get("availability_status")
    if status not in AVAILABILITY_STATUSES:
        raise ValueError("Status ketersediaan tidak dikenal.")
    return status


def _orders_from_response(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        orders = payload
    elif isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            orders = data
        elif isinstance(data, dict) and isinstance(data.get("orders"), list):
            orders = data["orders"]
        elif isinstance(payload.get("orders"), list):
            orders = payload["orders"]
        elif data is None and payload.get("success") is True:
            orders = []
        else:
            raise ValueError("Daftar order tidak ditemukan.")
    else:
        raise ValueError("Respons daftar order bukan objek atau daftar.")

    if not all(isinstance(order, dict) for order in orders):
        raise ValueError("Daftar order berisi data yang tidak valid.")
    if any(not isinstance(order.get("id"), int) for order in orders):
        raise ValueError("ID order tidak valid.")
    if any(not isinstance(order.get("status"), str) for order in orders):
        raise ValueError("Status order tidak valid.")
    return orders


def _history_page_from_response(
    payload: Any,
) -> tuple[list[dict[str, Any]], int]:
    if not isinstance(payload, dict):
        raise ValueError("Respons riwayat bukan objek.")
    data = payload.get("data")
    if data is None:
        orders: list[dict[str, Any]] = []
    elif isinstance(data, list):
        orders = data
    else:
        raise ValueError("Data riwayat bukan daftar.")
    meta = payload.get("meta")
    total = meta.get("total") if isinstance(meta, dict) else None
    if not isinstance(total, int) or total < 0:
        raise ValueError("Jumlah riwayat dari API tidak valid.")
    if not all(isinstance(order, dict) for order in orders):
        raise ValueError("Daftar riwayat berisi data yang tidak valid.")
    return orders, total


def _fetch_driver_orders_for_dashboard(token: str) -> list[dict[str, Any]]:
    orders: list[dict[str, Any]] = []
    total: int | None = None
    page = 1
    while total is None or len(orders) < total:
        response = api_get_driver_order_history(token, page=page, limit=100)
        page_orders, page_total = _history_page_from_response(
            _response_payload(response)
        )
        if total is None:
            total = page_total
        elif page_total != total:
            raise ValueError("Jumlah riwayat berubah saat data dimuat.")
        orders.extend(page_orders)
        if len(orders) > total or (not page_orders and len(orders) < total):
            raise ValueError("Data riwayat dari API belum lengkap.")
        page += 1
    if len(orders) != total:
        raise ValueError("Data riwayat dari API belum lengkap.")
    return orders


def _format_created_at(value: Any) -> str:
    if not isinstance(value, str):
        return "Waktu tidak tersedia"
    try:
        created_at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    jakarta_timezone = timezone(timedelta(hours=7), name="WIB")
    return created_at.astimezone(jakarta_timezone).strftime("%d-%m-%Y, %H.%M WIB")


def _order_view(
    order: dict[str, Any],
    *,
    include_steps: bool = False,
) -> dict[str, Any]:
    order_id = order.get("id")
    status = order.get("status")
    if not isinstance(order_id, int) or not isinstance(status, str):
        raise ValueError("ID atau status order tidak valid.")

    destination = order.get("destination_location")
    destination_name = (
        destination.get("name")
        if isinstance(destination, dict) and isinstance(destination.get("name"), str)
        else "Lokasi tujuan belum tersedia"
    )
    view = {
        "id": order_id,
        "kode": f"ORD-{order_id:03d}",
        "tujuan": destination_name,
        "status_key": status,
        "status": ORDER_STATUS_LABELS.get(status, status.replace("_", " ").title()),
        "waktu": _format_created_at(order.get("updated_at") or order.get("created_at")),
        "steps": [],
        "next_status": NEXT_ORDER_STATUS.get(status),
    }

    if include_steps:
        if status not in ACTIVE_ORDER_STATUSES:
            raise ValueError("Status order tidak termasuk status aktif.")
        current = next(
            index
            for index, (status_key, _) in enumerate(ORDER_STATUS_FLOW)
            if status_key == status
        )
        view["steps"] = [
            {
                "label": label,
                "state": (
                    "done"
                    if index < current
                    else "active" if index == current else "todo"
                ),
            }
            for index, (_, label) in enumerate(ORDER_STATUS_FLOW)
        ]
    return view


def _format_optional_cost(value: Any) -> str:
    if value is None or not str(value).strip():
        return "Belum dicantumkan"

    raw_value = str(value).strip()
    if raw_value.lower().startswith("rp"):
        return raw_value

    try:
        amount = Decimal(raw_value)
    except InvalidOperation:
        return raw_value
    if not amount.is_finite():
        return raw_value
    return f"Rp {amount:,.0f}".replace(",", ".")


def _service_type_label(service_type: Any) -> str:
    if isinstance(service_type, dict):
        service_type = service_type.get("name") or service_type.get("code")
    if not isinstance(service_type, str) or not service_type:
        return "Tidak tersedia"
    return SERVICE_TYPE_LABELS.get(service_type, service_type)


async def _fetch_driver_orders(token: str) -> list[dict[str, Any]]:
    async with create_async_api_client() as client:
        headers = _authorization_headers(token)
        response = await client.get(
            "driver/orders/history",
            params={"page": 1, "limit": 100},
            headers=headers,
        )
        orders, total = _history_page_from_response(_response_payload(response))
        total_pages = (total + 99) // 100
        for page_number in range(2, total_pages + 1):
            response = await client.get(
                "driver/orders/history",
                params={"page": page_number, "limit": 100},
                headers=headers,
            )
            page_orders, page_total = _history_page_from_response(
                _response_payload(response)
            )
            if page_total != total:
                raise ValueError("Jumlah riwayat berubah saat data dimuat.")
            orders.extend(page_orders)
        if len(orders) != total:
            raise ValueError("Data riwayat dari API belum lengkap.")
        return orders


async def _fetch_order(order_id: int, token: str) -> dict[str, Any]:
    try:
        async with create_async_api_client() as client:
            response = await client.get(
                f"orders/{order_id}",
                headers=_authorization_headers(token),
            )
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=502,
            detail="Tidak dapat terhubung ke server API. Coba beberapa saat lagi.",
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    if response.status_code >= 400:
        if response.status_code == 401:
            raise HTTPException(status_code=401, detail="Sesi login telah berakhir.")
        raise HTTPException(
            status_code=response.status_code,
            detail=_get_response_detail(response, "Gagal mengambil detail pesanan."),
        )

    payload = _response_payload(response)
    order = payload.get("data", payload) if isinstance(payload, dict) else None
    if isinstance(order, dict) and isinstance(order.get("order"), dict):
        order = order["order"]
    if not isinstance(order, dict):
        raise HTTPException(
            status_code=502,
            detail="Respons detail pesanan dari server API tidak valid.",
        )
    return order


async def _load_order_locations(order: dict[str, Any], token: str) -> None:
    fields_to_load = [
        (field, order.get(f"{field}_id"))
        for field in ("pickup_location", "destination_location")
        if not (
            isinstance(order.get(field), dict)
            and order[field].get("name")
        )
    ]
    fields_to_load = [
        (field, location_id)
        for field, location_id in fields_to_load
        if type(location_id) is int and location_id > 0
    ]
    if not fields_to_load:
        return

    async with create_async_api_client() as client:
        for field, location_id in fields_to_load:
            try:
                response = await client.get(
                    f"locations/{location_id}",
                    headers=_authorization_headers(token),
                )
            except httpx.RequestError as exc:
                raise HTTPException(
                    status_code=502,
                    detail="Tidak dapat terhubung ke server API. Coba beberapa saat lagi.",
                ) from exc

            if response.status_code >= 400:
                raise HTTPException(
                    status_code=response.status_code,
                    detail=_get_response_detail(
                        response, "Gagal mengambil lokasi pesanan."
                    ),
                )

            payload = _response_payload(response)
            location = payload.get("data", payload) if isinstance(payload, dict) else None
            if isinstance(location, dict) and isinstance(location.get("location"), dict):
                location = location["location"]
            if not isinstance(location, dict) or not location.get("name"):
                raise HTTPException(
                    status_code=502,
                    detail="Format detail lokasi dari server API tidak valid.",
                )
            order[field] = location


def _dashboard_response(
    request: Request,
    user: dict[str, Any] | None,
    *,
    availability_status: str | None = None,
    orders: list[dict[str, Any]] | None = None,
    orders_loaded: bool = False,
    current_orders: list[dict[str, Any]] | None = None,
    current_orders_error: str | None = None,
    error_message: str | None = None,
    success_message: str | None = None,
    status_code: int = 200,
):
    return templates.TemplateResponse(
        request=request,
        name="driver/dashboard.html",
        context={
            "app_name": get_settings().app_name,
            "user": user,
            "availability_status": availability_status,
            "availability_label": {
                "ACTIVE": "Aktif",
                "INACTIVE": "Nonaktif",
            }.get(availability_status),
            "orders": orders or [],
            "orders_loaded": orders_loaded,
            "current_orders": current_orders or [],
            "current_orders_error": current_orders_error,
            "error_message": error_message,
            "success_message": success_message,
        },
        status_code=status_code,
    )


def _status_response(
    request: Request,
    user: dict[str, Any] | None = None,
    orders: list[dict[str, Any]] | None = None,
    error_message: str | None = None,
    success_message: str | None = None,
):
    try:
        active_orders = [
            _order_view(order, include_steps=True)
            for order in (orders or [])
            if order.get("status") in ACTIVE_ORDER_STATUSES
        ]
    except ValueError as exc:
        active_orders = []
        error_message = _error_message(exc)

    return templates.TemplateResponse(
        request=request,
        name="driver/status.html",
        context={
            "app_name": get_settings().app_name,
            "user": user,
            "orders": active_orders,
            "error_message": error_message,
            "success_message": success_message,
        },
    )


@router.get("/", name="driver_dashboard")
def dashboard_page(request: Request, accepted: int | None = None):
    user, tolak = cek_akses(request, "DRIVER")
    if tolak:
        return tolak
    token = _get_access_token(request)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )

    availability_status = None
    orders: list[dict[str, Any]] = []
    orders_loaded = False
    error_message = None
    try:
        availability_response = api_get_driver_availability(token)
        availability_payload = _response_payload(availability_response)
        availability_status = _availability_from_response(availability_payload)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return RedirectResponse(
                url=request.app.url_path_for("login_page"),
                status_code=303,
            )
        error_message = _error_message(exc)
    except (httpx.RequestError, RuntimeError, ValueError) as exc:
        error_message = _error_message(exc)

    if availability_status == "ACTIVE":
        try:
            orders_response = api_get_available_orders(token)
            orders = _orders_from_response(_response_payload(orders_response))
            orders_loaded = True
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 401:
                return RedirectResponse(
                    url=request.app.url_path_for("login_page"),
                    status_code=303,
                )
            error_message = _error_message(exc)
        except (httpx.RequestError, RuntimeError, ValueError) as exc:
            error_message = _error_message(exc)

    current_orders = []
    current_orders_error = None
    try:
        raw_current_orders = _fetch_driver_orders_for_dashboard(token)
        current_orders = [
            _order_view(order)
            for order in raw_current_orders
            if order.get("status") in ACTIVE_ORDER_STATUSES
        ]
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return RedirectResponse(
                url=request.app.url_path_for("login_page"),
                status_code=303,
            )
        current_orders_error = _error_message(exc)
    except (httpx.RequestError, RuntimeError, ValueError) as exc:
        current_orders_error = _error_message(exc)

    success_message = (
        "Status ketersediaan berhasil diperbarui."
        if request.query_params.get("availability_updated") == "1"
        else (
            f"Order #{accepted} berhasil diterima."
            if accepted is not None
            else None
        )
    )
    return _dashboard_response(
        request,
        user,
        availability_status=availability_status,
        orders=orders,
        orders_loaded=orders_loaded,
        current_orders=current_orders,
        current_orders_error=current_orders_error,
        error_message=error_message,
        success_message=success_message,
    )


@router.post("/availability", name="driver_update_availability")
def update_availability(
    request: Request,
    availability_status: str = Form(...),
):
    user, tolak = cek_akses(request, "DRIVER")
    if tolak:
        return tolak
    token = _get_access_token(request)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )
    if availability_status not in AVAILABILITY_STATUSES:
        return _dashboard_response(
            request,
            user,
            error_message="Status ketersediaan yang diminta tidak valid.",
            status_code=400,
        )

    try:
        response = api_update_driver_availability(token, availability_status)
        payload = _response_payload(response)
        updated_status = (
            _availability_from_response(payload)
            if payload is not None
            else availability_status
        )
        if updated_status != availability_status:
            raise ValueError("Server tidak menerapkan status ketersediaan yang diminta.")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return RedirectResponse(
                url=request.app.url_path_for("login_page"),
                status_code=303,
            )
        return _dashboard_response(
            request,
            user,
            error_message=_error_message(exc),
            status_code=exc.response.status_code,
        )
    except (httpx.RequestError, RuntimeError, ValueError) as exc:
        return _dashboard_response(
            request,
            user,
            error_message=_error_message(exc),
            status_code=502 if not isinstance(exc, RuntimeError) else 503,
        )

    return RedirectResponse(
        url=request.app.url_path_for("driver_dashboard")
        + "?availability_updated=1",
        status_code=303,
    )


@router.get("/orders/{order_id}", name="driver_order_detail")
async def order_detail_page(request: Request, order_id: int):
    user, tolak = cek_akses(request, "DRIVER")
    if tolak:
        return tolak
    token = _get_access_token(request)
    if not token:
        return RedirectResponse(url="/auth/login", status_code=303)

    try:
        order = await _fetch_order(order_id, token)
        if order.get("id") != order_id:
            raise HTTPException(
                status_code=502,
                detail="ID detail pesanan dari server API tidak sesuai.",
            )
        await _load_order_locations(order, token)
    except HTTPException as exc:
        if exc.status_code == 401:
            return RedirectResponse(url="/auth/login", status_code=303)
        raise

    if not order.get("item_description") and order.get("description"):
        order["item_description"] = order["description"]
    if order.get("optional_cost_expectation") in (None, ""):
        order["optional_cost_expectation"] = order.get("expected_cost")

    customer = order.get("customer")
    if not isinstance(customer, dict) and type(order.get("customer_id")) is int:
        customer = {"id": order["customer_id"]}
    if isinstance(customer, dict):
        order["customer"] = customer
    service_type = order.get("service_type")
    pickup_location = order.get("pickup_location")
    destination_location = order.get("destination_location")
    service_request_type = order.get("service_request_type")
    status = str(order.get("status", ""))
    context = {
        "app_name": get_settings().app_name,
        "user": user,
        "order": order,
        "customer_name": customer.get("name") if isinstance(customer, dict) else None,
        "service_label": _service_type_label(service_type),
        "service_request_label": SERVICE_REQUEST_LABELS.get(
            service_request_type,
            service_request_type,
        ),
        "pickup_location": pickup_location if isinstance(pickup_location, dict) else None,
        "destination_location": (
            destination_location if isinstance(destination_location, dict) else None
        ),
        "cost_display": _format_optional_cost(
            order.get("optional_cost_expectation")
        ),
        "status_label": (
            "Sudah Diterima"
            if status == "ACCEPTED"
            else ORDER_STATUS_LABELS.get(status, status or "Tidak diketahui")
        ),
        "can_accept": status == "OPEN",
        "success_message": (
            "Pesanan berhasil diterima."
            if request.query_params.get("accepted") == "1"
            else None
        ),
    }
    return templates.TemplateResponse(
        request=request,
        name="driver/order_detail.html",
        context=context,
    )


@router.post(
    "/orders/{order_id}/accept-from-detail",
    name="accept_driver_order",
)
async def accept_order_from_detail(request: Request, order_id: int):
    _, tolak = cek_akses(request, "DRIVER")
    if tolak:
        return tolak
    token = _get_access_token(request)
    if not token:
        return RedirectResponse(url="/auth/login", status_code=303)

    try:
        async with create_async_api_client() as client:
            response = await client.post(
                f"orders/{order_id}/accept",
                headers=_authorization_headers(token),
            )
        payload = _response_payload(response)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return RedirectResponse(url="/auth/login", status_code=303)
        raise HTTPException(
            status_code=exc.response.status_code,
            detail=_get_response_detail(exc.response, "Gagal menerima pesanan."),
        ) from exc
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=502,
            detail="Tidak dapat terhubung ke server API. Coba beberapa saat lagi.",
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if isinstance(payload, dict) and payload.get("success") is False:
        raise HTTPException(
            status_code=502,
            detail="Server API tidak mengonfirmasi penerimaan pesanan.",
        )
    return RedirectResponse(
        url=request.app.url_path_for("driver_order_detail", order_id=order_id)
        + "?accepted=1",
        status_code=303,
    )


@router.post("/orders/{order_id}/accept", name="driver_accept_order")
def accept_order(request: Request, order_id: int):
    user, tolak = cek_akses(request, "DRIVER")
    if tolak:
        return tolak
    token = _get_access_token(request)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )

    try:
        _response_payload(api_accept_order(token, order_id))
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return RedirectResponse(
                url=request.app.url_path_for("login_page"),
                status_code=303,
            )
        if exc.response.status_code == 409:
            message = "Order sudah diterima Driver lain atau tidak lagi tersedia."
        elif exc.response.status_code == 403:
            message = "Akun Driver belum disetujui atau belum berstatus aktif."
        else:
            message = f"Order gagal diterima (HTTP {exc.response.status_code})."
        return _dashboard_response(
            request,
            user,
            error_message=message,
            status_code=exc.response.status_code,
        )
    except (httpx.RequestError, RuntimeError, ValueError) as exc:
        return _dashboard_response(
            request,
            user,
            error_message=_error_message(exc),
            status_code=502 if not isinstance(exc, RuntimeError) else 503,
        )

    return RedirectResponse(
        url=request.app.url_path_for("driver_dashboard") + f"?accepted={order_id}",
        status_code=303,
    )


@router.get("/status", name="driver_status")
async def status_page(request: Request, updated: int | None = None):
    user, tolak = cek_akses(request, "DRIVER")
    if tolak:
        return tolak
    token = _get_access_token(request)
    if not token:
        return RedirectResponse(url="/auth/login", status_code=303)

    try:
        orders = await _fetch_driver_orders(token)
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        return _status_response(
            request,
            user=user,
            error_message=_error_message(exc),
        )
    return _status_response(
        request,
        user=user,
        orders=orders,
        success_message=(
            "Status pesanan berhasil diperbarui." if updated == 1 else None
        ),
    )


@router.post("/status/{order_id}", name="driver_update_order_status")
async def update_order_status(
    request: Request,
    order_id: int,
    target_status: str = Form(...),
):
    user, tolak = cek_akses(request, "DRIVER")
    if tolak:
        return tolak
    if target_status not in NEXT_ORDER_STATUS.values():
        return _status_response(
            request,
            user=user,
            error_message="Status order yang diminta tidak valid.",
        )
    token = _get_access_token(request)
    if not token:
        return RedirectResponse(url="/auth/login", status_code=303)

    orders: list[dict[str, Any]] = []
    try:
        orders = await _fetch_driver_orders(token)
        order = next((item for item in orders if item.get("id") == order_id), None)
        if order is None or order.get("status") not in ACTIVE_ORDER_STATUSES:
            return _status_response(
                request,
                user=user,
                orders=orders,
                error_message="Order aktif tidak ditemukan.",
            )
        if NEXT_ORDER_STATUS.get(order["status"]) != target_status:
            return _status_response(
                request,
                user=user,
                orders=orders,
                error_message="Perubahan status order tidak sesuai urutan.",
            )
        async with create_async_api_client() as client:
            response = await client.patch(
                f"orders/{order_id}/status",
                json={"status": target_status},
                headers=_authorization_headers(token),
            )
            _response_payload(response)
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        return _status_response(
            request,
            user=user,
            orders=orders,
            error_message=_error_message(exc),
        )
    return RedirectResponse(
        url=request.app.url_path_for("driver_status") + "?updated=1",
        status_code=303,
    )


@router.get("/history", name="driver_history")
async def history_page(request: Request):
    user, tolak = cek_akses(request, "DRIVER")
    if tolak:
        return tolak
    token = _get_access_token(request)
    if not token:
        return RedirectResponse(url="/auth/login", status_code=303)

    try:
        async with create_async_api_client() as client:
            headers = _authorization_headers(token)
            response = await client.get(
                "driver/orders/history",
                params={"page": 1, "limit": 100},
                headers=headers,
            )
            payload = _response_payload(response)
            orders, total = _history_page_from_response(payload)
            total_pages = (total + 99) // 100
            for page_number in range(2, total_pages + 1):
                response = await client.get(
                    "driver/orders/history",
                    params={"page": page_number, "limit": 100},
                    headers=headers,
                )
                page_orders, page_total = _history_page_from_response(
                    _response_payload(response)
                )
                if page_total != total:
                    raise ValueError("Jumlah riwayat berubah saat data dimuat.")
                orders.extend(page_orders)
            if len(orders) != total:
                raise ValueError("Data riwayat dari API belum lengkap.")
            order_views = [_order_view(order) for order in orders]
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        return templates.TemplateResponse(
            request=request,
            name="driver/history.html",
            context={
                "app_name": get_settings().app_name,
                "user": user,
                "orders": [],
                "error_message": _error_message(exc),
            },
        )

    return templates.TemplateResponse(
        request=request,
        name="driver/history.html",
        context={
            "app_name": get_settings().app_name,
            "user": user,
            "orders": order_views,
            "error_message": None,
        },
    )
