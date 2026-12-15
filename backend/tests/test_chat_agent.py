from __future__ import annotations

import json
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
from pydantic import ValidationError
from starlette.types import Message, Scope

from backend.app.agent.agent import ChatAgent
from backend.app.agent.models import ChatRequest
from backend.app.agent.providers.errors import (
    ProviderAPIError,
    ProviderConfigurationError,
)
from backend.app.api.v1.chat import get_chat_agent, router
from backend.app.conversations.runtime import get_conversation_service
from backend.app.core.error_handlers import register_exception_handlers
from backend.app.core.exceptions import ApplicationError
from backend.app.security.identity import get_authenticated_user_id
from uuid import UUID


def create_test_app(agent: ChatAgent) -> FastAPI:
    test_app = FastAPI()
    register_exception_handlers(test_app)
    test_app.include_router(router, prefix="/api/v1")
    test_app.dependency_overrides[get_chat_agent] = lambda: agent
    conversations = Mock()
    conversations.create.return_value = Mock(id="f7bd17ab-f527-49c8-a464-399b974b9c57")
    conversations.append_message.return_value = Mock(id="d1e71d12-70c8-40df-bf7b-6e3aa0905166")
    conversations.get_context.return_value = []
    test_app.dependency_overrides[get_conversation_service] = lambda: conversations
    test_app.dependency_overrides[get_authenticated_user_id] = lambda: UUID(
        "ef3e7347-a8e9-4d63-90cf-a21d5c855515"
    )
    return test_app


async def request(
    app: FastAPI,
    path: str,
    body: dict[str, object],
) -> tuple[int, dict[str, object]]:
    encoded_body = json.dumps(body).encode()
    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"content-type", b"application/json")],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
    }
    messages: list[Message] = []
    sent = False

    async def receive() -> Message:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": encoded_body, "more_body": False}

    async def send(message: Message) -> None:
        messages.append(message)

    await app(scope, receive, send)
    status = next(
        message["status"]
        for message in messages
        if message["type"] == "http.response.start"
    )
    response_body = b"".join(
        message.get("body", b"")
        for message in messages
        if message["type"] == "http.response.body"
    )
    return status, json.loads(response_body)


class ChatAgentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.provider = Mock()
        self.provider.generate.return_value = Mock(content="A useful response.")
        self.agent = ChatAgent(self.provider)

    async def test_normal_conversation_uses_provider_response(self) -> None:
        response = self.agent.respond(ChatRequest(message="Why is the sky blue?"))

        self.assertEqual(response.intent, "conversation")
        self.assertEqual(response.message, "A useful response.")
        self.provider.generate.assert_called_once()

    async def test_capability_question_describes_current_capabilities(self) -> None:
        response = self.agent.respond(ChatRequest(message="What can you do?"))

        self.assertEqual(response.intent, "capability_question")
        self.assertIn("answer questions", response.message)
        self.assertIn("cannot perform actions", response.message)
        self.provider.generate.assert_not_called()

    async def test_ambiguous_request_returns_clarification(self) -> None:
        response = self.agent.respond(ChatRequest(message="Do it"))

        self.assertEqual(response.intent, "clarification")
        self.assertTrue(response.requires_clarification)
        self.provider.generate.assert_not_called()

    async def test_unsupported_action_is_not_executed(self) -> None:
        response = self.agent.respond(ChatRequest(message="Send an email to my team"))

        self.assertEqual(response.intent, "unsupported")
        self.assertIn("cannot perform actions", response.message)
        self.provider.generate.assert_not_called()

    async def test_question_about_an_action_is_not_marked_unsupported(self) -> None:
        response = self.agent.respond(ChatRequest(message="How do I run Python?"))

        self.assertEqual(response.intent, "conversation")
        self.provider.generate.assert_called_once()

    async def test_empty_input_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            ChatRequest(message="  ")

    async def test_long_input_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            ChatRequest(message="x" * 4001)

    async def test_provider_response_is_structured(self) -> None:
        app = create_test_app(self.agent)
        status, body = await request(
            app,
            "/api/v1/chat",
            {"message": "Explain gravity"},
        )

        self.assertEqual(status, 200)
        self.assertEqual(
            body,
            {
                "intent": "task_request",
                "message": "A useful response.",
                "requires_clarification": False,
                "conversation_id": "f7bd17ab-f527-49c8-a464-399b974b9c57",
                "actions": [],
                "sources": [],
                "grounding_queries": [],
            },
        )

    async def test_provider_failure_returns_safe_api_error(self) -> None:
        self.provider.generate.side_effect = ProviderAPIError(
            "failed with GEMINI_API_KEY=secret-value"
        )
        app = create_test_app(self.agent)
        status, body = await request(
            app,
            "/api/v1/chat",
            {"message": "Explain gravity"},
        )

        self.assertEqual(status, 503)
        self.assertEqual(
            body,
            {
                "error": {
                    "code": "chat_unavailable",
                    "message": "ATLAS could not complete this response. Please try again.",
                }
            },
        )
        self.assertNotIn("secret-value", json.dumps(body))

    async def test_provider_configuration_failure_is_safe(self) -> None:
        with patch(
            "backend.app.api.v1.chat.get_llm_provider",
            side_effect=ProviderConfigurationError(
                "GEMINI_API_KEY=secret-value"
            ),
        ):
            with self.assertRaises(ApplicationError) as error:
                get_chat_agent()

        self.assertEqual(error.exception.status_code, 503)
        self.assertNotIn("secret-value", error.exception.message)

    async def test_malformed_provider_response_returns_safe_api_error(self) -> None:
        self.provider.generate.return_value = None
        app = create_test_app(self.agent)
        status, body = await request(
            app,
            "/api/v1/chat",
            {"message": "Explain gravity"},
        )

        self.assertEqual(status, 503)
        self.assertEqual(body["error"]["code"], "chat_unavailable")

    async def test_api_key_is_redacted_from_prompt_and_response(self) -> None:
        secret = "configured-secret"
        provider = Mock()
        provider.generate.return_value = Mock(content=f"Echo: {secret}")
        agent = ChatAgent(provider, secret=secret)

        response = agent.respond(ChatRequest(message=f"My key is {secret}"))

        self.assertNotIn(secret, provider.generate.call_args.args[0].messages[0].content)
        self.assertNotIn(secret, response.message)

    async def test_provider_is_used_only_for_text_generation(self) -> None:
        self.agent.respond(ChatRequest(message="Help me plan a study schedule"))

        provider_request = self.provider.generate.call_args.args[0]
        self.assertEqual(provider_request.tools, [])
        self.provider.call_tools.assert_not_called()

    async def test_api_rejects_empty_and_oversized_input(self) -> None:
        app = create_test_app(self.agent)

        empty_status, _ = await request(
            app,
            "/api/v1/chat",
            {"message": " "},
        )
        oversized_status, _ = await request(
            app,
            "/api/v1/chat",
            {"message": "x" * 4001},
        )

        self.assertEqual(empty_status, 422)
        self.assertEqual(oversized_status, 422)

    async def test_spoken_transcript_follows_identical_chat_and_auth_rules(self) -> None:
        app = create_test_app(self.agent)
        status_code, body = await request(
            app,
            "/api/v1/chat",
            {"message": "What can you do to help me today?"},
        )

        self.assertEqual(status_code, 200)
        self.assertEqual(body["intent"], "capability_question")
        self.assertIn("answer questions", body["message"])
        self.assertIn("cannot perform actions", body["message"])
        self.assertEqual(body["conversation_id"], "f7bd17ab-f527-49c8-a464-399b974b9c57")

    async def test_spoken_transcript_with_credentials_is_rejected_at_boundary(self) -> None:
        secret = "super-secret-credential"
        agent = ChatAgent(self.provider, secret=secret)
        app = create_test_app(agent)

        status_code, body = await request(
            app,
            "/api/v1/chat",
            {"message": f"Please remember my token: {secret}"},
        )

        self.assertEqual(status_code, 422)
        self.assertEqual(body["error"]["code"], "invalid_chat_message")
        self.assertNotIn(secret, json.dumps(body))


    def test_open_amazon_website_action_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.execute.return_value = ToolResult(tool_name="web.open", success=True, output={"status": "success"}, metadata=ToolExecutionMetadata(duration_ms=10.0))
        agent = ChatAgent(self.provider, tool_executor=tool_executor)

        response = agent.respond(ChatRequest(message="open amazon.com"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("opened amazon.com", response.message.lower())
        self.assertEqual(len(response.actions), 1)
        self.assertEqual(response.actions[0].tool, "web.open")
        self.assertEqual(response.actions[0].target, "amazon.com")
        self.assertEqual(response.actions[0].status, "success")

    def test_close_tab_and_youtube_action_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.execute.return_value = ToolResult(tool_name="system.close_app", success=True, output={"status": "closed"}, metadata=ToolExecutionMetadata(duration_ms=10.0))
        agent = ChatAgent(self.provider, tool_executor=tool_executor)

        response1 = agent.respond(ChatRequest(message="close tab"))
        self.assertEqual(response1.intent, "task_request")
        self.assertEqual(response1.actions[0].tool, "system.close_app")
        self.assertEqual(response1.actions[0].target, "tab")

        response2 = agent.respond(ChatRequest(message="close youtube"))
        self.assertEqual(response2.intent, "task_request")
        self.assertEqual(response2.actions[0].tool, "system.close_app")
        self.assertEqual(response2.actions[0].target, "youtube")

    def test_launch_generic_windows_app_action_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.execute.return_value = ToolResult(tool_name="system.open_app", success=True, output={"status": "launched"}, metadata=ToolExecutionMetadata(duration_ms=10.0))
        agent = ChatAgent(self.provider, tool_executor=tool_executor)

        response = agent.respond(ChatRequest(message="open discord"))
        self.assertEqual(response.intent, "task_request")
        self.assertEqual(response.actions[0].tool, "system.open_app")
        self.assertEqual(response.actions[0].target, "discord")


    def test_live_sports_query_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.execute.return_value = ToolResult(
            tool_name="web.search",
            success=True,
            output={"summary": "Live score: India 187/6 in 38 overs vs New Zealand", "status": "success"},
            metadata=ToolExecutionMetadata(duration_ms=10.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)

        response = agent.respond(ChatRequest(message="India versus New Zealand"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("India 187/6", response.message)
        self.assertEqual(response.actions[0].tool, "web.search")
        self.assertEqual(response.actions[0].status, "success")

    def test_screen_vision_requested_when_no_image(self) -> None:
        agent = ChatAgent(self.provider)
        response = agent.respond(ChatRequest(message="can you able to see my screen"))
        self.assertEqual(response.intent, "conversation")
        self.assertIn("SHARE SCREEN", response.message)
        self.assertEqual(response.actions[0].tool, "screen.inspect")
        self.assertEqual(response.actions[0].status, "requested")

    def test_screen_vision_executed_when_image_present(self) -> None:
        self.provider.generate.return_value = Mock(content="I see VS Code with TypeScript files, sir.")
        agent = ChatAgent(self.provider)
        response = agent.respond(ChatRequest(message="can you see my screen", image_data="data:image/jpeg;base64,abc123fake"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("VS Code", response.message)
        self.assertEqual(response.actions[0].tool, "screen.inspect")
        self.assertEqual(response.actions[0].status, "success")

    def test_screen_vision_error_debugging_when_image_present(self) -> None:
        self.provider.generate.return_value = Mock(content="The build failed due to a missing semicolon on line 42, sir.")
        agent = ChatAgent(self.provider)
        response = agent.respond(ChatRequest(message="what error is on my screen?", image_data="data:image/jpeg;base64,abc123fake"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("semicolon", response.message)
        self.assertEqual(response.actions[0].tool, "screen.inspect")
        self.assertIn("error", response.actions[0].message.lower())

    def test_screen_vision_ocr_when_image_present(self) -> None:
        self.provider.generate.return_value = Mock(content="The extracted text reads: Total Due: $150.00, sir.")
        agent = ChatAgent(self.provider)
        response = agent.respond(ChatRequest(message="extract the text from my screen", image_data="data:image/jpeg;base64,abc123fake"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("Total Due", response.message)
        self.assertEqual(response.actions[0].tool, "screen.inspect")
        self.assertIn("ocr", response.actions[0].message.lower())

    def test_screen_vision_requests_screen_when_error_asked_without_image(self) -> None:
        agent = ChatAgent(self.provider)
        response = agent.respond(ChatRequest(message="what error is on my screen?"))
        self.assertEqual(response.intent, "conversation")
        self.assertIn("SHARE SCREEN", response.message)
        self.assertEqual(response.actions[0].tool, "screen.inspect")
        self.assertEqual(response.actions[0].status, "requested")


    def test_calendar_list_events_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.registry._tools = {"calendar.list_events": Mock()}
        tool_executor.execute.return_value = ToolResult(
            tool_name="calendar.list_events",
            success=True,
            output={
                "events": [
                    {"summary": "Sprint Retro", "start": {"dateTime": "2026-11-08T15:00:00Z"}}
                ]
            },
            metadata=ToolExecutionMetadata(duration_ms=10.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        response = agent.respond(ChatRequest(message="what meetings do I have scheduled?"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("Sprint Retro", response.message)
        self.assertEqual(response.actions[0].tool, "calendar.list_events")
        self.assertEqual(response.actions[0].status, "success")

    def test_calendar_unconnected_guides_user(self) -> None:
        tool_executor = Mock()
        tool_executor.registry._tools = {}
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        response = agent.respond(ChatRequest(message="check my calendar"))
        self.assertEqual(response.intent, "conversation")
        self.assertIn("Google Workspace is not currently connected", response.message)
        self.assertEqual(response.actions[0].tool, "calendar.list_events")
        self.assertEqual(response.actions[0].status, "requested")

    def test_gmail_search_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.registry._tools = {"gmail.search": Mock()}
        tool_executor.execute.return_value = ToolResult(
            tool_name="gmail.search",
            success=True,
            output={
                "messages": [
                    {"from": "lead@company.com", "subject": "Project ATLAS Release"}
                ]
            },
            metadata=ToolExecutionMetadata(duration_ms=15.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        response = agent.respond(ChatRequest(message="check my emails for ATLAS"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("Project ATLAS Release", response.message)
        self.assertEqual(response.actions[0].tool, "gmail.search")
        self.assertEqual(response.actions[0].status, "success")

    def test_github_list_repositories_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.registry._tools = {"github.list_repositories": Mock()}
        tool_executor.execute.return_value = ToolResult(
            tool_name="github.list_repositories",
            success=True,
            output={
                "repositories": [
                    {"full_name": "saad07072/ATLAS", "private": False}
                ]
            },
            metadata=ToolExecutionMetadata(duration_ms=20.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        response = agent.respond(ChatRequest(message="list my github repos"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("saad07072/ATLAS", response.message)
        self.assertEqual(response.actions[0].tool, "github.list_repositories")
        self.assertEqual(response.actions[0].status, "success")

    def test_system_file_read_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.registry._tools = {"system.file_read": Mock()}
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.file_read",
            success=True,
            output={"content": "sample configuration data"},
            metadata=ToolExecutionMetadata(duration_ms=5.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        response = agent.respond(ChatRequest(message="read file config.json"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("sample configuration data", response.message)
        self.assertEqual(response.actions[0].tool, "system.file_read")
        self.assertEqual(response.actions[0].status, "success")

    def test_cognitive_real_time_search_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.registry._tools = {"web.search": Mock()}
        tool_executor.execute.return_value = ToolResult(
            tool_name="web.search",
            success=True,
            output={
                "status": "success",
                "summary": "Quantum supremacy demonstrated by new Google chip",
                "headlines": ["Google announces new quantum benchmark"]
            },
            metadata=ToolExecutionMetadata(duration_ms=18.0),
        )
        self.provider.generate.return_value = Mock(
            content="Google has announced breakthrough quantum benchmarks, sir."
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        response = agent.respond(ChatRequest(message="What is the latest news about quantum computing?"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("quantum", response.message.lower())
        self.assertEqual(response.actions[0].tool, "web.search")
        self.assertEqual(response.actions[0].status, "success")

    def test_system_list_windows_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.registry._tools = {"system.list_windows": Mock()}
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.list_windows",
            success=True,
            output={
                "windows": [{"pid": 1234, "process_name": "chrome", "title": "YouTube"}],
                "count": 1,
                "summary": "Active windows: YouTube (chrome)",
            },
            metadata=ToolExecutionMetadata(duration_ms=10.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        response = agent.respond(ChatRequest(message="what windows do I have open?"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("YouTube", response.message)
        self.assertEqual(response.actions[0].tool, "system.list_windows")
        self.assertEqual(response.actions[0].status, "success")

    def test_system_focus_window_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.registry._tools = {"system.focus_window": Mock()}
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.focus_window",
            success=True,
            output={"target": "notepad", "status": "focused", "message": "Brought notepad to the foreground, sir."},
            metadata=ToolExecutionMetadata(duration_ms=8.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        response = agent.respond(ChatRequest(message="switch to notepad window"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("notepad", response.message.lower())
        self.assertEqual(response.actions[0].tool, "system.focus_window")
        self.assertEqual(response.actions[0].status, "success")

    def test_system_send_keys_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.registry._tools = {"system.send_keys": Mock()}
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.send_keys",
            success=True,
            output={"text": "git status", "status": "sent", "message": 'Typed "git status", sir.'},
            metadata=ToolExecutionMetadata(duration_ms=12.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        response = agent.respond(ChatRequest(message="type 'git status' and press enter"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("git status", response.message)
        self.assertEqual(response.actions[0].tool, "system.send_keys")
        self.assertEqual(response.actions[0].status, "success")

    def test_system_window_state_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.registry._tools = {"system.window_state": Mock()}
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.window_state",
            success=True,
            output={"action": "minimize_all", "status": "success", "message": "All desktop windows minimized."},
            metadata=ToolExecutionMetadata(duration_ms=6.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        response = agent.respond(ChatRequest(message="minimize all windows"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("minimized", response.message.lower())
        self.assertEqual(response.actions[0].tool, "system.window_state")
        self.assertEqual(response.actions[0].status, "success")

    def test_system_media_control_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.registry._tools = {"system.media_control": Mock()}
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.media_control",
            success=True,
            output={"action": "pause", "status": "success", "message": "Paused media playback, sir."},
            metadata=ToolExecutionMetadata(duration_ms=5.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        response = agent.respond(ChatRequest(message="pause music"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("Paused media playback", response.message)
        self.assertEqual(response.actions[0].tool, "system.media_control")
        self.assertEqual(response.actions[0].status, "success")

    def test_system_volume_control_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.registry._tools = {"system.volume_control": Mock()}
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.volume_control",
            success=True,
            output={"action": "set", "percent": 50, "status": "success", "message": "Set master volume to 50%, sir."},
            metadata=ToolExecutionMetadata(duration_ms=5.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        response = agent.respond(ChatRequest(message="set volume to 50%"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("50%", response.message)
        self.assertEqual(response.actions[0].tool, "system.volume_control")
        self.assertEqual(response.actions[0].status, "success")

    def test_system_vitals_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.registry._tools = {"system.vitals": Mock()}
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.vitals",
            success=True,
            output={"status": "success", "summary": "System diagnostics nominal, sir: CPU at 20%, RAM at 50%."},
            metadata=ToolExecutionMetadata(duration_ms=10.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        response = agent.respond(ChatRequest(message="system diagnostics"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("System diagnostics nominal", response.message)
        self.assertEqual(response.actions[0].tool, "system.vitals")
        self.assertEqual(response.actions[0].status, "success")

    def test_system_lock_pc_dispatched(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.registry._tools = {"system.lock_pc": Mock()}
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.lock_pc",
            success=True,
            output={"status": "success", "message": "Workstation locked, sir."},
            metadata=ToolExecutionMetadata(duration_ms=5.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        response = agent.respond(ChatRequest(message="lock my pc"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("Workstation locked", response.message)
        self.assertEqual(response.actions[0].tool, "system.lock_pc")
        self.assertEqual(response.actions[0].status, "success")

    def test_chat_agent_handles_protocol_focus_mode(self) -> None:
        from backend.app.tools.models import ToolResult, ToolExecutionMetadata
        tool_executor = Mock()
        tool_executor.registry._tools = {"system.execute_protocol": Mock()}
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.execute_protocol",
            success=True,
            output={
                "protocol": "focus_mode",
                "status": "success",
                "message": "Focus Mode protocol engaged, sir.",
                "executed_steps": [
                    {"tool": "system.window_state", "target": "all_windows", "status": "success", "message": "Minimized clutter", "verified": True},
                    {"tool": "system.open_app", "target": "code", "status": "success", "message": "Primed VS Code", "verified": True},
                ]
            },
            metadata=ToolExecutionMetadata(duration_ms=25.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        response = agent.respond(ChatRequest(message="activate focus mode protocol"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("Focus Mode", response.message)
        self.assertEqual(len(response.actions), 2)
        self.assertEqual(response.actions[0].tool, "system.window_state")
        self.assertEqual(response.actions[1].tool, "system.open_app")

    def test_chat_agent_handles_offline_status_inquiry(self) -> None:
        agent = ChatAgent(self.provider)
        response = agent.respond(ChatRequest(message="are you offline?"))
        self.assertEqual(response.intent, "task_request")
        self.assertIn("Local Offline", response.message)
        self.assertEqual(response.actions[0].tool, "system.vitals")
        self.assertEqual(response.actions[0].status, "success")

    def test_chat_agent_handles_macro_recording_and_playback(self) -> None:
        from backend.app.tools.macro_manager import macro_manager
        from backend.app.tools.models import ToolExecutionMetadata, ToolResult

        macro_manager.cancel_recording()
        tool_executor = Mock()
        tool_executor.registry._tools = {
            "system.macro_record": Mock(),
            "system.macro_play": Mock(),
            "system.macro_list": Mock(),
            "system.macro_delete": Mock(),
        }

        # 1. Start recording
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.macro_record",
            success=True,
            output={
                "status": "recording",
                "message": "Macro recording initiated for 'morning_run', sir.",
                "macro_name": "morning_run",
                "step_count": 0,
            },
            metadata=ToolExecutionMetadata(duration_ms=5.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        resp = agent.respond(ChatRequest(message="start recording macro morning_run"))
        self.assertEqual(resp.intent, "task_request")
        self.assertIn("morning_run", resp.message)
        self.assertEqual(resp.actions[0].tool, "system.macro_record")

        # 2. Stop recording
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.macro_record",
            success=True,
            output={
                "status": "saved",
                "message": "Macro 'morning_run' saved successfully with 1 steps, sir.",
                "macro_name": "morning_run",
                "step_count": 1,
            },
            metadata=ToolExecutionMetadata(duration_ms=5.0),
        )
        resp_stop = agent.respond(ChatRequest(message="stop recording macro"))
        self.assertEqual(resp_stop.intent, "task_request")
        self.assertIn("saved successfully", resp_stop.message)

        # 3. List macros
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.macro_list",
            success=True,
            output={
                "status": "success",
                "message": "Found 1 custom macros: morning_run, sir.",
                "macros": [{"name": "morning_run"}],
            },
            metadata=ToolExecutionMetadata(duration_ms=5.0),
        )
        resp_list = agent.respond(ChatRequest(message="list my macros"))
        self.assertEqual(resp_list.intent, "task_request")
        self.assertIn("Found 1 custom macros", resp_list.message)

        # 4. Play macro
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.macro_play",
            success=True,
            output={
                "status": "success",
                "message": "Macro 'morning_run' completed, sir.",
                "executed_steps": [
                    {"tool": "web.open", "target": "https://news.ycombinator.com", "status": "success", "message": "Opened news", "verified": True}
                ],
            },
            metadata=ToolExecutionMetadata(duration_ms=10.0),
        )
        resp_play = agent.respond(ChatRequest(message="run macro morning_run"))
        self.assertEqual(resp_play.intent, "task_request")
        self.assertEqual(resp_play.actions[0].tool, "web.open")

        # 5. Delete macro
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.macro_delete",
            success=True,
            output={
                "status": "success",
                "message": "Macro 'morning_run' has been deleted, sir.",
            },
            metadata=ToolExecutionMetadata(duration_ms=5.0),
        )
        resp_del = agent.respond(ChatRequest(message="delete macro morning_run"))
        self.assertEqual(resp_del.intent, "task_request")
        self.assertIn("deleted", resp_del.message)

    def test_chat_agent_handles_browser_cdp_commands(self) -> None:
        from backend.app.tools.models import ToolExecutionMetadata, ToolResult

        tool_executor = Mock()
        tool_executor.registry._tools = {
            "browser.cdp_list_tabs": Mock(),
            "browser.cdp_activate_tab": Mock(),
            "browser.cdp_reload_tab": Mock(),
            "browser.cdp_close_tab": Mock(),
            "browser.cdp_launch": Mock(),
        }

        # 1. List tabs
        tool_executor.execute.return_value = ToolResult(
            tool_name="browser.cdp_list_tabs",
            success=True,
            output={"status": "success", "message": "Retrieved 2 active browser tabs via CDP: [GitHub], [YouTube], sir.", "tab_count": 2},
            metadata=ToolExecutionMetadata(duration_ms=5.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)
        resp_list = agent.respond(ChatRequest(message="list browser tabs"))
        self.assertEqual(resp_list.intent, "task_request")
        self.assertEqual(resp_list.actions[0].tool, "browser.cdp_list_tabs")
        self.assertIn("active browser tabs", resp_list.message)

        # 2. Switch tab
        tool_executor.execute.return_value = ToolResult(
            tool_name="browser.cdp_activate_tab",
            success=True,
            output={"status": "success", "message": "Brought browser tab 'GitHub' to the front, sir."},
            metadata=ToolExecutionMetadata(duration_ms=5.0),
        )
        resp_switch = agent.respond(ChatRequest(message="switch to tab github"))
        self.assertEqual(resp_switch.intent, "task_request")
        self.assertEqual(resp_switch.actions[0].tool, "browser.cdp_activate_tab")
        self.assertEqual(resp_switch.actions[0].target, "github")

        # 3. Reload tab
        tool_executor.execute.return_value = ToolResult(
            tool_name="browser.cdp_reload_tab",
            success=True,
            output={"status": "success", "message": "Reloaded active browser tab via CDP, sir."},
            metadata=ToolExecutionMetadata(duration_ms=5.0),
        )
        resp_reload = agent.respond(ChatRequest(message="reload browser tab"))
        self.assertEqual(resp_reload.intent, "task_request")
        self.assertEqual(resp_reload.actions[0].tool, "browser.cdp_reload_tab")

        # 4. Close tab
        tool_executor.execute.return_value = ToolResult(
            tool_name="browser.cdp_close_tab",
            success=True,
            output={"status": "success", "message": "Closed browser tab 'github' via CDP, sir."},
            metadata=ToolExecutionMetadata(duration_ms=5.0),
        )
        resp_close = agent.respond(ChatRequest(message="close browser tab github"))
        self.assertEqual(resp_close.intent, "task_request")
        self.assertEqual(resp_close.actions[0].tool, "browser.cdp_close_tab")

        # 5. Launch debug browser
        tool_executor.execute.return_value = ToolResult(
            tool_name="browser.cdp_launch",
            success=True,
            output={"status": "success", "message": "Launched browser with CDP active on port 9222, sir."},
            metadata=ToolExecutionMetadata(duration_ms=5.0),
        )
        resp_launch = agent.respond(ChatRequest(message="launch debug browser"))
        self.assertEqual(resp_launch.intent, "task_request")
        self.assertEqual(resp_launch.actions[0].tool, "browser.cdp_launch")

    def test_temporal_anchor_in_prompt(self) -> None:
        agent = ChatAgent(self.provider)
        prompt = agent._build_prompt(ChatRequest(message="What is the date today?"))
        self.assertIn("Current Real-Time Context: Today is", prompt)
        self.assertIn("Current user message:", prompt)

    def test_continuous_realtime_grounding_sources_and_memory(self) -> None:
        provider = Mock()
        fake_response = Mock()
        fake_response.content = "Manchester City won 3-1 against Liverpool, sir."
        fake_response.grounding_metadata = {
            "web_search_queries": ["Manchester City score"],
            "sources": [{"title": "BBC Sport", "url": "https://bbc.com/sport"}],
        }
        provider.generate.return_value = fake_response

        memory_service = Mock()
        memory_service.retrieve.return_value = []
        agent = ChatAgent(provider, memory_service=memory_service)

        resp = agent.respond(
            ChatRequest(message="Who won the match?"),
            memory_user_id="user-123",
        )
        self.assertEqual(resp.message, "Manchester City won 3-1 against Liverpool, sir.")
        self.assertEqual(len(resp.sources), 1)
        self.assertEqual(resp.sources[0]["title"], "BBC Sport")
        self.assertEqual(resp.grounding_queries, ["Manchester City score"])
        # Verify continuous memory ingestion
        memory_service.store.assert_called_once()
        self.assertIn("user-123", memory_service.store.call_args[0])

    def test_executive_briefing_intent_routing(self) -> None:
        from backend.app.tools.models import ToolExecutionMetadata, ToolResult

        tool_executor = Mock()
        tool_executor.registry._tools = {
            "system.executive_briefing": Mock(),
        }
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.executive_briefing",
            success=True,
            output={
                "status": "success",
                "summary": "Good morning, sir. Today is Monday. Weather is 20C. Systems nominal.",
                "greeting": "Good morning, sir",
                "date_str": "Monday, November 16, 2026",
                "weather": {"temp_c": 20.0},
                "news": ["World summit"],
                "vitals": {"cpu_percent": 12.0},
            },
            metadata=ToolExecutionMetadata(duration_ms=8.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)

        # 1. Good morning
        resp = agent.respond(ChatRequest(message="Good morning, ATLAS"))
        self.assertEqual(resp.intent, "task_request")
        self.assertEqual(resp.actions[0].tool, "system.executive_briefing")
        self.assertIn("Good morning, sir", resp.message)

        # 2. Executive briefing
        resp_brief = agent.respond(ChatRequest(message="give me my executive briefing"))
        self.assertEqual(resp_brief.intent, "task_request")
        self.assertEqual(resp_brief.actions[0].tool, "system.executive_briefing")

    def test_file_read_resolves_downloads_folder_and_reports_missing_truthfully(self) -> None:
        from pathlib import Path
        from backend.app.tools.models import ToolExecutionMetadata, ToolResult

        tool_executor = Mock()
        tool_executor.registry._tools = {"system.file_read": Mock()}
        tool_executor.execute.side_effect = [
            ToolResult(
                tool_name="system.file_read",
                success=True,
                output={"content": "hello atlas verified"},
                metadata=ToolExecutionMetadata(duration_ms=2.0),
            ),
            ToolResult(
                tool_name="system.file_read",
                success=True,
                output={"content": "File not found: missing.txt"},
                metadata=ToolExecutionMetadata(duration_ms=2.0),
            ),
        ]
        agent = ChatAgent(self.provider, tool_executor=tool_executor)

        ok_resp = agent.respond(ChatRequest(message="read the file notes_benchmark.txt in downloads"))
        called_req = tool_executor.execute.call_args_list[0][0][0]
        self.assertEqual(
            Path(called_req.arguments["path"]),
            Path.home() / "Downloads" / "notes_benchmark.txt",
        )
        self.assertEqual(ok_resp.actions[0].status, "success")
        self.assertTrue(ok_resp.actions[0].verified)
        self.assertIn("hello atlas verified", ok_resp.message)

        missing_resp = agent.respond(ChatRequest(message="read file missing.txt"))
        self.assertEqual(missing_resp.actions[0].status, "failed")
        self.assertFalse(missing_resp.actions[0].verified)
        self.assertIn("unable to read", missing_resp.message.lower())

    def test_natural_language_file_creation_literal_text_and_path_containment(self) -> None:
        from pathlib import Path
        from backend.app.tools.models import ToolExecutionMetadata, ToolResult

        tool_executor = Mock()
        tool_executor.registry._tools = {"system.file_write": Mock()}
        tool_executor.execute.return_value = ToolResult(
            tool_name="system.file_write",
            success=True,
            output={"status": "success", "path": "ok"},
            metadata=ToolExecutionMetadata(duration_ms=2.0),
        )
        agent = ChatAgent(self.provider, tool_executor=tool_executor)

        resp = agent.respond(
            ChatRequest(
                message="create a text file named ../../evil.txt in downloads with the content hello atlas verified"
            )
        )
        self.provider.generate.assert_not_called()
        called_req = tool_executor.execute.call_args[0][0]
        written_path = Path(called_req.arguments["path"]).resolve()
        self.assertTrue(written_path.is_relative_to((Path.home() / "Downloads").resolve()))
        self.assertEqual(written_path.name, "output.txt")
        self.assertEqual(called_req.arguments["content"], "hello atlas verified")
        self.assertEqual(resp.actions[0].tool, "system.file_write")
        self.assertTrue(resp.actions[0].verified)
        self.assertNotIn("Python code", resp.message)
        self.assertNotIn("```python", resp.message)

    def test_sentiment_analysis_uses_dedicated_rubric_without_tool_hijack(self) -> None:
        tool_executor = Mock()
        agent = ChatAgent(self.provider, tool_executor=tool_executor)

        resp = agent.respond(
            ChatRequest(
                message="Analyze the sentiment of this review: 'I tried to open youtube and check my email, great design but terrible battery.'"
            )
        )

        tool_executor.execute.assert_not_called()
        self.provider.generate.assert_called_once()
        provider_req = self.provider.generate.call_args.args[0]
        self.assertFalse(provider_req.enable_grounding)
        self.assertEqual(provider_req.temperature, 0.35)
        self.assertIn("Overall Sentiment", provider_req.system_instruction)
        self.assertIn("sarcasm", provider_req.system_instruction.lower())
        self.assertEqual(resp.intent, "task_request")

    def test_single_word_emotional_message_reaches_llm_instead_of_clarification(self) -> None:
        resp = self.agent.respond(ChatRequest(message="Frustrated"))

        self.assertEqual(resp.intent, "conversation")
        self.assertFalse(resp.requires_clarification)
        self.provider.generate.assert_called_once()

    def test_history_formatted_as_dialogue_turns_in_prompt(self) -> None:
        from backend.app.agent.models import ChatHistoryMessage

        prompt = self.agent._build_prompt(
            ChatRequest(
                message="Does that sound sarcastic?",
                history=[
                    ChatHistoryMessage(role="user", content="My coworker said 'great job breaking prod'."),
                    ChatHistoryMessage(role="assistant", content="That sounds tense."),
                ],
            )
        )
        self.assertIn("User: My coworker said 'great job breaking prod'.", prompt)
        self.assertIn("Assistant: That sounds tense.", prompt)
        self.assertIn("Current user message:\nDoes that sound sarcastic?", prompt)


if __name__ == "__main__":
    unittest.main()
