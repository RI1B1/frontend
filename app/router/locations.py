"""
Halaman Katalog Lokasi.  (Tugas 3.4 - Abian)

    GET /locations                -> daftar lokasi aktif (card)
    GET /locations/{location_id}  -> detail satu lokasi

Hanya merender HTML (Jinja2) dan memanggil Backend lewat
app/services/location_api.py. Tidak ada akses database, peta, GPS, atau jarak.

Autentikasi memakai `cek_akses` milik Auth (app/router/auth.py), sama seperti
router customer/driver/admin: belum login -> redirect ke halaman login, dan
data `user` ikut dikirim ke template supaya navbar tampil sesuai role.
Route-route di sini `def` biasa (bukan `async def`) karena `cek_akses` dan
client API bersifat sinkron; FastAPI menjalankannya di threadpool.
"""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.config import get_settings
from app.router.auth import COOKIE_NAME, cek_akses
from app.services.location_api import LocationAPIError, get_active_locations, get_location
from app.templating import templates

router = APIRouter(prefix="/locations", tags=["locations"])

# Katalog hanya dibaca, jadi semua role yang sudah login boleh melihatnya.
ALLOWED_ROLES = ("CUSTOMER", "DRIVER", "ADMIN")


def _get_token(request: Request) -> str | None:
    return request.cookies.get(COOKIE_NAME)


def _redirect_to_login(request: Request) -> RedirectResponse:
    """Dipakai bila Backend menjawab 401 (token kedaluwarsa). Nama route milik Auth: login_page."""
    return RedirectResponse(url=str(request.app.url_path_for("login_page")), status_code=303)


@router.get("", response_class=HTMLResponse, name="location_catalog")
def location_catalog(request: Request):
    """Katalog lokasi preset aktif."""
    user, tolak = cek_akses(request, ALLOWED_ROLES)
    if tolak:
        return tolak

    context = {
        "app_name": get_settings().app_name,
        "user": user,
        "locations": [],
        "error": None,
    }

    try:
        context["locations"] = get_active_locations(_get_token(request))
    except LocationAPIError as exc:
        if exc.kind == "unauthorized":
            return _redirect_to_login(request)
        context["error"] = exc
        return templates.TemplateResponse(
            request=request,
            name="locations/catalog.html",
            context=context,
            status_code=exc.http_status,
        )

    return templates.TemplateResponse(
        request=request,
        name="locations/catalog.html",
        context=context,
    )


@router.get("/{location_id}", response_class=HTMLResponse, name="location_detail")
def location_detail(request: Request, location_id: str):
    """Detail satu lokasi. ID non-angka diperlakukan sebagai 'tidak ditemukan'."""
    user, tolak = cek_akses(request, ALLOWED_ROLES)
    if tolak:
        return tolak

    context = {
        "app_name": get_settings().app_name,
        "user": user,
        "location": None,
        "error": None,
    }

    if not (location_id.isascii() and location_id.isdigit()):
        error = LocationAPIError("not_found", 404)
        context["error"] = error
        return templates.TemplateResponse(
            request=request,
            name="locations/detail.html",
            context=context,
            status_code=error.http_status,
        )

    try:
        context["location"] = get_location(int(location_id), _get_token(request))
    except LocationAPIError as exc:
        if exc.kind == "unauthorized":
            return _redirect_to_login(request)
        context["error"] = exc
        return templates.TemplateResponse(
            request=request,
            name="locations/detail.html",
            context=context,
            status_code=exc.http_status,
        )

    return templates.TemplateResponse(
        request=request,
        name="locations/detail.html",
        context=context,
    )
