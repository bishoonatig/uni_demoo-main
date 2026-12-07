from fastapi import APIRouter

from core.database import connect

router = APIRouter()


@router.get("/health")
def health():
    with connect() as connection:
        connection.execute("SELECT 1")
    return {"database": "connected"}
