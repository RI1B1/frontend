from typing import Literal
from fastapi import APIRouter, Request, Form, HTTPException
from fastapi.responses import RedirectResponse
import httpx

from app.config import get_settings
from app.router.auth import cek_akses
from app.services.api_client import create_async_api_client
from app.templating import templates

router = APIRouter(prefix="/admin", tags=["admin"])

async def _admin_api_request(
    method: str,
    path: str,
    headers: dict[str, str],
    *,
    payload: dict[str, object] | None = None,
) -> dict[str, object] | None:
    if "Authorization" not in headers:
        raise HTTPException(
            status_code=401,
            detail="Sesi login tidak ditemukan. Silakan login kembali.",
        )

    try:
        async with create_async_api_client() as client:
            response = await client.request(
                method,
                path.lstrip("/"),
                headers=headers,
                json=payload,
            )
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=504,
            detail="Backend tidak merespons tepat waktu.",
        ) from exc
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=502,
            detail="Tidak dapat terhubung ke Backend.",
        ) from exc

    if response.status_code == 401:
        raise HTTPException(
            status_code=401,
            detail="Sesi login tidak berlaku. Silakan login kembali.",
        )
    if response.status_code == 403:
        raise HTTPException(
            status_code=403,
            detail="Akun ini tidak memiliki akses Admin.",
        )

    if not response.is_success:
        status_code = (
            response.status_code
            if 400 <= response.status_code < 500
            else 502
        )
        raise HTTPException(
            status_code=status_code,
            detail=f"Backend gagal memproses permintaan (HTTP {response.status_code}).",
        )

    if not response.content:
        return None

    try:
        data = response.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=502,
            detail="Respons Backend tidak dapat dibaca.",
        ) from exc

    if not isinstance(data, dict):
        raise HTTPException(
            status_code=502,
            detail="Format respons Backend tidak sesuai.",
        )

    return data

def _get_dict_field(data: dict[str, object] | None, field: str) -> dict[str, object]:
    value = data.get(field) if data else None
    if not isinstance(value, dict):
        raise HTTPException(
            status_code=502,
            detail=f"Format data '{field}' dari Backend tidak sesuai.",
        )
    return value

def _get_list_field(data: dict[str, object] | None, field: str) -> list[object]:
    value = data.get(field) if data else None
    if not isinstance(value, list):
        raise HTTPException(
            status_code=502,
            detail=f"Format data '{field}' dari Backend tidak sesuai.",
        )
    return value

def _admin_headers(request: Request) -> dict[str, str]:
    token = request.cookies.get("access_token")
    return {"Authorization": f"Bearer {token}"} if token else {}

@router.get("/", name="admin_dashboard")
async def dashboard_page(request: Request):
    user, tolak = cek_akses(request, "ADMIN")
    if tolak:
        return tolak

    headers = _admin_headers(request)
    summary_response = await _admin_api_request(
        "GET",
        "admin/summary",
        headers,
    )
    summary = _get_dict_field(summary_response, "summary")

    orders_response = await _admin_api_request(
        "GET",
        "admin/orders",
        headers,
    )
    orders = _get_list_field(orders_response, "orders")

    return templates.TemplateResponse(
        request=request,
        name="admin/dashboard.html",
        context={
            "app_name": get_settings().app_name,
            "user": user,
            "summary": summary,
            "orders": orders,
        },
    )

@router.get("/orders", name="admin_orders_redirect", include_in_schema=False)
async def admin_orders_redirect():
    return RedirectResponse(
        url="/admin/#orders",
        status_code=307,
    )

@router.get("/driver-applications", name="admin_driver_applications")
async def driver_applications_page(request: Request):
    user, tolak = cek_akses(request, "ADMIN")
    if tolak:
        return tolak

    headers = _admin_headers(request)

    response_data = await _admin_api_request(
        "GET",
        "admin/driver-applications",
        headers,
    )
    applications = _get_list_field(response_data, "applications")

    return templates.TemplateResponse(
        request=request,
        name="admin/driver_applications.html",
        context={
            "app_name": get_settings().app_name,
            "user": user,
            "applications": applications,
        },
    )

@router.post("/driver-applications/{app_id}/update", name="admin_update_driver_application")
async def update_driver_application(app_id: int, request: Request, status: Literal["APPROVED", "REJECTED"] = Form(...)):
    headers = _admin_headers(request)

    await _admin_api_request(
        "PATCH",
        f"admin/driver-applications/{app_id}",
        headers,
        payload={"status": status},
    )

    return RedirectResponse(url="/admin/driver-applications", status_code=303)

@router.get("/locations", name="admin_locations")
async def locations_page(request: Request):
    user, tolak = cek_akses(request, "ADMIN")
    if tolak:
        return tolak

    headers = _admin_headers(request)

    response_data = await _admin_api_request(
        "GET",
        "admin/locations",
        headers,
    )
    locations = _get_list_field(response_data, "locations")

    return templates.TemplateResponse(
        request=request,
        name="admin/locations.html",
        context={
            "app_name": get_settings().app_name,
            "user": user,
            "locations": locations,
        },
    )

@router.post("/locations/create", name="admin_create_location")
async def create_location(request: Request, name: str = Form(..., min_length=1, max_length=150), description: str | None = Form(default=None)):
    headers = _admin_headers(request)

    await _admin_api_request(
        "POST",
        "admin/locations",
        headers,
        payload={
            "name": name,
            "description": description,
        },
    )

    return RedirectResponse(url="/admin/locations", status_code=303)

@router.post("/locations/{location_id}/edit", name="admin_edit_location")
async def edit_location(location_id: int, request: Request, name: str = Form(..., min_length=1, max_length=150), description: str | None = Form(default=None)):
    headers = _admin_headers(request)

    await _admin_api_request(
        "PATCH",
        f"admin/locations/{location_id}",
        headers,
        payload={
            "name": name,
            "description": description,
        },
    )

    return RedirectResponse(url="/admin/locations", status_code=303)

@router.post("/locations/{location_id}/deactivate", name="admin_deactivate_location")
async def deactivate_location(location_id: int, request: Request):
    headers = _admin_headers(request)

    await _admin_api_request(
        "PATCH",
        f"admin/locations/{location_id}/deactivate",
        headers,
    )

    return RedirectResponse(url="/admin/locations", status_code=303)
