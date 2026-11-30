from fastapi import APIRouter, Request

from app.config import get_settings
from app.router.auth import cek_akses
from app.templating import templates

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/", name="admin_dashboard")
def dashboard_page(request: Request):
    user, tolak = cek_akses(request, "ADMIN")
    if tolak:
        return tolak
    return templates.TemplateResponse(
        request=request,
        name="admin/dashboard.html",
        context={"app_name": get_settings().app_name, "user": user},
    )