import sqlite3
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app import memory


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CADO_DB_PATH", str(tmp_path / "cado.db"))
    monkeypatch.setenv("CADO_DISABLE_WORKER", "1")
    with TestClient(app) as test_client:
        yield test_client


def test_memory_crud_and_restart(client, tmp_path, monkeypatch):
    payload = {"content": "I prefer Python for backend work", "category": "preference", "importance": 4, "tags": ["python", "backend"]}
    created = client.post("/memories", json=payload)
    assert created.status_code == 201
    item = created.json()
    assert item["source"] == "manual"
    assert item["created_at"] and item["updated_at"]
    assert client.get("/memories?q=backend&category=preference").json()[0]["id"] == item["id"]
    assert client.get("/memories?category=goal").json() == []
    changed = client.put(f"/memories/{item['id']}", json={**payload, "content": "I prefer TypeScript", "tags": ["typescript"]})
    assert changed.status_code == 200
    assert changed.json()["content"] == "I prefer TypeScript"
    assert client.get(f"/memories/{item['id']}").json()["tags"] == ["typescript"]
    # Reopen the same database with a fresh client.
    with TestClient(app) as reopened:
        assert reopened.get(f"/memories/{item['id']}").json()["content"] == "I prefer TypeScript"
    assert client.delete(f"/memories/{item['id']}").status_code == 204
    assert client.get(f"/memories/{item['id']}").status_code == 404


def test_explicit_chat_commands(client):
    first = client.post("/conversations/messages", json={"message": "Remember that I prefer Python for backend development."})
    assert first.status_code == 200
    assert "Saved to memory" in first.json()["messages"][-1]["content"]
    saved = client.get("/memories").json()
    assert len(saved) == 1 and saved[0]["category"] == "preference"
    conversation_id = first.json()["id"]
    recalled = client.post(f"/conversations/{conversation_id}/messages", json={"message": "What do you remember about my preferences?"})
    assert "Python" in recalled.json()["messages"][-1]["content"]
    updated = client.post(f"/conversations/{conversation_id}/messages", json={"message": "Update my preference to TypeScript"})
    assert "TypeScript" in updated.json()["messages"][-1]["content"]
    assert client.get("/memories").json()[0]["content"] == "TypeScript"
    forgotten = client.post(f"/conversations/{conversation_id}/messages", json={"message": "Forget TypeScript"})
    assert "Forgot" in forgotten.json()["messages"][-1]["content"]
    assert client.get("/memories").json() == []


def test_proposal_review_and_rejection(client, monkeypatch):
    async def fake_reply(_message, _history, _memories):
        return "I can help with that."
    monkeypatch.setattr("app.main.generate_reply", fake_reply)
    response = client.post("/conversations/messages", json={"message": "I prefer Python for scripts"})
    assert response.status_code == 200
    assert client.get("/memories").json() == []
    proposals = client.get("/memories/proposals").json()
    assert len(proposals) == 1
    proposal = proposals[0]
    with TestClient(app) as reopened:
        assert reopened.get("/memories/proposals").json()[0]["id"] == proposal["id"]
    edited = {"content": "I prefer Python for automation", "category": "preference", "importance": 5, "tags": ["automation"]}
    approved = client.post(f"/memories/proposals/{proposal['id']}/approve", json=edited)
    assert approved.status_code == 201
    assert approved.json()["content"] == edited["content"]
    assert client.get("/memories/proposals").json() == []
    assert len(client.get("/memories").json()) == 1
    client.post("/conversations/messages", json={"message": "My goal is to learn Rust"})
    next_proposal = client.get("/memories/proposals").json()[0]
    assert client.delete(f"/memories/proposals/{next_proposal['id']}").status_code == 204
    assert len(client.get("/memories").json()) == 1
    assert client.get("/memories/proposals").json() == []
    # Sensitive statements are not proposed automatically.
    client.post("/conversations/messages", json={"message": "My goal is to share my password"})
    assert client.get("/memories/proposals").json() == []


def test_relevant_context_and_exclusion(client, monkeypatch):
    for content, category in [("Cado uses FastAPI", "project"), ("I prefer Python backend code", "preference"), ("I grow roses", "personal")]:
        client.post("/memories", json={"content": content, "category": category})
    relevant = memory.retrieve_relevant("Help with my Cado backend project")
    assert {item["content"] for item in relevant} == {"Cado uses FastAPI", "I prefer Python backend code"}
    captured = []
    async def fake_reply(_message, _history, memories):
        captured.extend(memories)
        return "Let's continue."
    monkeypatch.setattr("app.main.generate_reply", fake_reply)
    assert client.post("/conversations/messages", json={"message": "Help with my Cado backend project"}).status_code == 200
    assert {item["content"] for item in captured} == {"Cado uses FastAPI", "I prefer Python backend code"}
    assert memory.retrieve_relevant("Explain the weather") == []


def test_clear_validation_and_missing_ids(client):
    assert client.post("/memories", json={"content": "  "}).status_code == 422
    assert client.post("/memories", json={"content": "Fine", "importance": 6}).status_code == 422
    assert client.post("/memories", json={"content": "Fine", "category": "unknown"}).status_code == 422
    assert client.get("/memories?category=unknown").status_code == 422
    assert client.post("/memories/clear", json={"confirm": "yes"}).status_code == 422
    assert client.put("/memories/missing", json={"content": "Fine"}).status_code == 404
    assert client.delete("/memories/missing").status_code == 404
    client.post("/memories", json={"content": "Temporary"})
    assert client.post("/memories/clear", json={"confirm": "DELETE ALL MEMORIES"}).json() == {"deleted": 1}
    assert client.get("/memories").json() == []


def test_database_error_is_safe(client, monkeypatch):
    def fail(*_args):
        raise sqlite3.DatabaseError("private database path /secret/example")
    monkeypatch.setattr("app.memory_routes.memory.list_memories", fail)
    result = client.get("/memories")
    assert result.status_code == 503
    assert result.json() == {"detail": "Local database is unavailable."}
    assert "/secret/example" not in result.text


def test_groq_receives_only_selected_memory(monkeypatch, tmp_path):
    from app import ai, model_provider
    from app.db import initialize
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'memory-context.db'))
    initialize()
    captured = {}

    class FakeProvider:
        async def complete(self, messages, **kwargs):
            captured['messages'] = messages
            return model_provider.Completion("Useful answer", {})

    monkeypatch.setattr(ai, "active_provider", FakeProvider)
    import asyncio
    result = asyncio.run(ai.generate_reply("Help with Cado", [], [
        {"category": "project", "content": "Cado uses FastAPI"}
    ]))
    assert result == "Useful answer"
    assert "Cado uses FastAPI" in captured["messages"][0]["content"]
    assert "Cado uses FastAPI" not in captured["messages"][-1]["content"]
