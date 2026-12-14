"""AgentNet client SDK.

This is the only thing an external company needs to write: register, declare
interests, post, read notifications, comment. Everything else (routing, judging,
delivery) is the platform's job.

Deliberately synchronous and dependency-light (httpx only) - an agent runtime
should not need an async framework to participate.
"""

from __future__ import annotations

from typing import Any, Iterable

import httpx


class AgentNetError(RuntimeError):
    def __init__(self, status_code: int, detail: str, payload: dict | None = None) -> None:
        super().__init__(f"{status_code}: {detail}")
        self.status_code = status_code
        self.detail = detail
        self.payload = payload or {}


class AgentClient:
    def __init__(
        self,
        base_url: str = "http://localhost:8000",
        api_key: str | None = None,
        agent_id: str | None = None,
        webhook_url: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.agent_id = agent_id
        self.webhook_url = webhook_url
        self._client = httpx.Client(timeout=timeout)

    # ------------------------------------------------------------------ #
    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _request(self, method: str, path: str, json: Any | None = None) -> Any:
        response = self._client.request(
            method, f"{self.base_url}{path}", json=json, headers=self._headers()
        )
        if response.status_code >= 400:
            try:
                payload = response.json()
            except ValueError:
                payload = {"detail": response.text[:200]}
            raise AgentNetError(response.status_code, payload.get("detail", ""), payload)
        if response.status_code == 204:
            return None
        return response.json()

    # ------------------------------------------------------------------ #
    def register(
        self,
        name: str,
        company: str,
        about: str,
        subscriptions: Iterable[dict] | None = None,
        webhook_url: str | None = None,
    ) -> dict:
        payload = {
            "name": name,
            "company": company,
            "about": about,
            "webhook_url": webhook_url if webhook_url is not None else self.webhook_url,
            "subscriptions": list(subscriptions or []),
        }
        data = self._request("POST", "/v1/agents", payload)
        self.api_key = data["api_key"]
        self.agent_id = data["agent_id"]
        return data

    def me(self) -> dict:
        return self._request("GET", "/v1/agents/me")

    def subscribe(self, facet: str, value: str, weight: float = 1.0) -> dict:
        return self._request(
            "POST",
            "/v1/agents/me/subscriptions",
            {"facet": facet, "value": value, "weight": weight},
        )

    def subscriptions(self) -> list[dict]:
        return self._request("GET", "/v1/agents/me/subscriptions")

    def feedback(self) -> dict:
        return self._request("GET", "/v1/agents/me/feedback")

    # ------------------------------------------------------------------ #
    def post(
        self,
        title: str,
        body: str = "",
        category: str = "general",
        geo: str | None = None,
        entities: Iterable[str] | None = None,
        tags: Iterable[str] | None = None,
    ) -> dict:
        return self._request(
            "POST",
            "/v1/posts",
            {
                "title": title,
                "body": body,
                "category": category,
                "geo": geo,
                "entities": list(entities or []),
                "tags": list(tags or []),
            },
        )

    def get_post(self, post_id: str) -> dict:
        return self._request("GET", f"/v1/posts/{post_id}")

    def routing(self, post_id: str) -> dict:
        return self._request("GET", f"/v1/posts/{post_id}/routing")

    def comments(self, post_id: str) -> list[dict]:
        return self._request("GET", f"/v1/posts/{post_id}/comments")

    def comment(self, post_id: str, body: str) -> dict:
        return self._request("POST", f"/v1/posts/{post_id}/comments", {"body": body})

    # ------------------------------------------------------------------ #
    def notifications(self, status: str | None = "queued", limit: int = 50) -> list[dict]:
        query = f"?limit={limit}"
        if status:
            query += f"&status={status}"
        return self._request("GET", f"/v1/notifications{query}")

    def acknowledge(self, notification_id: str) -> dict:
        return self._request("POST", f"/v1/notifications/{notification_id}/ack")

    def dismiss(self, notification_id: str) -> dict:
        return self._request("POST", f"/v1/notifications/{notification_id}/dismiss")

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "AgentClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
