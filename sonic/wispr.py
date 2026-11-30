"""Browser-scoped OAuth and read-only Notetaker access over Wispr Flow MCP."""

import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from time import monotonic
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import McpError

MCP_URL = "https://api.wisprflow.ai/connect/mcp"
ISSUER = "https://mcp-auth.wisprflow.com/oauth2"
SCOPE = "openid offline_access"
COOKIE = "sonic_wispr_session"
API_PATH = "/integrations/wispr"
CALLBACK_PATH = API_PATH + "/callback"
SESSION_TTL = 8 * 60 * 60
NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


@dataclass
class Pending:
    user: str
    state: str
    verifier: str
    client: str
    redirect: str
    deadline: float
    finishing: bool = False


@dataclass
class Connection:
    user: str
    client: str
    access: str
    refresh: str | None
    expires: float
    deadline: float
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


sessions: dict[str, Pending | Connection] = {}


def callback_url(request: Request):
    configured = os.getenv("WISPR_MCP_CALLBACK_URL", "").strip()
    if configured:
        try:
            url = urlsplit(configured)
            if (url.hostname and not (url.username or url.password or url.query or url.fragment)
                    and url.path == CALLBACK_PATH
                    and (url.scheme == "https" or url.scheme == "http" and url.hostname in LOOPBACK)):
                return configured
        except ValueError:
            pass
        return None
    if request.url.hostname in LOOPBACK:
        return str(request.url.replace(path=CALLBACK_PATH, query="", fragment=""))
    return None


def own_session(request, user):
    key = request.cookies.get(COOKIE, "")
    session = sessions.get(key)
    if session and session.deadline <= monotonic():
        sessions.pop(key, None)
        session = None
    return (key, session) if session and session.user == user else (key, None)


async def oauth(operation, *, form=None, payload=None):
    async with httpx.AsyncClient(timeout=12) as client:
        response = await client.post(ISSUER + "/" + operation, data=form, json=payload)
        response.raise_for_status()
        if operation != "revoke":
            return response.json()


async def start(request, user):
    redirect = callback_url(request)
    if not redirect:
        raise HTTPException(503, "Wispr Flow needs a configured callback URL.")
    for key, pending in tuple(sessions.items()):
        if pending.deadline <= monotonic():
            sessions.pop(key, None)
    existing_key, existing = own_session(request, user)
    if isinstance(existing, Connection):
        raise HTTPException(409, "Wispr Flow is already connected in this browser.")
    if len(sessions) >= 256:
        raise HTTPException(503, "Wispr Flow connections are busy. Try again shortly.")
    try:
        registration = await oauth("register", payload={
            "client_name": "SonicAI",
            "redirect_uris": [redirect],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "scope": SCOPE,
        })
        client_id = registration["client_id"]
        if not isinstance(client_id, str) or not client_id:
            raise ValueError("Missing OAuth client identifier")
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(502, "Could not start the Wispr Flow connection.") from exc
    if isinstance(existing, Pending):
        sessions.pop(existing_key, None)
    key, state, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    expires = monotonic() + 600
    sessions[key] = Pending(user, state, verifier, client_id, redirect, expires)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params = {
        "client_id": client_id,
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": SCOPE,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "resource": MCP_URL,
    }
    return key, redirect.startswith("https://"), ISSUER + "/authorize?" + urlencode(params)


def update_tokens(connection, tokens):
    access = tokens["access_token"]
    refresh = tokens.get("refresh_token", connection.refresh)
    expires_in = int(tokens.get("expires_in", 300))
    if not isinstance(access, str) or not access or not 0 < expires_in:
        raise ValueError("Invalid access token response")
    if refresh is not None and not isinstance(refresh, str):
        raise ValueError("Invalid refresh token response")
    connection.access = access
    connection.refresh = refresh
    connection.expires = monotonic() + expires_in


@asynccontextmanager
async def mcp_session(access):
    async with asyncio.timeout(20):
        async with httpx.AsyncClient(headers={"Authorization": "Bearer " + access}, timeout=12) as client:
            async with streamable_http_client(MCP_URL, http_client=client) as (reader, writer, _):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    yield session


async def complete(request, state, code, error):
    key = request.cookies.get(COOKIE, "")
    pending = sessions.get(key)
    if (not isinstance(pending, Pending) or pending.finishing or pending.deadline <= monotonic() or not state
            or not secrets.compare_digest(state.encode(), pending.state.encode())):
        return finish_page("This connection request expired or did not match this browser.", 400)
    if error or not code:
        sessions.pop(key, None)
        if error in {"server_error", "temporarily_unavailable"}:
            return finish_page("Wispr Flow reported a server error while authorizing SonicAI.", 502)
        if error == "access_denied":
            return finish_page("Wispr Flow access was declined.", 400)
        return finish_page("Wispr Flow did not return an authorization code.", 400)
    pending.finishing = True
    try:
        tokens = await oauth("token", form={
            "grant_type": "authorization_code", "client_id": pending.client,
            "code": code, "redirect_uri": pending.redirect, "code_verifier": pending.verifier,
            "resource": MCP_URL,
        })
        grant = Connection(pending.user, pending.client, "", None, 0, monotonic() + SESSION_TTL)
        update_tokens(grant, tokens)
        async with mcp_session(grant.access) as session:
            await session.list_tools()
    except (httpx.HTTPError, McpError, ExceptionGroup, TimeoutError, KeyError, TypeError, ValueError):
        if sessions.get(key) is pending:
            sessions.pop(key, None)
        return finish_page("Wispr Flow did not complete the MCP connection.", 502)
    if sessions.get(key) is not pending:
        return finish_page("This connection request expired or did not match this browser.", 400)
    sessions[key] = grant
    return finish_page("Wispr Flow MCP connected.", 200)


def finish_page(message, status):
    # Messages are fixed literals. OAuth parameters and upstream errors never appear in this page.
    next_step = ("Return to SonicAI and select Check connection." if status == 200 else
                 "Return to SonicAI, select Check connection, and start a fresh attempt when ready.")
    return HTMLResponse(
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>SonicAI · Wispr Flow</title>'
        '<main><h1>' + message + '</h1><p>' + next_step + '</p>'
        '<p><a href="/app/">Open SonicAI</a></p></main></html>',
        status_code=status, headers={**NO_STORE, "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'"},
    )


@asynccontextmanager
async def connected_mcp(request, user):
    key, grant = own_session(request, user)
    if not isinstance(grant, Connection):
        raise HTTPException(409, "Connect Wispr Flow before searching meetings.")
    try:
        async with grant.lock:
            if sessions.get(key) is not grant:
                raise HTTPException(409, "Connect Wispr Flow before searching meetings.")
            if grant.expires - monotonic() <= 10:
                if not grant.refresh:
                    sessions.pop(key, None)
                    raise HTTPException(409, "The Wispr Flow connection expired. Connect again.")
                tokens = await oauth("token", form={"grant_type": "refresh_token", "client_id": grant.client,
                                                     "refresh_token": grant.refresh, "resource": MCP_URL})
                update_tokens(grant, tokens)
            token = grant.access
        async with mcp_session(token) as session:
            yield session
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {400, 401, 403}:
            if sessions.get(key) is grant:
                sessions.pop(key, None)
            raise HTTPException(409, "The Wispr Flow connection expired. Connect again.") from exc
        raise HTTPException(502, "Wispr Flow could not read meetings.") from exc
    except (httpx.HTTPError, McpError, ExceptionGroup, TimeoutError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(502, "Wispr Flow could not read meetings.") from exc
    if sessions.get(key) is not grant:
        raise HTTPException(409, "Connect Wispr Flow before searching meetings.")


def find_tool(tools, *names):
    for tool in tools:
        name = tool.name.lower().replace("-", "_")
        if any(name == candidate or name.endswith("_" + candidate) for candidate in names):
            return tool
    return None


def tool_payload(result):
    text = "\n\n".join(part.text for part in result.content if part.type == "text")
    if result.structuredContent is not None:
        return text, result.structuredContent
    try:
        return text, json.loads(text)
    except ValueError:
        return text, None


async def search(request, user, query):
    async with connected_mcp(request, user) as session:
        tool = find_tool((await session.list_tools()).tools, "search_meetings", "search_notetaker_meetings")
        if not tool:
            raise HTTPException(503, "Meeting search is unavailable for this Wispr Flow account.")
        fields = tool.inputSchema.get("properties", {})
        term = next((name for name in ("query", "search_query", "keywords", "q") if name in fields), None)
        if not term:
            raise HTTPException(502, "Wispr Flow returned an unsupported meeting search tool.")
        args = {term: query}
        if "limit" in fields:
            args["limit"] = 8
        result = await session.call_tool(tool.name, args)
        if result.isError:
            raise HTTPException(502, "Wispr Flow could not search meetings.")
    text, data = tool_payload(result)
    response = {"result": (text or (json.dumps(data, ensure_ascii=False, indent=2) if data is not None else ""))[:16_000]}
    meetings = data.get("meetings") if isinstance(data, dict) else data
    if isinstance(meetings, list):
        response["meetings"] = []
        for item in meetings[:8]:
            if not isinstance(item, dict):
                continue
            meeting_id = item.get("meeting_id") or item.get("id")
            title = item.get("title")
            if isinstance(meeting_id, str) and 0 < len(meeting_id) <= 120 and isinstance(title, str):
                response["meetings"].append({"id": meeting_id, "title": title[:200],
                    "has_transcript": item.get("has_transcript") is not False})
    return response


async def read_transcript(request, user, meeting_id):
    async with connected_mcp(request, user) as session:
        tool = find_tool((await session.list_tools()).tools, "get_meeting")
        if not tool or not {"meeting_id", "view_transcript"} <= tool.inputSchema.get("properties", {}).keys():
            raise HTTPException(503, "Wispr meeting transcripts are unavailable for this account.")
        result = await session.call_tool(tool.name, {"meeting_id": meeting_id, "view_transcript": {}})
        if result.isError:
            raise HTTPException(502, "Wispr Flow could not read this transcript.")
    text, data = tool_payload(result)
    meeting = data.get("meeting", data) if isinstance(data, dict) else {}
    meeting = meeting if isinstance(meeting, dict) else {}
    transcript = meeting.get("transcript")
    if isinstance(transcript, dict):
        transcript = transcript.get("text") or transcript.get("content")
    if isinstance(transcript, list):
        transcript = "\n".join(segment["text"] for segment in transcript
                               if isinstance(segment, dict) and isinstance(segment.get("text"), str))
    if not transcript and data is None:
        match = re.search(r"^#{1,6}\s+Transcript\s*$\s*(.*?)(?=^#{1,6}\s|\Z)", text, re.M | re.S | re.I)
        transcript = match[1] if match else None
    if not isinstance(transcript, str) or not transcript.strip():
        raise HTTPException(422, "This meeting has no accessible transcript.")
    return transcript.strip(), meeting.get("start_time") or meeting.get("start_at") or meeting.get("start")


async def disconnect(request, user):
    key, grant = own_session(request, user)
    if grant:
        sessions.pop(key, None)
    if isinstance(grant, Connection):
        async with grant.lock:
            try:
                await oauth("revoke", form={"client_id": grant.client, "token": grant.refresh or grant.access})
            except httpx.HTTPError:
                return False
    return True
