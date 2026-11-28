
from fastapi import APIRouter, Request

from app.config import get_settings
from app.templating import templates

router = APIRouter(
    prefix="/customer/jastip",
    tags=["customer-jastip"],
)


@router.get("/", name="customer_jastip_form")
async def jastip_form_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="customer/jastip_form.html",
        context={"app_name": get_settings().app_name},
    )
