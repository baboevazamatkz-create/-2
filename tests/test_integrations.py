"""Test the API adapters with in-process transports, never with real credentials."""

import asyncio
import json
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import HTTPException
from fastapi.testclient import TestClient

tmp = tempfile.TemporaryDirectory()
os.environ["STROYSVOD_DB"] = str(Path(tmp.name) / "connections.sqlite")
from server import providers
from server.main import app
from server.storage import database


class Integrations(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(app, client=("127.0.0.1", 50000))
        s = self.c.post("/api/session").json()
        self.c.headers["Authorization"] = "Bearer " + s["token"]
        self.pid = s["project"]["id"]
        self.url = "/api/p/" + self.pid + "/integrations"
        self.marker = secrets.token_urlsafe(18)
        self.settings = dict(
            protocol="chat",
            url="https://api.openai.com/v1/chat/completions",
            model="fixture",
            label="Test",
            secret=self.marker,
        )

    def create(self, **kwargs):
        res = self.c.post(self.url + "/links", json={**self.settings, **kwargs})
        self.assertEqual(res.status_code, 200)
        return res.json()["id"]

    def test_vault_and_isolation(self):
        key = self.create()
        with database() as con:
            value = con.execute(
                "SELECT sealed FROM connectors WHERE id=?", (key,)
            ).fetchone()[0]
            self.assertNotIn(self.marker.encode(), value)
        self.assertNotIn(self.marker, self.c.get(self.url).text)
        outsider = TestClient(app, client=("127.0.0.1", 50000))
        outsider.headers["Authorization"] = (
            "Bearer " + outsider.post("/api/session").json()["token"]
        )
        for path in ["", "/messages"]:
            self.assertEqual(outsider.get(self.url + path).status_code, 404)
        self.assertEqual(outsider.delete(self.url + "/links/" + key).status_code, 404)
        different = self.c.post(
            "/api/projects", json={"project": {"name": "Другой"}}
        ).json()["project"]["id"]
        self.assertEqual(
            self.c.post(
                "/api/p/" + different + "/integrations/send",
                json={"channel": key, "question": "test"},
            ).status_code,
            404,
        )
        self.assertEqual(self.c.delete(self.url + "/links/" + key).status_code, 200)
        self.assertEqual(
            self.c.post(self.url + "/links/" + key + "/check").status_code, 404
        )

    def test_endpoints(self):
        for bad in [
            "http://api.openai.com",
            "https://user@host.invalid",
            "https://localhost/mcp",
            "https://api.openai.com.example.org/",
            "https://api.openai.com/v1?key=value",
        ]:
            with self.subTest(url=bad):
                res = self.c.post(
                    self.url + "/links", json={**self.settings, "url": bad}
                )
                self.assertEqual(res.status_code, 400)
                self.assertNotIn(self.marker, res.text)

    def test_model_formats_and_disclosure(self):
        replies = {
            "chat": {"choices": [{"message": {"content": "ответ"}}]},
            "anthropic": {"content": [{"type": "text", "text": "ответ"}]},
            "responses": {
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": "ответ"}],
                    }
                ]
            },
        }
        real = httpx.AsyncClient
        for protocol, response in replies.items():
            with self.subTest(protocol=protocol):
                key = self.create(protocol=protocol)
                sent = []

                async def handle(request):
                    sent.append(json.loads(request.content))
                    self.assertIn(
                        self.marker,
                        request.headers.get("x-api-key")
                        or request.headers.get("Authorization"),
                    )
                    return httpx.Response(200, json=response)

                with patch.object(
                    providers.httpx,
                    "AsyncClient",
                    side_effect=lambda **kwargs: real(
                        transport=httpx.MockTransport(handle), **kwargs
                    ),
                ):
                    self.assertEqual(
                        self.c.post(self.url + "/links/" + key + "/check").status_code,
                        200,
                    )
                    req = dict(question="Кто подписывает письма?", channel=key)
                    self.assertEqual(
                        self.c.post(self.url + "/send", json=req).status_code, 200
                    )
                    self.assertNotIn("выдержки", str(sent[-1]))
                    self.assertNotIn("Тестов", str(sent[-1]))
                    preview = self.c.post(
                        self.url + "/context", json={"question": req["question"]}
                    ).json()
                    self.assertIn("[скрыто]", preview["sources"][0]["text"])
                    req.update(
                        version=preview["version"],
                        selected=[preview["sources"][0]["choice"]],
                    )
                    self.assertEqual(
                        self.c.post(
                            self.url + "/send", json={**req, "version": -1}
                        ).status_code,
                        409,
                    )
                    self.assertEqual(
                        self.c.post(
                            self.url + "/send",
                            json={**req, "selected": ["unknown"]},
                        ).status_code,
                        409,
                    )
                    self.assertEqual(
                        self.c.post(
                            self.url + "/send",
                            json=req,
                        ).status_code,
                        200,
                    )
                    self.assertIn("[скрыто]", str(sent[-1]))
                    self.assertNotIn("Тестов", str(sent[-1]))
                    msg = self.c.get(self.url + "/messages").json()[0]
                    self.assertEqual(msg["answer"], "ответ")
                    self.assertEqual(msg["sources"], preview["sources"][:1])
                    self.assertNotIn(self.marker, str(msg))

    def test_reservations_and_estimates(self):
        key = self.create()
        link = self.url + "/links/" + key

        def set_limit(n):
            return self.c.post(
                link + "/limits", json=dict(calls=n, inputRate=2, outputRate=6)
            ).raise_for_status()

        set_limit(1)
        with patch.object(
            providers,
            "ask",
            return_value=providers.ModelAnswer('{"intent":"search"}', 100, 50),
        ) as call:
            self.c.post(link + "/check").raise_for_status()
            self.assertEqual(
                self.c.post(
                    self.url + "/send", json=dict(channel=key, question="Какой срок?")
                ).status_code,
                429,
            )
            self.assertEqual(call.await_count, 1)
            usage = self.c.get(self.url).json()["links"][0]["usage"]
            self.assertAlmostEqual(usage["estimate"], 0.0005)
            self.assertEqual(
                (usage["total"], usage["measured"], usage["priced"]), (1, 1, 1)
            )
            self.assertTrue(usage["structured"])
            set_limit(0)
            self.assertEqual(self.c.post(link + "/check").status_code, 429)
            self.assertEqual(call.await_count, 1)
        set_limit(None)
        with patch.object(providers, "ask", return_value="без JSON") as call:
            self.c.post(link + "/check").raise_for_status()
            self.assertEqual(
                self.c.post(
                    link + "/interpret", json=dict(question="Нужен акт")
                ).status_code,
                409,
            )
            self.assertEqual(call.await_count, 1)
        with patch.object(providers, "ask", side_effect=HTTPException(502, "Ошибка")):
            self.assertEqual(self.c.post(link + "/check").status_code, 502)
        info = self.c.get(self.url).json()["links"][0]["usage"]
        self.assertEqual((info["total"], info["measured"], info["failed"]), (3, 1, 1))
        self.assertFalse(info["structured"])
        other = TestClient(app, client=("127.0.0.1", 50000))
        other.headers["Authorization"] = (
            "Bearer " + other.post("/api/session").json()["token"]
        )
        self.assertEqual(
            other.post(link + "/limits", json=dict(calls=100)).status_code, 404
        )
        self.assertNotIn(self.marker, str(info))
        self.assertEqual(
            providers.counts({"usage": {"prompt_tokens": 32, "completion_tokens": 49}}),
            (32, 49),
        )
        self.assertEqual(
            providers.counts({"usage": {"input_tokens": 0, "output_tokens": 7}}), (0, 7)
        )
        self.assertEqual(
            providers.counts({"usage": {"input_tokens": -1}}), (None, None)
        )

    def test_api_errors_are_sanitized(self):
        real = httpx.AsyncClient
        key = self.create()

        def handle(request):
            return httpx.Response(401, text=self.marker)

        with patch.object(
            providers.httpx,
            "AsyncClient",
            side_effect=lambda **kwargs: real(
                transport=httpx.MockTransport(handle), **kwargs
            ),
        ):
            res = self.c.post(self.url + "/links/" + key + "/check")
            self.assertEqual(res.status_code, 502)
            self.assertNotIn(self.marker, res.text)

    def test_mcp_delegation(self):
        asyncio.run(self.exchange())

    async def exchange(self):
        def grant(scopes):
            return self.c.post(
                self.url + "/grants",
                json={"label": "Агент", "scopes": scopes, "days": 1},
            ).json()

        agent = grant(["submit", "answer"])
        second = grant(["answer"])
        read = grant(["search"])
        self.assertEqual(self.c.post("/mcp/", json={}).status_code, 401)
        self.assertNotIn(agent["token"], self.c.get(self.url).text)
        real = httpx.AsyncClient

        def local(**kwargs):
            return real(transport=httpx.ASGITransport(app=app), **kwargs)

        async with app.router.lifespan_context(app):
            config = dict(url="https://mcp.deepwiki.com/mcp/")
            with patch.object(providers.httpx, "AsyncClient", side_effect=local):

                async def invoke(name, args, client=agent):
                    return await providers.remote(config, client["token"], name, args)

                tools = await providers.remote(config, agent["token"])
                self.assertEqual(
                    {t["name"] for t in tools},
                    {"submit_task", "reply_task", "search_project", "list_tasks"},
                )
                await invoke("submit_task", {"question": "Проверьте акт"})
                messages = self.c.get(self.url + "/messages").json()
                self.assertEqual(messages[0]["question"], "Проверьте акт")
                self.c.post(
                    self.url + "/messages/" + messages[0]["id"] + "/reply",
                    json={"answer": "Согласовано"},
                )
                self.assertIn(
                    "Согласовано", await invoke("list_tasks", {"pending_only": False})
                )
                outgoing = self.c.post(
                    self.url + "/send",
                    json={"question": "Проверьте схему", "channel": agent["id"]},
                ).json()
                self.assertIn("Проверьте схему", await invoke("list_tasks", {}))
                reply = {"task_id": outgoing["id"], "answer": "Готово"}
                with self.assertRaises(HTTPException):
                    await invoke("reply_task", reply, second)
                self.assertIn("answered", await invoke("reply_task", reply))
                with self.assertRaises(HTTPException):
                    await invoke("reply_task", reply)
                with self.assertRaises(HTTPException):
                    await invoke("search_project", {"query": "Договор"}, agent)
                self.assertIn(
                    "Договор",
                    await invoke("search_project", {"query": "Договор"}, read),
                )
                self.assertEqual(
                    self.c.delete(self.url + "/grants/" + agent["id"]).status_code, 200
                )
                auth = {"Authorization": "Bearer " + agent["token"]}
                self.assertEqual(
                    self.c.post("/mcp/", json={}, headers=auth).status_code, 401
                )
                self.assertEqual(
                    self.c.get("/api/workspace", headers=auth).status_code, 401
                )
                with database() as con:
                    con.execute("UPDATE agents SET expires=0 WHERE id=?", (read["id"],))
                self.assertEqual(
                    self.c.post(
                        "/mcp/",
                        json={},
                        headers={"Authorization": "Bearer " + read["token"]},
                    ).status_code,
                    401,
                )
