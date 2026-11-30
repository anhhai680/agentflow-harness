"""The greeting service's routes."""

from fastapi import APIRouter

router = APIRouter(prefix="/v1")


@router.get("/greetings/{name}")
def read_greeting(name: str) -> str:
    """Read one greeting."""
    return name


@router.post("/greetings")
def add_greeting() -> None:
    """Add a greeting."""
