from fastapi import APIRouter

from api.routes import (
    entities,
    generate,
    health,
    instructors,
    offerings,
    schedule,
)

api_router = APIRouter(prefix="/api")

api_router.include_router(health.router, tags=["health"])
api_router.include_router(entities.router, tags=["entities"])
api_router.include_router(offerings.router, tags=["offerings"])
api_router.include_router(instructors.router, tags=["instructors"])
api_router.include_router(schedule.router, tags=["schedule"])
api_router.include_router(generate.router, tags=["generate"])
