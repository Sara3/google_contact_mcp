"""Tests for the Google Contacts MCP server. No network: Google's client is faked."""
import json
import os
import stat
from unittest.mock import MagicMock
from urllib.parse import urlparse, parse_qs

import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from starlette.testclient import TestClient

from mcp_google_contacts_server import main as m

pytestmark = pytest.mark.anyio

PERSON = {
    "resourceName": "people/c1",
    "etag": "e1",
    "names": [{"displayName": "Ada Lovelace", "givenName": "Ada", "familyName": "Lovelace"}],
    "emailAddresses": [{"value": "ada@example.com"}],
    "phoneNumbers": [{"value": "+15551234567"}],
    "biographies": [{"value": "old note"}],
}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def reset_state(monkeypatch, tmp_path):
    m.user_tokens.clear()
    m.pending_states.clear()
    monkeypatch.setattr(m, "RUN_MODE", "http")
    monkeypatch.setenv("GOOGLE_CONTACTS_TOKEN_FILE", str(tmp_path / "cfg" / "token.json"))
    m.current_session_token.set(None)


def fake_service():
    svc = MagicMock()
    people = svc.people.return_value
    people.connections.return_value.list.return_value.execute.return_value = {"connections": [PERSON]}
    people.get.return_value.execute.return_value = dict(PERSON)
    people.updateContact.return_value.execute.side_effect = lambda: dict(PERSON)
    people.createContact.return_value.execute.return_value = {"resourceName": "people/c2"}
    people.deleteContact.return_value.execute.return_value = {}
    return svc


async def test_tools_have_titles_annotations_and_no_token_argument():
    async with create_connected_server_and_client_session(m.mcp_server) as client:
        tools = (await client.list_tools()).tools
    names = {t.name for t in tools}
    assert names == {"list_contacts", "get_contact", "create_contact", "update_contact", "delete_contact", "search_contacts"}
    for t in tools:
        assert t.title
        a = t.annotations
        assert a is not None
        for hint in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
            assert isinstance(getattr(a, hint), bool), (t.name, hint)
        assert "session_token" not in t.inputSchema.get("properties", {})
        assert "session_token" not in t.inputSchema.get("required", [])
    by = {t.name: t for t in tools}
    assert by["list_contacts"].annotations.readOnlyHint is True
    assert by["delete_contact"].annotations.destructiveHint is True
    assert by["update_contact"].annotations.destructiveHint is True
    assert "REPLACE" in by["update_contact"].description


async def test_unauthenticated_call_is_an_error_result():
    async with create_connected_server_and_client_session(m.mcp_server) as client:
        r = await client.call_tool("list_contacts", {})
    assert r.isError is True
    assert "/auth" in r.content[0].text


async def test_connection_token_selects_the_user(monkeypatch):
    svc = fake_service()
    m.user_tokens["tok-ada"] = {"access_token": "a", "refresh_token": "r", "email": "ada@example.com"}
    monkeypatch.setattr(m, "get_user_service", lambda token: svc if token == "tok-ada" else None)

    m.current_session_token.set("tok-ada")
    async with create_connected_server_and_client_session(m.mcp_server) as client:
        r = await client.call_tool("list_contacts", {})
    assert not r.isError
    assert "Ada Lovelace" in r.content[0].text

    m.current_session_token.set("someone-else")
    async with create_connected_server_and_client_session(m.mcp_server) as client:
        r = await client.call_tool("list_contacts", {})
    assert r.isError is True


async def test_deprecated_session_token_argument_still_works_and_is_not_forwarded(monkeypatch):
    svc = fake_service()
    seen = {}
    monkeypatch.setattr(m, "get_user_service", lambda token: svc if token == "legacy" else None)
    real_run_tool = m.run_tool

    def spy(service, name, arguments):
        seen.update(arguments)
        return real_run_tool(service, name, arguments)

    monkeypatch.setattr(m, "run_tool", spy)
    async with create_connected_server_and_client_session(m.mcp_server) as client:
        r = await client.call_tool("search_contacts", {"session_token": "legacy", "query": "ada"})
    assert not r.isError
    assert "session_token" not in seen


def test_update_contact_appends_email_and_replaces_notes():
    svc = fake_service()
    m.run_tool(svc, "update_contact", {"resource_name": "people/c1", "email": "new@example.com", "notes": "new note"})
    kwargs = svc.people.return_value.updateContact.call_args.kwargs
    body = kwargs["body"]
    assert [e["value"] for e in body["emailAddresses"]] == ["ada@example.com", "new@example.com"]
    assert body["biographies"] == [{"value": "new note", "contentType": "TEXT_PLAIN"}]
    assert set(kwargs["updatePersonFields"].split(",")) == {"emailAddresses", "biographies"}


def test_delete_contact_requires_a_resource_name():
    svc = fake_service()
    r = m.run_tool(svc, "delete_contact", {"resource_name": "ada@example.com"})
    assert r.isError is True
    svc.people.return_value.deleteContact.assert_not_called()
    ok = m.run_tool(svc, "delete_contact", {"resource_name": "people/c1"})
    assert ok[0].text == "Contact deleted."


def test_api_error_becomes_error_result():
    svc = fake_service()
    svc.people.return_value.get.return_value.execute.side_effect = RuntimeError("boom")
    r = m.run_tool(svc, "get_contact", {"identifier": "people/c1"})
    assert r.isError is True and "boom" in r.content[0].text


def test_local_token_file_is_private(tmp_path):
    creds = MagicMock()
    creds.to_json.return_value = json.dumps({"refresh_token": "r"})
    path = m.save_local_token(creds)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700


async def test_stdio_mode_without_token_tells_user_to_run_auth(monkeypatch):
    monkeypatch.setattr(m, "RUN_MODE", "stdio")
    async with create_connected_server_and_client_session(m.mcp_server) as client:
        r = await client.call_tool("list_contacts", {})
    assert r.isError is True
    assert "google-contact-mcp auth" in r.content[0].text


def test_oauth_start_uses_pkce_and_only_the_contacts_scope(monkeypatch):
    monkeypatch.setattr(m, "GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setattr(m, "GOOGLE_CLIENT_SECRET", "secret")
    client = TestClient(m.app)
    r = client.get("/auth", follow_redirects=False)
    assert r.status_code in (302, 307)
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["code_challenge_method"] == ["S256"]
    assert q["scope"] == ["https://www.googleapis.com/auth/contacts"]
    state = q["state"][0]
    assert m.pending_states[state]["code_verifier"]


def test_oauth_callback_rejects_unknown_state():
    client = TestClient(m.app)
    r = client.get("/oauth/callback?code=x&state=nope")
    assert r.status_code == 400
