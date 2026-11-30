from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from app.config import get_settings
from app.router.auth import cek_akses
from app.services.api_client import (
    api_accept_order,
    api_get_available_orders,
    create_api_client,
)
from app.templating import templates

router = APIRouter(prefix="/driver", tags=["driver"])
COOKIE_NAME = "access_token"

ORDER_STATUS_LABELS = {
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

    return templates.TemplateResponse(
        request=request,
        name="driver/dashboard.html",
        context={
            "app_name": get_settings().app_name,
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
    return templates.TemplateResponse(
        request=request,
        name="driver/status.html",
        context={
            "app_name": get_settings().app_name,
            "order": active_order,
            "current_label": STATUS_FLOW[current][1],
            "steps": steps,
            "next_key": KEYS[current + 1] if has_next else None,
            "next_label": STATUS_FLOW[current + 1][1] if has_next else None,
            "error": error,
        },
    )


@router.get("/status", name="driver_status")
async def status_page(request: Request):
    return render_status(request)


BACKEND_STATUS = {
    "dalam_pengantaran": "ON_THE_WAY",
    "selesai": "COMPLETED",
}


def error_message(exc: Exception) -> str:
    if isinstance(exc, RuntimeError):
        return "Alamat backend belum diatur. Hubungi admin."
    if isinstance(exc, httpx.TimeoutException):
        return "Server lama merespons. Coba lagi sebentar."
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        try:
            detail = exc.response.json().get("detail")
        except ValueError:
            detail = None
        if code == 401:
            return "Sesi habis. Silakan login ulang."
        if code == 403:
            return "Kamu tidak punya izin mengubah status order ini."
        if code == 404:
            return "Order tidak ditemukan."
        if code in (400, 409):
            return detail if isinstance(detail, str) else "Status tidak bisa diubah saat ini."
        if code == 422:
            return "Data yang dikirim tidak valid."
        if code >= 500:
            return "Terjadi masalah di server. Coba lagi nanti."
        return "Gagal mengubah status. Coba lagi."
    return "Tidak ada koneksi internet atau server tidak bisa dijangkau."


@router.post("/status/{target}", name="driver_update_status")
async def update_status(request: Request, target: str):
    current = KEYS.index(active_order["status"])
    allowed = KEYS[current + 1] if current + 1 < len(KEYS) else None
    if target != allowed:
        return render_status(request, error="Status tidak boleh dilompati atau diulang.")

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
