from fastapi.testclient import TestClient
from app.main import app
from app.model_provider import ProviderError


def test_conversation_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setenv("CADO_DB_PATH", str(tmp_path / "cado.db"))

    async def fake_reply(message, history, memories):
        return f"Reply {len(history)}: {message}"

    monkeypatch.setattr("app.main.generate_reply", fake_reply)
    with TestClient(app) as client:
        assert client.get("/conversations").json() == []
        first = client.post("/conversations/messages", json={"message": "My Python project"})
        assert first.status_code == 200
        saved = first.json()
        identifier = saved["id"]
        assert saved["title"] == "My Python project"
        assert [item["role"] for item in saved["messages"]] == ["user", "assistant"]

        followup = client.post(f"/conversations/{identifier}/messages", json={"message": "Next step?"})
        assert followup.status_code == 200
        assert followup.json()["messages"][-1]["content"] == "Reply 2: Next step?"
        assert len(client.get(f"/conversations/{identifier}").json()["messages"]) == 4
        assert len(client.get("/conversations?q=Next%20step").json()) == 1
        assert client.patch(f"/conversations/{identifier}", json={"title": "Renamed project"}).json()["title"] == "Renamed project"
        assert client.delete(f"/conversations/{identifier}").status_code == 204
        assert client.get(f"/conversations/{identifier}").status_code == 404

    # A fresh app/client sees the same SQLite file, including the deletion.
    with TestClient(app) as client:
        assert client.get("/conversations").json() == []


def test_failed_generation_does_not_create_conversation(tmp_path, monkeypatch):
    monkeypatch.setenv("CADO_DB_PATH", str(tmp_path / "cado.db"))

    async def fail(_message, _history, _memories):
        raise ProviderError("missing_key", "GROQ_API_KEY is not configured")

    monkeypatch.setattr("app.main.generate_reply", fail)
    with TestClient(app) as client:
        assert client.post("/conversations/messages", json={"message": "Hello"}).status_code == 503
        assert client.get("/conversations").json() == []
        assert client.post("/conversations/messages", json={"message": "   "}).status_code == 422
        assert client.get("/conversations/missing").status_code == 404
