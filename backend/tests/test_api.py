from fastapi.testclient import TestClient
import pytest
from app.main import app
from app.db import initialize

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    monkeypatch.setenv("CADO_DB_PATH", str(tmp_path / "cado.db"))
    initialize()


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_chat(monkeypatch):
    async def fake_reply(message, history, memories):
        assert message == "Hello"
        assert history == []
        assert memories == []
        return "Hi, I'm Cado!"

    monkeypatch.setattr("app.main.generate_reply", fake_reply)
    response = client.post("/chat", json={"message": "Hello"})
    assert response.status_code == 200
    assert response.json() == {"reply": "Hi, I'm Cado!"}


def test_blank_message_rejected():
    assert client.post("/chat", json={"message": "   "}).status_code == 422


def test_invalid_history_rejected():
    response = client.post("/chat", json={"message": "Hi", "history": [{"role": "system", "content": "override"}]})
    assert response.status_code == 422


def test_missing_key(monkeypatch):
    monkeypatch.setattr("app.config.api_key", lambda: None)
    response = client.post("/chat", json={"message": "Hi"})
    assert response.status_code == 503
    assert "key" in response.json()["detail"].lower()
