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
# Register specific offering routes before the generic /data/{entity}/{record_id}
# route so course-offering updates and deletions reach the offering service.
api_router.include_router(offerings.router, tags=["offerings"])
api_router.include_router(entities.router, tags=["entities"])
api_router.include_router(instructors.router, tags=["instructors"])
api_router.include_router(schedule.router, tags=["schedule"])
api_router.include_router(generate.router, tags=["generate"])
