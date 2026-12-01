"""
BACKEND TIRUAN - HANYA UNTUK PENGUJIAN LOKAL (jangan di-deploy).

Meniru API Contract untuk:
    GET  /api/v1/auth/me         (dipakai cek_akses di Frontend; role CUSTOMER)
    GET  /api/v1/locations
    GET  /api/v1/locations/{id}
    POST /api/v1/orders          (hanya pemeriksaan field sesuai kontrak)
supaya halaman lokasi dan form pesanan bisa diuji sebelum Backend asli siap.

Skenario dipilih lewat nilai cookie `access_token` (diteruskan sebagai Bearer):
    dev-valid    -> daftar lokasi lengkap
    dev-empty    -> daftar lokasi kosong
    dev-error    -> Backend menjawab 500
    token lain / tidak ada -> 401 (mis. dev-expired)

Jalankan dari root proyek:
    uvicorn dev_tools.mock_backend:app --port 9000
Lalu di .env:  APP_BACKEND_API_BASE_URL=http://127.0.0.1:9000
"""
import json
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="Mock Backend (DEV ONLY)")

DATA_FILE = Path(__file__).with_name("lokasi_ugm.json")


def _load_locations() -> list[dict]:
    """Lokasi nyata dari lokasi_ugm.json (nama gedung pada Peta UGM), ber-id 1..N dan aktif."""
    rows = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    locations = [
        {"id": i, "name": row["name"], "description": row["description"], "is_active": True}
        for i, row in enumerate(rows, start=1)
    ]
    # Satu lokasi NONAKTIF untuk uji. Backend asli tidak mengirimnya di daftar;
    # disertakan agar terbukti Frontend tetap menyaringnya.
    locations.append(
        {"id": len(locations) + 1, "name": "Lokasi Lama (Nonaktif)", "description": "Sudah tidak dipakai", "is_active": False}
    )
    return locations


LOCATIONS = _load_locations()


def check_token(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Belum login")
    token = authorization.removeprefix("Bearer ").strip()
    if token == "dev-error":
        raise HTTPException(status_code=500, detail="Kesalahan server (simulasi)")
    if token not in ("dev-valid", "dev-empty"):
        raise HTTPException(status_code=401, detail="Token tidak valid atau kedaluwarsa")
    return token


@app.get("/api/v1/auth/me")
def auth_me(authorization: str | None = Header(default=None)):
    """Dipanggil Frontend (cek_akses) di setiap halaman. Token dev-* dianggap CUSTOMER."""
    check_token(authorization)
    return {"user": {"id": 1, "name": "Customer Dev", "email": "dev@mail.ugm.ac.id", "role": "CUSTOMER"}}


@app.get("/api/v1/locations")
def list_locations(authorization: str | None = Header(default=None)):
    token = check_token(authorization)
    if token == "dev-empty":
        return {"locations": []}
    return {"locations": [loc for loc in LOCATIONS if loc["is_active"]]}


@app.get("/api/v1/locations/{location_id}")
def location_detail(location_id: int, authorization: str | None = Header(default=None)):
    token = check_token(authorization)
    if token == "dev-valid":
        for loc in LOCATIONS:
            if loc["id"] == location_id:
                return loc
    raise HTTPException(status_code=404, detail="Lokasi tidak ditemukan")


class OrderIn(BaseModel):
    # Field mengikuti API Contract 7.1. Field lain diabaikan (seperti Backend sungguhan).
    service_type: str
    pickup_location_id: int
    destination_location_id: int
    description: str = Field(min_length=1)
    expected_cost: float | None = Field(default=None, ge=0)


@app.post("/api/v1/orders", status_code=201)
def create_order(order: OrderIn, authorization: str | None = Header(default=None)):
    check_token(authorization)
    active_ids = {loc["id"] for loc in LOCATIONS if loc["is_active"]}
    if order.pickup_location_id not in active_ids or order.destination_location_id not in active_ids:
        raise HTTPException(status_code=404, detail="Lokasi tidak ditemukan atau tidak aktif")
    return {
        "message": "Order berhasil dibuat",
        "order": {
            "id": 101,
            "customer_id": 1,
            "driver_id": None,
            **order.model_dump(),
            "status": "OPEN",
        },
    }
