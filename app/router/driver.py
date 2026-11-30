from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from app.config import get_settings
from app.services.api_client import create_api_client
from app.templating import templates

router = APIRouter(prefix="/driver", tags=["driver"])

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


@router.get("/", name="driver_dashboard")
async def dashboard_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="driver/dashboard.html",
        context={"app_name": get_settings().app_name},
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


@router.post("/orders/{order_id}/accept", name="accept_driver_order")
async def accept_order(request: Request, order_id: int):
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
        url=f"/driver/orders/{order_id}?accepted=1",
        status_code=303,
    )
