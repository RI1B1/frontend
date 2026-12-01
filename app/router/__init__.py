from fastapi import APIRouter

from app.router import auth, admin, chat, customer, driver, locations

router = APIRouter()

router.include_router(auth.router, prefix="/auth")

for feature_router in (
    customer.router,
    driver.router,
    chat.router,
    admin.router,
    locations.router,
):
    router.include_router(feature_router)
