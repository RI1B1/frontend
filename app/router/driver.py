import httpx
from app.services.api_client import create_api_client
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from app.config import get_settings
from app.templating import templates

router = APIRouter(prefix="/driver", tags=["driver"])


@router.get("/", name="driver_dashboard")
async def dashboard_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="driver/dashboard.html",
        context={"app_name": get_settings().app_name},
    )


@router.get("/history", name="driver_history")
async def history_page(request: Request):
    # Data contoh dulu. Nanti diganti dengan data dari API backend.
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

# Data contoh dulu. Nanti diganti dengan data dari API backend.
active_order = {"id": 3, "kode": "ORD-003", "tujuan": "Jl. Slamet Riyadi No. 12", "status": "ditugaskan"}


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
# Status lokal -> status backend. Yang tidak ada di sini hanya berubah di halaman.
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
        token = getattr(get_settings(), "dev_driver_token", None)  # sementara, nanti dari login
        if not token:
            return render_status(request, error="Sesi habis. Silakan login ulang.")
        try:
            async with create_api_client() as client:
                response = await client.patch(
                    f"/api/v1/orders/{active_order['id']}/status",
                    json={"status": backend_status},
                    headers={"Authorization": f"Bearer {token}"},
                )
                response.raise_for_status()
        except (httpx.HTTPError, RuntimeError) as exc:
            return render_status(request, error=error_message(exc))

    active_order["status"] = target
    return RedirectResponse(url="/driver/status", status_code=303)


