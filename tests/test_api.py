import os
import httpx

BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000")
ADMIN_AUTH = (
    os.getenv("ADMIN_USERNAME", "admin"),
    os.getenv("ADMIN_PASSWORD", "admin-test-pass"),
)


def test_create_event_unauthorized_returns_401():
    """Создание мероприятия без авторизации возвращает 401."""
    resp = httpx.post(
        f"{BASE_URL}/api/events",
        json={
            "title": "Unauthorized Event",
            "date": "2026-12-25T19:00:00Z",
            "location": "Online",
            "capacity": 10,
        },
        timeout=5.0,
    )
    assert resp.status_code == 401


def test_get_missing_event_returns_404():
    """Запрос несуществующего мероприятия возвращает 404."""
    resp = httpx.get(f"{BASE_URL}/api/events/999999", timeout=5.0)
    assert resp.status_code == 404


def test_create_and_fetch_event():
    """Авторизованное создание мероприятия возвращает 201, запись читается и удаляется."""
    payload = {
        "title": "CI Test Meetup",
        "date": "2026-12-25T19:00:00Z",
        "location": "Test Hall",
        "capacity": 25,
    }
    create_resp = httpx.post(
        f"{BASE_URL}/api/events",
        json=payload,
        auth=ADMIN_AUTH,
        timeout=5.0,
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["title"] == payload["title"]
    assert created["location"] == payload["location"]
    assert created["capacity"] == payload["capacity"]
    event_id = created["id"]

    try:
        get_resp = httpx.get(f"{BASE_URL}/api/events/{event_id}", timeout=5.0)
        assert get_resp.status_code == 200
        assert get_resp.json()["id"] == event_id
    finally:
        del_resp = httpx.delete(
            f"{BASE_URL}/api/events/{event_id}",
            auth=ADMIN_AUTH,
            timeout=5.0,
        )
        assert del_resp.status_code == 204
