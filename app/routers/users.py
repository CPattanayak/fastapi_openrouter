"""User CRUD endpoints: dynamic SQLAlchemy create/search/update over Postgres."""
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.db.session import get_session
from app.db import crud
from app.auth import get_current_user

router = APIRouter(tags=["users"])


def _serialize(u) -> dict:
    return {"id": u.id, "name": u.name, "address": u.address, "email": u.email, "phone": u.phone}


class CreateUserRequest(BaseModel):
    name: Optional[str] = None
    address: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None


class UpdateUserRequest(BaseModel):
    lookup: dict
    data: dict


@router.post("/create")
def create_user(payload: CreateUserRequest, _=Depends(get_current_user)):
    db = get_session()
    try:
        user = crud.create_user(db, **payload.model_dump())
        return _serialize(user)
    except ValueError as e:
        return {"error": str(e)}
    finally:
        db.close()


@router.get("/search")
def search_users(name: str = None, address: str = None, email: str = None,
                  phone: str = None, id: int = None, _=Depends(get_current_user)):
    db = get_session()
    try:
        filters = {k: v for k, v in dict(name=name, address=address, email=email, phone=phone, id=id).items()
                   if v is not None}
        users = crud.search_users(db, **filters)
        return [_serialize(u) for u in users]
    finally:
        db.close()


@router.put("/update")
def update_user(payload: UpdateUserRequest, _=Depends(get_current_user)):
    db = get_session()
    try:
        count = crud.update_user(db, payload.lookup, payload.data)
        return {"updated_rows": count}
    except ValueError as e:
        return {"error": str(e)}
    finally:
        db.close()
