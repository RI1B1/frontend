<<<<<<< HEAD
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Form, Request
=======
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
>>>>>>> origin/develop
from fastapi.responses import RedirectResponse

from app.config import get_settings
from app.services.api_client import create_api_client
from app.templating import templates

router = APIRouter(prefix="/driver", tags=["driver"])
COOKIE_NAME = "access_token"

ORDER_STATUS_LABELS = {
<<<<<<< HEAD
    "OPEN": "Menunggu driver",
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
=======
    "OPEN": "Menunggu Driver",
    "ACCEPTED": "Sudah Diterima",
    "ON_THE_WAY": "Dalam Perjalanan",
    "COMPLETED": "Selesai",
    "CANCELLED": "Dibatalkan",
}

SERVICE_REQUEST_LABELS = {
    "AMBIL_BARANG": "Ambil Barang",
    "BELIKAN_BARANG": "Belikan Barang",
}


def _get_access_token(request: Request) -> str | None:
    if "session" in request.scope:
        token = request.session.get("access_token")
        if token:
            return token
    return request.cookies.get("access_token")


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

    formatted_amount = f"{amount:,.0f}".replace(",", ".")
    return f"Rp {formatted_amount}"


async def _fetch_order(order_id: int, token: str) -> dict[str, Any]:
    try:
        async with create_api_client() as client:
            response = await client.get(
                f"/api/v1/orders/{order_id}",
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

    try:
        body = response.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=502,
            detail="Respons detail pesanan dari server API tidak valid.",
        ) from exc

    order = body.get("data", body) if isinstance(body, dict) else None
    if not isinstance(order, dict):
        raise HTTPException(
            status_code=502,
            detail="Respons detail pesanan dari server API tidak valid.",
        )
    return order

>>>>>>> origin/develop

<<<<<<< HEAD

def _get_token(request: Request) -> str | None:
    if "session" in request.scope:
        token = request.session.get("access_token")
        if token:
            return token
    return request.cookies.get("access_token")


def _error_message(exc: Exception) -> str:
    if isinstance(exc, RuntimeError):
        return "URL backend belum dikonfigurasi. Periksa APP_BACKEND_API_BASE_URL."
    if isinstance(exc, httpx.TimeoutException):
        return "Server terlalu lama merespons. Coba lagi sebentar."
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        try:
            detail = exc.response.json().get("detail")
        except (ValueError, AttributeError):
            detail = None
        if code == 401:
            return "Sesi login tidak valid atau sudah berakhir. Silakan login kembali."
        if code == 403:
            return "Kamu tidak memiliki izin untuk mengakses data Driver ini."
        if code == 404:
            return "Data order atau status Driver tidak ditemukan."
        if code in (400, 409):
            return detail if isinstance(detail, str) else "Perubahan status ditolak oleh server."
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


def _raise_for_api_error(response: httpx.Response) -> None:
    response.raise_for_status()
    if response.status_code == 204 or not response.content:
        return
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError("Respons API bukan JSON yang valid.") from exc
    if isinstance(payload, dict) and payload.get("success") is False:
        detail = payload.get("detail") or payload.get("message")
        raise ValueError(
            detail if isinstance(detail, str) else "Backend menolak permintaan."
        )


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


def _history_page_from_response(payload: Any) -> tuple[list[dict[str, Any]], int]:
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
    return created_at.astimezone(jakarta_timezone).strftime(
        "%d-%m-%Y, %H.%M WIB"
    )


def _order_view(order: dict[str, Any], include_steps: bool = False) -> dict[str, Any]:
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


async def _fetch_driver_orders(token: str) -> list[dict[str, Any]]:
    async with create_api_client() as client:
        response = await client.get(
            "/api/v1/orders/my",
            headers={"Authorization": f"Bearer {token}"},
        )
        _raise_for_api_error(response)
        return _orders_from_response(response.json())


def _dashboard_response(
    request: Request,
    availability_status: str | None = None,
    error_message: str | None = None,
    success_message: str | None = None,
):
=======
def _read_response_data(response: httpx.Response, resource: str) -> Any:
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or "data" not in payload:
        raise ValueError(f"Respons {resource} dari API tidak valid.")
    return payload["data"]


def _render_dashboard(
    request: Request,
    user: dict[str, Any],
    token: str,
    *,
    error_message: str | None = None,
    success_message: str | None = None,
    status_code: int = 200,
):
    orders: list[dict[str, Any]] = []
    orders_loaded = False
    try:
        orders_data = _read_response_data(
            api_get_available_orders(token),
            "daftar order tersedia",
        )
        if orders_data is not None and (
            not isinstance(orders_data, list)
            or not all(isinstance(order, dict) for order in orders_data)
        ):
            raise ValueError("Respons daftar order tersedia dari API tidak valid.")
        orders = orders_data or []
        orders_loaded = True
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return RedirectResponse(
                url=request.app.url_path_for("login_page"),
                status_code=303,
            )
        if exc.response.status_code == 403:
            error_message = (
                "Akun Driver belum disetujui atau belum memenuhi syarat untuk "
                "mengakses order."
            )
            status_code = 403
        else:
            error_message = (
                "Data dashboard gagal dimuat dari API "
                f"(HTTP {exc.response.status_code})."
            )
            status_code = 502
    except httpx.RequestError:
        error_message = "Server API tidak dapat dihubungi. Coba lagi sebentar lagi."
        status_code = 502
    except (RuntimeError, ValueError) as exc:
        error_message = str(exc)
        status_code = 503 if isinstance(exc, RuntimeError) else 502

>>>>>>> 7987bef8b6b6ba788ca6ca3911d585ffa3120e1c
    return templates.TemplateResponse(
        request=request,
        name="driver/dashboard.html",
        context={
            "app_name": get_settings().app_name,
<<<<<<< HEAD
            "availability_status": availability_status,
            "availability_label": {
                "ACTIVE": "Aktif",
                "INACTIVE": "Nonaktif",
            }.get(availability_status),
            "error_message": error_message,
            "success_message": success_message,
        },
    )


def _status_response(
    request: Request,
    orders: list[dict[str, Any]] | None = None,
    error_message: str | None = None,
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

=======
            "user": user,
            "orders": orders,
            "orders_loaded": orders_loaded,
            "error_message": error_message,
            "success_message": success_message,
        },
        status_code=status_code,
    )


@router.get("/orders/{order_id}", name="driver_order_detail")
async def order_detail_page(request: Request, order_id: int):
    token = _get_access_token(request)
    if not token:
        return RedirectResponse(url="/auth/login", status_code=303)

    try:
        order = await _fetch_order(order_id, token)
    except HTTPException as exc:
        if exc.status_code == 401:
            return RedirectResponse(url="/auth/login", status_code=303)
        raise

    customer = order.get("customer")
    service_type = order.get("service_type")
    pickup_location = order.get("pickup_location")
    destination_location = order.get("destination_location")
    service_request_type = order.get("service_request_type")
    status = str(order.get("status", ""))

    context = {
        "app_name": get_settings().app_name,
        "order": order,
        "customer_name": customer.get("name") if isinstance(customer, dict) else None,
        "service_label": (
            service_type.get("name") or service_type.get("code")
            if isinstance(service_type, dict)
            else service_type or "Tidak tersedia"
        ),
        "service_request_label": SERVICE_REQUEST_LABELS.get(
            service_request_type,
            service_request_type,
        ),
        "pickup_location": (
            pickup_location if isinstance(pickup_location, dict) else None
        ),
        "destination_location": (
            destination_location if isinstance(destination_location, dict) else None
        ),
        "cost_display": _format_optional_cost(
            order.get("optional_cost_expectation")
        ),
        "status_label": ORDER_STATUS_LABELS.get(status, status or "Tidak diketahui"),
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
    token = _get_access_token(request)
    if not token:
        return RedirectResponse(url="/auth/login", status_code=303)

    try:
        async with create_api_client() as client:
            response = await client.post(
                f"/api/v1/orders/{order_id}/accept",
                headers=_authorization_headers(token),
            )
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=502,
            detail="Tidak dapat terhubung ke server API. Coba beberapa saat lagi.",
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    if response.status_code == 401:
        return RedirectResponse(url="/auth/login", status_code=303)
    if response.status_code >= 400:
        raise HTTPException(
            status_code=response.status_code,
            detail=_get_response_detail(response, "Gagal menerima pesanan."),
        )
    if response.content:
        try:
            body = response.json()
        except ValueError as exc:
            raise HTTPException(
                status_code=502,
                detail="Respons penerimaan pesanan dari server API tidak valid.",
            ) from exc
        if isinstance(body, dict) and body.get("success") is False:
            raise HTTPException(
                status_code=502,
                detail="Server API tidak mengonfirmasi penerimaan pesanan.",
            )

    return RedirectResponse(
        url=request.app.url_path_for(
            "driver_order_detail",
            order_id=order_id,
        )
        + "?accepted=1",
        status_code=303,
    )


@router.get("/", name="driver_dashboard")
def dashboard_page(request: Request, accepted: int | None = None):
    user, tolak = cek_akses(request, "DRIVER")
    if tolak:
        return tolak
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )
    success_message = (
        f"Order #{accepted} berhasil diterima." if accepted is not None else None
    )
    return _render_dashboard(
        request,
        user,
        token,
        success_message=success_message,
    )


@router.post("/orders/{order_id}/accept", name="driver_accept_order")
def accept_order(request: Request, order_id: int):
    user, tolak = cek_akses(request, "DRIVER")
    if tolak:
        return tolak
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )

    try:
        response = api_accept_order(token, order_id)
        _read_response_data(response, "penerimaan order")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return RedirectResponse(
                url=request.app.url_path_for("login_page"),
                status_code=303,
            )
        if exc.response.status_code == 409:
            message = "Order sudah diterima Driver lain atau tidak lagi tersedia."
            status_code = 409
        elif exc.response.status_code == 403:
            message = "Akun Driver belum disetujui atau belum berstatus aktif."
            status_code = 403
        else:
            message = f"Order gagal diterima (HTTP {exc.response.status_code})."
            status_code = 502
        return _render_dashboard(
            request,
            user,
            token,
            error_message=message,
            status_code=status_code,
        )
    except httpx.RequestError:
        return _render_dashboard(
            request,
            user,
            token,
            error_message="Server API tidak dapat dihubungi. Order belum dipastikan diterima.",
            status_code=502,
        )
    except (RuntimeError, ValueError) as exc:
        return _render_dashboard(
            request,
            user,
            token,
            error_message=str(exc),
            status_code=503 if isinstance(exc, RuntimeError) else 502,
        )

    return RedirectResponse(
        url=request.app.url_path_for("driver_dashboard") + f"?accepted={order_id}",
        status_code=303,
    )


@router.get("/history", name="driver_history")
async def history_page(request: Request):
    orders = [
        {"kode": "ORD-002", "tujuan": "Jl. Ir. Sutami No. 36", "status": "Selesai", "waktu": "27 Nov 2026, 14.20"},
        {"kode": "ORD-001", "tujuan": "Pasar Gede", "status": "Selesai", "waktu": "26 Nov 2026, 09.05"},
    ]
    return templates.TemplateResponse(
        request=request,
        name="driver/history.html",
        context={"app_name": get_settings().app_name, "orders": orders},
    )


STATUS_FLOW = [
    ("ditugaskan", "Ditugaskan"),
    ("menuju_penjemputan", "Menuju lokasi jemput"),
    ("barang_diambil", "Barang diambil"),
    ("dalam_pengantaran", "Dalam pengantaran"),
    ("selesai", "Selesai"),
]
KEYS = [key for key, _ in STATUS_FLOW]
active_order = {
    "id": 3,
    "kode": "ORD-003",
    "tujuan": "Jl. Slamet Riyadi No. 12",
    "status": "ditugaskan",
}


def render_status(request: Request, error: str | None = None):
    current = KEYS.index(active_order["status"])
    steps = []
    for i, (_, label) in enumerate(STATUS_FLOW):
        state = "done" if i < current else "active" if i == current else "todo"
        steps.append({"label": label, "state": state})
    has_next = current + 1 < len(KEYS)
>>>>>>> 7987bef8b6b6ba788ca6ca3911d585ffa3120e1c
    return templates.TemplateResponse(
        request=request,
        name="driver/status.html",
        context={
            "app_name": get_settings().app_name,
            "orders": active_orders,
            "error_message": error_message,
        },
    )


@router.get("/", name="driver_dashboard")
async def dashboard_page(request: Request):
    token = _get_token(request)
    if not token:
        return _dashboard_response(
            request,
            error_message="Sesi login tidak ditemukan. Silakan login kembali.",
        )

    try:
        async with create_api_client() as client:
            response = await client.get(
                "/api/v1/driver/availability",
                headers={"Authorization": f"Bearer {token}"},
            )
            _raise_for_api_error(response)
            availability_status = _availability_from_response(response.json())
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        return _dashboard_response(request, error_message=_error_message(exc))

    return _dashboard_response(request, availability_status=availability_status)


@router.post("/availability", name="driver_update_availability")
async def update_availability(
    request: Request,
    availability_status: str = Form(...),
):
    if availability_status not in AVAILABILITY_STATUSES:
        return _dashboard_response(
            request,
            error_message="Status ketersediaan yang diminta tidak valid.",
        )

    token = _get_token(request)
    if not token:
        return _dashboard_response(
            request,
            error_message="Sesi login tidak ditemukan. Silakan login kembali.",
        )

    try:
        async with create_api_client() as client:
            response = await client.patch(
                "/api/v1/driver/availability",
                json={"availability_status": availability_status},
                headers={"Authorization": f"Bearer {token}"},
            )
            _raise_for_api_error(response)
            updated_status = _availability_from_response(response.json())
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        return _dashboard_response(request, error_message=_error_message(exc))

    return _dashboard_response(
        request,
        availability_status=updated_status,
        success_message="Status ketersediaan berhasil diperbarui.",
    )


@router.get("/status", name="driver_status")
async def status_page(request: Request):
<<<<<<< HEAD
    token = _get_token(request)
    if not token:
        return _status_response(
            request,
            error_message="Sesi login tidak ditemukan. Silakan login kembali.",
        )

    orders: list[dict[str, Any]] = []
    try:
        orders = await _fetch_driver_orders(token)
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        return _status_response(request, error_message=_error_message(exc))

    return _status_response(request, orders=orders)
=======
    return render_status(request)


BACKEND_STATUS = {
    "dalam_pengantaran": "ON_THE_WAY",
    "selesai": "COMPLETED",
}
>>>>>>> 7987bef8b6b6ba788ca6ca3911d585ffa3120e1c


@router.post("/status/{order_id}", name="driver_update_order_status")
async def update_order_status(
    request: Request,
    order_id: int,
    target_status: str = Form(...),
):
    if target_status not in {"ON_THE_WAY", "COMPLETED"}:
        return _status_response(
            request,
            error_message="Status order yang diminta tidak valid.",
        )

    token = _get_token(request)
    if not token:
        return _status_response(
            request,
            error_message="Sesi login tidak ditemukan. Silakan login kembali.",
        )

    try:
        orders = await _fetch_driver_orders(token)
        order = next((item for item in orders if item.get("id") == order_id), None)
        if order is None or order.get("status") not in ACTIVE_ORDER_STATUSES:
            return _status_response(
                request,
                orders=orders,
                error_message="Order aktif tidak ditemukan.",
            )
        if NEXT_ORDER_STATUS.get(order["status"]) != target_status:
            return _status_response(
                request,
                orders=orders,
                error_message="Perubahan status order tidak sesuai urutan.",
            )

<<<<<<< HEAD
        async with create_api_client() as client:
            response = await client.patch(
                f"/api/v1/orders/{order_id}/status",
                json={"status": target_status},
                headers={"Authorization": f"Bearer {token}"},
            )
            _raise_for_api_error(response)
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        return _status_response(
            request,
            orders=orders,
            error_message=_error_message(exc),
        )

    return RedirectResponse(url="/driver/status", status_code=303)


@router.get("/history", name="driver_history")
async def history_page(request: Request):
    token = _get_token(request)
    if not token:
        return templates.TemplateResponse(
            request=request,
            name="driver/history.html",
            context={
                "app_name": get_settings().app_name,
                "orders": [],
                "error_message": "Sesi login tidak ditemukan. Silakan login kembali.",
            },
        )

    try:
        async with create_api_client() as client:
            headers = {"Authorization": f"Bearer {token}"}
            response = await client.get(
                "/api/v1/driver/orders/history",
                params={"page": 1, "limit": 100},
                headers=headers,
            )
            _raise_for_api_error(response)
            orders, total = _history_page_from_response(response.json())
            total_pages = (total + 99) // 100
            for page_number in range(2, total_pages + 1):
                response = await client.get(
                    "/api/v1/driver/orders/history",
                    params={"page": page_number, "limit": 100},
                    headers=headers,
                )
                _raise_for_api_error(response)
                page_orders, page_total = _history_page_from_response(response.json())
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
                "orders": [],
                "error_message": _error_message(exc),
            },
        )

    return templates.TemplateResponse(
        request=request,
        name="driver/history.html",
        context={
            "app_name": get_settings().app_name,
            "orders": order_views,
            "error_message": None,
        },
    )
=======
    backend_status = BACKEND_STATUS.get(target)
    if backend_status:
        token = getattr(get_settings(), "dev_driver_token", None)
        if not token:
            return render_status(request, error="Sesi habis. Silakan login ulang.")
        try:
            async with create_api_client() as client:
                response = await client.patch(
                    f"/api/v1/orders/{active_order['id']}/status",
                    json={"status": backend_status},
                    headers={"Authorization": f"******"},
                )
                response.raise_for_status()
        except (httpx.HTTPError, RuntimeError) as exc:
            return render_status(request, error=error_message(exc))

    active_order["status"] = target
    return RedirectResponse(url="/driver/status", status_code=303)
<<<<<<< HEAD
>>>>>>> 7987bef8b6b6ba788ca6ca3911d585ffa3120e1c
=======
>>>>>>> origin/develop
