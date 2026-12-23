import asyncio
import os
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import FastAPI, Depends, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session, select, col
from starlette.datastructures import MutableHeaders

from database import engine, create_db_and_tables, get_session
from dependencies import CurrentUser, OwnedEvent, rate_limited
from models import (
    Event, EventCreate, EventUpdate, EventPublic,
    Registration, RegistrationCreate, RegistrationPublic,
    User, UserCreate, UserPublic, Token,
)
from realtime import broadcast, set_event_loop, stream_generator
from security import (
    hash_password, verify_password, create_access_token,
    note_login_failure, clear_login_failures,
)
import sys
import time
import httpx


from sqlalchemy import func
from redis_client import get_cached_stats, set_cached_stats, invalidate_stats_cache


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Создание таблиц и учётной записи администратора при старте."""
    create_db_and_tables()
    set_event_loop(asyncio.get_running_loop())
    with Session(engine) as session:
        login = os.getenv("ADMIN_USERNAME", "admin")
        admin = session.exec(select(User).where(User.username == login)).first()
        if admin is None:
            session.add(User(
                username=login,
                password_hash=hash_password(os.getenv("ADMIN_PASSWORD", "admin-test-pass")),
                role="admin",
            ))
            session.commit()
        elif admin.role != "admin":
            admin.role = "admin"
            session.commit()
    yield


app = FastAPI(title="Events DB", version="2.0", lifespan=lifespan)
SessionDep = Annotated[Session, Depends(get_session)]

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


class SecurityHeadersMiddleware:

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                if headers.get("content-type", "").startswith("text/html"):
                    headers["Content-Security-Policy"] = CSP
            await send(message)

        await self.app(scope, receive, send_with_headers)


app.add_middleware(SecurityHeadersMiddleware)
class RequestLoggingMiddleware:
    """Логирует каждый HTTP-запрос одной строкой в stdout."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        status_code = 500
        method = scope.get("method", "-")
        path = scope.get("path", "-")
        query = scope.get("query_string", b"").decode("utf-8", errors="replace")
        full_path = f"{path}?{query}" if query else path

        async def send_wrapper(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = (time.perf_counter() - start) * 1000
            sys.stdout.write(f'{method} {full_path} -> {status_code} ({duration_ms:.1f}ms)\n')
            sys.stdout.flush()


app.add_middleware(RequestLoggingMiddleware)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request, exc):
    return JSONResponse(
        status_code=400,
        content={"detail": "Невалидные данные", "errors": exc.errors()},
    )


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/events/stream")
async def events_stream():
    """SSE-поток изменений списка мероприятий."""
    return StreamingResponse(
        stream_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/events", response_model=EventPublic, status_code=201)
def create_event(event: EventCreate, session: SessionDep, user: CurrentUser):
    db_event = Event.model_validate(event)
    db_event.owner_id = user.id
    session.add(db_event)
    session.commit()
    session.refresh(db_event)
    invalidate_stats_cache()
    broadcast("created", EventPublic.model_validate(db_event).model_dump(mode="json"))
    return db_event


@app.get("/api/events", response_model=list[EventPublic])
def list_events(session: SessionDep, q: str | None = None, skip: int = 0, limit: int = 100):
    stmt = select(Event)
    if q:
        stmt = stmt.where(col(Event.title).ilike(f"%{q}%"))
    return session.exec(stmt.offset(skip).limit(limit)).all()

@app.get("/api/events/stats")
def events_stats(response: Response, session: SessionDep):

    cached = get_cached_stats()
    if cached is not None:
        response.headers["X-Cache"] = "HIT"
        return cached

    events = session.exec(select(Event)).all()
    registrations_count = int(
        session.exec(select(func.count()).select_from(Registration)).one()
    )
    total_capacity = sum(e.capacity for e in events)

    stats = {
        "total_events": len(events),
        "total_registrations": registrations_count,
        "total_capacity": total_capacity,
        "available_seats": max(total_capacity - registrations_count, 0),
    }
    set_cached_stats(stats)
    response.headers["X-Cache"] = "MISS"
    return stats



@app.get("/api/events/{event_id}", response_model=EventPublic)
def get_event(event_id: int, session: SessionDep):
    event = session.get(Event, event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Мероприятие не найдено")
    return event


@app.put("/api/events/{event_id}", response_model=EventPublic)
def update_event(event: OwnedEvent, event_update: EventCreate, session: SessionDep):
    for key, value in event_update.model_dump().items():
        setattr(event, key, value)
    session.add(event)
    session.commit()
    session.refresh(event)
    invalidate_stats_cache()
    return event


@app.patch("/api/events/{event_id}", response_model=EventPublic)
def patch_event(event: OwnedEvent, event_update: EventUpdate, session: SessionDep):
    update_data = event_update.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="Нужно хотя бы одно поле")
    for key, value in update_data.items():
        setattr(event, key, value)
    session.add(event)
    session.commit()
    session.refresh(event)
    invalidate_stats_cache()
    return event


@app.delete("/api/events/{event_id}", status_code=204)
def delete_event(event: OwnedEvent, session: SessionDep) -> Response:
    payload = EventPublic.model_validate(event).model_dump(mode="json")
    session.delete(event)
    session.commit()
    broadcast("deleted", payload)
    invalidate_stats_cache()
    return Response(status_code=204)

def request_ticket(event: Event, registration: RegistrationCreate) -> str:
    tickets_url = os.getenv("TICKETS_SERVICE_URL", "http://tickets:8001")
    try:
        resp = httpx.post(
            f"{tickets_url}/tickets",
            json={
                "event_id": event.id,
                "event_title": event.title,
                "name": registration.name,
                "email": registration.email,
            },
            timeout=3.0,
        )
        resp.raise_for_status()
        return resp.json()["ticket_code"]
    except (httpx.HTTPError, KeyError, ValueError):
        raise HTTPException(status_code=503, detail="Сервис билетов недоступен")

@app.post("/api/events/{event_id}/registrations", response_model=RegistrationPublic, status_code=201)
def create_registration(
    event_id: int,
    registration: RegistrationCreate,
    response: Response, 
    session: SessionDep,
    user: CurrentUser,
):
    event = session.get(Event, event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Мероприятие не найдено")

    count = session.exec(
        select(Registration).where(Registration.event_id == event_id)
    ).all()
    if len(count) >= event.capacity:
        raise HTTPException(status_code=409, detail="Лимит участников исчерпан")

    existing = session.exec(
        select(Registration).where(
            Registration.event_id == event_id,
            Registration.email == registration.email,
        )
    ).first()
    if existing:
        raise HTTPException(status_code=409, detail="Этот email уже зарегистрирован")

    ticket_code = request_ticket(event, registration)  

    db_registration = Registration(**registration.model_dump(), event_id=event_id)
    session.add(db_registration)
    session.commit()
    session.refresh(db_registration)
    response.headers["X-Ticket-Code"] = ticket_code  
    invalidate_stats_cache()
    return db_registration


@app.get("/api/events/{event_id}/registrations", response_model=list[RegistrationPublic])
def list_registrations(event_id: int, session: SessionDep):
    event = session.get(Event, event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Мероприятие не найдено")
    return session.exec(
        select(Registration).where(Registration.event_id == event_id)
    ).all()


@app.post("/auth/register", response_model=UserPublic, status_code=201)
def register(user_in: UserCreate, session: SessionDep):
    existing = session.exec(select(User).where(User.username == user_in.username)).first()
    if existing:
        raise HTTPException(status_code=409, detail="Пользователь с таким логином уже существует")
    user = User(username=user_in.username, password_hash=hash_password(user_in.password))
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


@app.get("/auth/login", response_model=UserPublic)
def login_basic(user: CurrentUser):
    """Проверка креденшелов через Basic Auth."""
    return user


@app.post("/auth/login", response_model=Token)
def login_token(user_in: UserCreate, session: SessionDep):
    user = session.exec(select(User).where(User.username == user_in.username)).first()
    ok = user is not None and verify_password(user_in.password, user.password_hash)
    if not ok:
        if note_login_failure(user_in.username):
            raise rate_limited()
        raise HTTPException(status_code=401, detail="Не авторизован")
    clear_login_failures(user_in.username)
    return Token(access_token=create_access_token(user))


@app.get("/auth/me", response_model=UserPublic)
def me(user: CurrentUser):
    return user


app.mount("/", StaticFiles(directory="static", html=True), name="static")