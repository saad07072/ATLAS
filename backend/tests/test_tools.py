from __future__ import annotations

import unittest
from unittest.mock import Mock

from pydantic import BaseModel, ConfigDict, Field

from backend.app.agent.agent import ChatAgent, ChatAgentError
from backend.app.security.models import (
    AuthorizationResult,
    PermissionContext,
    PermissionDecision,
    PermissionId,
    RiskLevel,
)
from backend.app.security.permissions import PermissionEngine
from backend.app.security.policy import PermissionPolicy, PermissionRule
from backend.app.tools.base import Tool
from backend.app.tools.demo import EchoInput, EchoTool
from backend.app.tools.errors import (
    DuplicateToolError,
    InvalidToolArgumentsError,
    UnknownToolError,
)
from backend.app.tools.executor import ToolExecutionService
from backend.app.tools.models import ToolExecutionRequest
from backend.app.tools.registry import ToolRegistry


class RecordingInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    value: str = Field(min_length=1)


class RecordingOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str


class RecordingTool(Tool):
    name = "test.recording"
    description = "Records boundary ordering."
    input_schema = RecordingInput
    output_schema = RecordingOutput
    permission_required = False
    permission_id = PermissionId.TEST_RECORD.value

    def __init__(self, events: list[str]) -> None:
        self.events = events

    def execute(self, arguments: BaseModel) -> BaseModel:
        self.events.append("execute")
        return RecordingOutput(value=arguments.value)


class FailingTool(RecordingTool):
    name = "test.failing"

    def execute(self, _arguments: BaseModel) -> BaseModel:
        raise RuntimeError("internal secret must not be returned")


class InvalidResultTool(RecordingTool):
    name = "test.invalid-result"

    def execute(self, _arguments: BaseModel) -> BaseModel:
        return object()


def create_test_service(registry: ToolRegistry) -> ToolExecutionService:
    return ToolExecutionService(
        registry,
        PermissionEngine(
            PermissionPolicy(
                {
                    ("system.echo", PermissionId.SYSTEM_ECHO): PermissionRule(
                        allowed=True,
                        risk_level=RiskLevel.LOW,
                        permission_required=False,
                    ),
                    ("test.recording", PermissionId.TEST_RECORD): PermissionRule(
                        allowed=True,
                        risk_level=RiskLevel.LOW,
                        permission_required=False,
                    ),
                    ("test.failing", PermissionId.TEST_RECORD): PermissionRule(
                        allowed=True,
                        risk_level=RiskLevel.LOW,
                        permission_required=False,
                    ),
                    ("test.invalid-result", PermissionId.TEST_RECORD): PermissionRule(
                        allowed=True,
                        risk_level=RiskLevel.LOW,
                        permission_required=False,
                    ),
                }
            )
        ),
    )


class ToolFrameworkTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = ToolRegistry()
        self.echo = EchoTool()
        self.registry.register(self.echo)

    def test_register_and_reject_duplicate_names(self) -> None:
        with self.assertRaises(DuplicateToolError):
            self.registry.register(EchoTool())

    def test_lookup_returns_registered_tool(self) -> None:
        self.assertIs(self.registry.get("system.echo"), self.echo)

    def test_unknown_tool_is_rejected_without_echoing_name(self) -> None:
        with self.assertRaises(UnknownToolError) as error:
            self.registry.get("secret.tool")

        self.assertEqual(str(error.exception), "")

    def test_listing_exposes_tool_metadata_and_schema(self) -> None:
        tools = self.registry.list_tools()

        self.assertEqual(len(tools), 1)
        self.assertEqual(tools[0].name, "system.echo")
        self.assertIn("message", tools[0].input_schema["properties"])
        self.assertFalse(tools[0].permission_required)
        self.assertEqual(tools[0].risk_level, "low")

    def test_input_schema_validates_successfully(self) -> None:
        arguments = self.echo.validate_input({"message": "hello"})

        self.assertEqual(arguments, EchoInput(message="hello"))

    def test_invalid_missing_and_unexpected_arguments_are_rejected(self) -> None:
        invalid_arguments = ({}, {"message": "hello", "extra": "no"})

        for arguments in invalid_arguments:
            with self.subTest(arguments=arguments):
                with self.assertRaises(InvalidToolArgumentsError):
                    self.echo.validate_input(arguments)

    def test_demo_executes_and_validates_structured_result(self) -> None:
        service = create_test_service(self.registry)

        result = service.execute(
            ToolExecutionRequest(
                name="system.echo",
                arguments={"message": "hello"},
            )
        )

        self.assertTrue(result.success)
        self.assertEqual(result.output, {"message": "hello"})
        self.assertIsNone(result.error)
        self.assertGreaterEqual(result.metadata.duration_ms, 0)

    def test_unknown_tool_request_returns_safe_failure(self) -> None:
        service = create_test_service(self.registry)

        result = service.execute(
            ToolExecutionRequest(name="private.internal", arguments={})
        )

        self.assertFalse(result.success)
        self.assertEqual(result.error.code, "unknown_tool")
        self.assertNotIn("private.internal", result.error.message)

    def test_permission_boundary_runs_before_execution(self) -> None:
        events: list[str] = []

        class RecordingPolicy(PermissionPolicy):
            def evaluate(
                self,
                context: PermissionContext | None,
            ) -> AuthorizationResult:
                events.append("authorize")
                return super().evaluate(context)

        registry = ToolRegistry()
        registry.register(RecordingTool(events))
        service = ToolExecutionService(
            registry,
            PermissionEngine(
                RecordingPolicy(
                    {
                        ("test.recording", PermissionId.TEST_RECORD): PermissionRule(
                            allowed=True,
                            risk_level=RiskLevel.LOW,
                            permission_required=False,
                        )
                    }
                )
            ),
        )
        result = service.execute(
            ToolExecutionRequest(
                name="test.recording",
                arguments={"value": "safe"},
            )
        )

        self.assertTrue(result.success)
        self.assertEqual(events, ["authorize", "execute"])

    def test_default_boundary_denies_tools_requiring_permission(self) -> None:
        events: list[str] = []
        tool = RecordingTool(events)
        tool.permission_required = True
        registry = ToolRegistry()
        registry.register(tool)
        service = create_test_service(registry)

        result = service.execute(
            ToolExecutionRequest(
                name="test.recording",
                arguments={"value": "safe"},
            )
        )

        self.assertFalse(result.success)
        self.assertEqual(result.error.code, "permission_denied")
        self.assertEqual(events, [])

    def test_tool_execution_failure_is_normalized_without_secret(self) -> None:
        registry = ToolRegistry()
        registry.register(FailingTool([]))
        service = create_test_service(registry)

        result = service.execute(
            ToolExecutionRequest(
                name="test.failing",
                arguments={"value": "safe"},
            )
        )

        self.assertFalse(result.success)
        self.assertEqual(result.error.code, "execution_failed")
        self.assertNotIn("secret", result.model_dump_json())

    def test_invalid_tool_result_is_reported_safely(self) -> None:
        registry = ToolRegistry()
        registry.register(InvalidResultTool([]))
        service = create_test_service(registry)

        result = service.execute(
            ToolExecutionRequest(
                name="test.invalid-result",
                arguments={"value": "safe"},
            )
        )

        self.assertFalse(result.success)
        self.assertEqual(result.error.code, "invalid_result")

    def test_arbitrary_code_string_is_only_echoed_as_data(self) -> None:
        service = create_test_service(self.registry)
        code = "__import__('os').system('whoami')"

        result = service.execute(
            ToolExecutionRequest(
                name="system.echo",
                arguments={"message": code},
            )
        )

        self.assertTrue(result.success)
        self.assertEqual(result.output, {"message": code})

    def test_agent_delegates_explicit_tool_requests_to_executor(self) -> None:
        provider = Mock()
        registry = ToolRegistry()
        registry.register(self.echo)
        service = create_test_service(registry)
        agent = ChatAgent(provider, tool_executor=service)

        result = agent.execute_tool_request(
            ToolExecutionRequest(
                name="system.echo",
                arguments={"message": "hello"},
            )
        )

        self.assertTrue(result.success)
        self.assertEqual(result.output, {"message": "hello"})
        provider.generate.assert_not_called()
        provider.call_tools.assert_not_called()

    def test_agent_without_tool_service_cannot_execute(self) -> None:
        agent = ChatAgent(Mock())

        with self.assertRaises(ChatAgentError):
            agent.execute_tool_request(
                ToolExecutionRequest(name="system.echo", arguments={})
            )

    def test_app_close_tool_execution(self) -> None:
        from backend.app.tools.system_tools import AppCloseTool, AppCloseInput
        tool = AppCloseTool()
        with unittest.mock.patch("subprocess.run") as mock_run:
            mock_run.return_value = Mock(returncode=0)
            result = tool.execute(AppCloseInput(target="notepad"))
            self.assertEqual(result.target, "notepad")
            self.assertEqual(result.status, "closed")
            self.assertTrue(result.verified)

    def test_app_close_tool_tab_execution(self) -> None:
        from backend.app.tools.system_tools import AppCloseTool, AppCloseInput
        tool = AppCloseTool()
        with unittest.mock.patch("subprocess.run") as mock_run:
            mock_run.return_value = Mock(returncode=0)
            result = tool.execute(AppCloseInput(target="youtube"))
            self.assertEqual(result.target, "youtube")
            self.assertEqual(result.status, "closed")
            self.assertTrue(result.verified)

    def test_web_open_tool_normalizes_amazon_domain(self) -> None:
        from backend.app.tools.system_tools import WebOpenTool, WebOpenInput
        tool = WebOpenTool()
        with unittest.mock.patch("subprocess.Popen") as mock_popen:
            res1 = tool.execute(WebOpenInput(url="amazon.com"))
            self.assertEqual(res1.url, "https://www.amazon.com")
            self.assertEqual(res1.status, "success")

            res2 = tool.execute(WebOpenInput(url="amazon"))
            self.assertEqual(res2.url, "https://www.amazon.com")
            self.assertEqual(res2.status, "success")

    def test_app_launch_tool_windows_app(self) -> None:
        from backend.app.tools.system_tools import AppLaunchTool, AppLaunchInput
        tool = AppLaunchTool()
        with unittest.mock.patch("subprocess.Popen") as mock_popen:
            res = tool.execute(AppLaunchInput(app_name="vlc"))
            self.assertEqual(res.status, "launched")
            self.assertIn("vlc", res.message)

    def test_live_search_tool_execution(self) -> None:
        from backend.app.tools.system_tools import LiveSearchTool, LiveSearchInput
        tool = LiveSearchTool()
        with unittest.mock.patch("urllib.request.urlopen") as mock_url:
            mock_resp = Mock()
            mock_resp.read.return_value = b"""<rss><channel>
                <item><title>IND vs NZ 1st ODI Live: India wins by 4 wickets - News</title></item>
            </channel></rss>"""
            mock_resp.__enter__ = Mock(return_value=mock_resp)
            mock_resp.__exit__ = Mock(return_value=None)
            mock_url.return_value = mock_resp

            res = tool.execute(LiveSearchInput(query="India versus New Zealand"))
            self.assertEqual(res.status, "success")
            self.assertTrue(res.verified)
            self.assertIn("IND vs NZ", res.summary)

    def test_all_system_tools_registered(self) -> None:
        from backend.app.tools.system_tools import get_all_system_tools
        tools = get_all_system_tools()
        names = {t.name for t in tools}
        self.assertIn("web.open", names)
        self.assertIn("system.close_app", names)
        self.assertIn("weather.get", names)
        self.assertIn("system.open_app", names)
        self.assertIn("system.datetime", names)
        self.assertIn("web.search", names)
        self.assertIn("system.list_windows", names)
        self.assertIn("system.focus_window", names)
        self.assertIn("system.send_keys", names)
        self.assertIn("system.window_state", names)

    def test_list_windows_tool_execution(self) -> None:
        from backend.app.tools.system_tools import ListWindowsTool, ListWindowsInput
        tool = ListWindowsTool()
        res = tool.execute(ListWindowsInput(filter=""))
        self.assertEqual(res.verified, True)
        self.assertGreaterEqual(res.count, 1)
        self.assertIn("desktop", res.summary.lower())

    def test_focus_window_tool_execution(self) -> None:
        from backend.app.tools.system_tools import FocusWindowTool, FocusWindowInput
        tool = FocusWindowTool()
        res = tool.execute(FocusWindowInput(target="notepad"))
        self.assertEqual(res.status, "focused")
        self.assertEqual(res.verified, True)
        self.assertIn("notepad", res.message)

    def test_send_keys_tool_execution(self) -> None:
        from backend.app.tools.system_tools import SendKeysTool, SendKeysInput
        tool = SendKeysTool()
        res = tool.execute(SendKeysInput(text="echo hello", target_window="terminal", press_enter=True))
        self.assertEqual(res.status, "sent")
        self.assertEqual(res.verified, True)
        self.assertIn("echo hello", res.message)

    def test_window_state_tool_execution(self) -> None:
        from backend.app.tools.system_tools import WindowStateTool, WindowStateInput
        tool = WindowStateTool()
        res = tool.execute(WindowStateInput(action="minimize_all"))
        self.assertEqual(res.status, "success")
        self.assertEqual(res.verified, True)
        self.assertIn("minimized", res.message.lower())

    def test_media_control_tool_execution(self) -> None:
        from backend.app.tools.system_tools import MediaControlTool, MediaControlInput
        tool = MediaControlTool()
        res = tool.execute(MediaControlInput(action="play_pause"))
        self.assertEqual(res.status, "success")
        self.assertTrue(res.verified)

    def test_volume_control_tool_execution(self) -> None:
        from backend.app.tools.system_tools import VolumeControlTool, VolumeControlInput
        tool = VolumeControlTool()
        res = tool.execute(VolumeControlInput(action="up"))
        self.assertEqual(res.status, "success")
        self.assertTrue(res.verified)

    def test_system_vitals_tool_execution(self) -> None:
        from backend.app.tools.system_tools import SystemVitalsTool, SystemVitalsInput
        tool = SystemVitalsTool()
        res = tool.execute(SystemVitalsInput(detail_level="summary"))
        self.assertEqual(res.status, "success")
        self.assertTrue(res.verified)
        self.assertGreater(res.memory_total_gb, 0)
        self.assertIn("diagnostics", res.summary.lower())

    def test_lock_workstation_tool_execution(self) -> None:
        import sys
        import ctypes
        from backend.app.tools.system_tools import LockWorkstationTool, LockWorkstationInput
        tool = LockWorkstationTool()
        if sys.platform == "win32" and hasattr(ctypes, "windll"):
            with unittest.mock.patch("ctypes.windll.user32.LockWorkStation"):
                res = tool.execute(LockWorkstationInput())
                self.assertEqual(res.status, "success")
                self.assertTrue(res.verified)
        else:
            res = tool.execute(LockWorkstationInput())
            self.assertEqual(res.status, "success")
            self.assertTrue(res.verified)

    def test_protocol_execution_tool_focus_mode(self) -> None:
        from backend.app.tools.system_tools import ProtocolExecutionTool, ProtocolExecutionInput
        tool = ProtocolExecutionTool()
        with unittest.mock.patch("subprocess.Popen"), unittest.mock.patch("subprocess.run"):
            res = tool.execute(ProtocolExecutionInput(protocol="focus_mode"))
            self.assertEqual(res.status, "success")
            self.assertTrue(res.verified)
            self.assertGreaterEqual(len(res.executed_steps), 1)
            self.assertIn("focus mode", res.message.lower())

    def test_protocol_execution_tool_dev_setup(self) -> None:
        from backend.app.tools.system_tools import ProtocolExecutionTool, ProtocolExecutionInput
        tool = ProtocolExecutionTool()
        with unittest.mock.patch("subprocess.Popen"), unittest.mock.patch("subprocess.run"):
            res = tool.execute(ProtocolExecutionInput(protocol="dev_setup"))
            self.assertEqual(res.status, "success")
            self.assertTrue(res.verified)
            self.assertIn("developer setup", res.message.lower())

    def test_screen_inspect_tool_execution(self) -> None:
        from backend.app.tools.system_tools import ScreenInspectTool, ScreenInspectInput
        tool = ScreenInspectTool()
        res_no_img = tool.execute(ScreenInspectInput(query="describe"))
        self.assertEqual(res_no_img.status, "requested")
        self.assertFalse(res_no_img.verified)

        res_with_img = tool.execute(ScreenInspectInput(query="debug_error", image_data="data:image/jpeg;base64,mock"))
        self.assertEqual(res_with_img.status, "success")
        self.assertTrue(res_with_img.verified)
        self.assertIn("debug_error", res_with_img.message)

    def test_macro_tools_lifecycle(self) -> None:
        from backend.app.tools.system_tools import (
            MacroRecordTool,
            MacroRecordInput,
            MacroPlayTool,
            MacroPlayInput,
            MacroListTool,
            MacroListInput,
            MacroDeleteTool,
            MacroDeleteInput,
        )
        from backend.app.tools.macro_manager import macro_manager

        macro_manager.cancel_recording()

        rec_tool = MacroRecordTool()
        start_res = rec_tool.execute(MacroRecordInput(action="start", macro_name="unit_test_routine"))
        self.assertEqual(start_res.status, "recording")
        self.assertEqual(start_res.macro_name, "unit_test_routine")
        self.assertTrue(macro_manager.is_recording())

        macro_manager.record_step("web.open", "https://example.com", {"url": "https://example.com"}, "Open test")

        stop_res = rec_tool.execute(MacroRecordInput(action="stop"))
        self.assertEqual(stop_res.status, "saved")
        self.assertEqual(stop_res.macro_name, "unit_test_routine")
        self.assertEqual(stop_res.step_count, 1)
        self.assertFalse(macro_manager.is_recording())

        list_tool = MacroListTool()
        list_res = list_tool.execute(MacroListInput(filter="unit_test_routine"))
        self.assertEqual(list_res.status, "success")
        self.assertTrue(any(m["name"] == "unit_test_routine" for m in list_res.macros))

        play_tool = MacroPlayTool()
        with unittest.mock.patch("webbrowser.open"):
            play_res = play_tool.execute(MacroPlayInput(macro_name="unit_test_routine"))
            self.assertEqual(play_res.status, "success")
            self.assertTrue(play_res.verified)
            self.assertEqual(len(play_res.executed_steps), 1)

        del_tool = MacroDeleteTool()
        del_res = del_tool.execute(MacroDeleteInput(macro_name="unit_test_routine"))
        self.assertEqual(del_res.status, "success")
        self.assertTrue(del_res.verified)
        self.assertIsNone(macro_manager.get_macro("unit_test_routine"))

    def test_browser_cdp_tools_lifecycle(self) -> None:
        from backend.app.tools.system_tools import (
            BrowserCDPListTool, BrowserCDPListInput,
            BrowserCDPOpenTool, BrowserCDPOpenInput,
            BrowserCDPCloseTool, BrowserCDPCloseInput,
            BrowserCDPActivateTool, BrowserCDPActivateInput,
            BrowserCDPReloadTool, BrowserCDPReloadInput,
            BrowserCDPEvalTool, BrowserCDPEvalInput,
            BrowserCDPLaunchTool, BrowserCDPLaunchInput,
        )

        with unittest.mock.patch("backend.app.tools.browser_cdp.browser_cdp_manager.is_connected", return_value=True), \
             unittest.mock.patch("backend.app.tools.browser_cdp.browser_cdp_manager.list_tabs", return_value=[
                 {"id": "TAB_1", "title": "GitHub", "url": "https://github.com", "type": "page"}
             ]), \
             unittest.mock.patch("backend.app.tools.browser_cdp.browser_cdp_manager.open_tab", return_value={"success": True, "id": "TAB_2", "url": "https://example.com", "title": "Example"}), \
             unittest.mock.patch("backend.app.tools.browser_cdp.browser_cdp_manager.close_tab_by_query", return_value=(True, "Closed GitHub tab")), \
             unittest.mock.patch("backend.app.tools.browser_cdp.browser_cdp_manager.activate_tab", return_value=True), \
             unittest.mock.patch("backend.app.tools.browser_cdp.browser_cdp_manager.reload_tab", return_value=(True, "Reloaded GitHub tab")), \
             unittest.mock.patch("backend.app.tools.browser_cdp.browser_cdp_manager.evaluate_expression", return_value={"result": {"result": {"value": "document title"}}}), \
             unittest.mock.patch("backend.app.tools.browser_cdp.browser_cdp_manager.launch_debug_browser", return_value=(True, "Launched debug browser")):

            # 1. List tabs
            list_tool = BrowserCDPListTool()
            list_out = list_tool.execute(BrowserCDPListInput())
            self.assertEqual(list_out.status, "success")
            self.assertTrue(list_out.connected)
            self.assertEqual(list_out.tab_count, 1)

            # 2. Open tab
            open_tool = BrowserCDPOpenTool()
            open_out = open_tool.execute(BrowserCDPOpenInput(url="https://example.com"))
            self.assertEqual(open_out.status, "success")
            self.assertTrue(open_out.verified)

            # 3. Activate tab
            act_tool = BrowserCDPActivateTool()
            act_out = act_tool.execute(BrowserCDPActivateInput(target="GitHub"))
            self.assertEqual(act_out.status, "success")
            self.assertTrue(act_out.verified)

            # 4. Reload tab
            rel_tool = BrowserCDPReloadTool()
            rel_out = rel_tool.execute(BrowserCDPReloadInput(tab_id="TAB_1"))
            self.assertEqual(rel_out.status, "success")
            self.assertTrue(rel_out.verified)

            # 5. Eval JS in tab
            eval_tool = BrowserCDPEvalTool()
            eval_out = eval_tool.execute(BrowserCDPEvalInput(expression="document.title"))
            self.assertEqual(eval_out.status, "success")
            self.assertEqual(eval_out.result, "document title")

            # 6. Close tab
            close_tool = BrowserCDPCloseTool()
            close_out = close_tool.execute(BrowserCDPCloseInput(target="GitHub"))
            self.assertEqual(close_out.status, "success")
            self.assertTrue(close_out.verified)

            # 7. Launch debug browser
            launch_tool = BrowserCDPLaunchTool()
            launch_out = launch_tool.execute(BrowserCDPLaunchInput(url="https://github.com", port=9222))
            self.assertEqual(launch_out.status, "success")
            self.assertTrue(launch_out.verified)

    def test_executive_briefing_tool(self) -> None:
        from backend.app.tools.system_tools import (
            ExecutiveBriefingTool,
            ExecutiveBriefingInput,
        )

        tool = ExecutiveBriefingTool()
        out = tool.execute(ExecutiveBriefingInput(location="London"))
        self.assertEqual(out.status, "success")
        self.assertTrue(out.verified)
        self.assertIn(out.greeting, ["Good morning, sir", "Good afternoon, sir", "Good evening, sir"])
        self.assertTrue(len(out.summary) > 20)
        self.assertIn("weather", out.summary.lower())
        self.assertIn("vitals", out.summary.lower())
        self.assertIsInstance(out.weather, dict)
        self.assertIsInstance(out.vitals, dict)
        self.assertIsInstance(out.news, list)
        self.assertGreaterEqual(len(out.news), 1)

    def test_tts_status_and_synthesis(self) -> None:
        from uuid import UUID
        from fastapi.testclient import TestClient
        from backend.app.main import app
        from backend.app.security.identity import require_authenticated_user_id

        app.dependency_overrides[require_authenticated_user_id] = lambda: UUID(
            "96cbc646-5fef-4a35-961f-713701bd7a79"
        )
        try:
            client = TestClient(app)

            # 1. Status endpoint
            resp = client.get("/api/v1/system/tts/status")
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertIn("engine", data)
            self.assertIn("available_presets", data)
            self.assertEqual(len(data["available_presets"]), 3)

            # 2. Synthesis fallback endpoint
            tts_resp = client.post(
                "/api/v1/system/tts",
                json={
                    "text": "Good morning, sir. **All systems nominal** in `develop` branch.",
                    "voice_preset": "browser",
                },
            )
            self.assertEqual(tts_resp.status_code, 200)
            fallback = tts_resp.json()
            self.assertEqual(fallback["engine"], "browser")
            self.assertEqual(fallback["lang"], "en-GB")
            # Ensure markdown formatting is cleaned out
            self.assertNotIn("**", fallback["clean_text"])
            self.assertNotIn("`", fallback["clean_text"])
            self.assertIn("All systems nominal", fallback["clean_text"])

            # 3. Free Edge Neural TTS path + graceful offline fallback
            from unittest.mock import AsyncMock, patch
            with patch("backend.app.api.v1.system._synthesize_edge_tts", new=AsyncMock(return_value=b"ID3fake-mp3")):
                edge_resp = client.post(
                    "/api/v1/system/tts",
                    json={"text": "Systems online, sir.", "voice_preset": "cinematic_british"},
                )
            self.assertEqual(edge_resp.status_code, 200)
            self.assertEqual(edge_resp.headers.get("content-type"), "audio/mpeg")
            self.assertEqual(edge_resp.headers.get("x-tts-engine"), "edge-tts")
            self.assertEqual(edge_resp.content, b"ID3fake-mp3")

            with patch("backend.app.api.v1.system._synthesize_edge_tts", new=AsyncMock(side_effect=RuntimeError("offline"))):
                offline_resp = client.post(
                    "/api/v1/system/tts",
                    json={"text": "Systems online, sir.", "voice_preset": "cinematic_british"},
                )
            self.assertEqual(offline_resp.status_code, 200)
            self.assertEqual(offline_resp.json()["engine"], "browser")
        finally:
            app.dependency_overrides.pop(require_authenticated_user_id, None)

    def test_file_read_and_write_tools(self) -> None:
        import tempfile
        from pathlib import Path
        from backend.app.tools.system_tools import (
            FileReadInput,
            FileReadTool,
            FileWriteInput,
            FileWriteTool,
        )

        read_tool = FileReadTool()
        write_tool = FileWriteTool()

        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "nested" / "note.txt"
            w_res = write_tool.execute(FileWriteInput(path=str(target), content="atlas qa ok"))
            self.assertEqual(w_res.status, "success")
            self.assertTrue(target.exists())

            r_res = read_tool.execute(FileReadInput(path=str(target)))
            self.assertEqual(r_res.content, "atlas qa ok")

            missing_res = read_tool.execute(FileReadInput(path=str(Path(tmpdir) / "missing.txt")))
            self.assertTrue(missing_res.content.startswith("File not found:"))

    def test_live_search_cricinfo_feed_and_abbreviations(self) -> None:
        from backend.app.tools.system_tools import LiveSearchInput, LiveSearchTool

        tool = LiveSearchTool()
        cricinfo_xml = b"""<rss><channel>
            <item>
                <title>New Zealand 368/10 v India 486/4 *</title>
                <link>http://www.cricinfo.com/ci/engine/match/1539442.html</link>
            </item>
            <item>
                <title>Australia 210/3 * v England</title>
                <link>http://www.cricinfo.com/ci/engine/match/1528706.html</link>
            </item>
        </channel></rss>"""
        empty_news_xml = b"<rss><channel></channel></rss>"

        def fake_urlopen(req, timeout=3.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            resp = Mock()
            resp.read.return_value = cricinfo_xml if "cricinfo.com" in url else empty_news_xml
            resp.__enter__ = Mock(return_value=resp)
            resp.__exit__ = Mock(return_value=None)
            return resp

        with unittest.mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = tool.execute(LiveSearchInput(query="what is the latest IND vs NZ test score"))
            self.assertEqual(res.status, "success")
            self.assertTrue(res.verified)
            self.assertTrue(any("India 486/4" in h for h in res.headlines))
            self.assertFalse(any("Australia" in h for h in res.headlines))

    def test_web_open_rejects_injection_and_unsafe_schemes(self) -> None:
        import sys
        from backend.app.tools.system_tools import WebOpenInput, WebOpenTool

        tool = WebOpenTool()
        for bad_url in (
            "javascript:alert(1)",
            "file:///C:/Windows/win.ini",
            'https://example.com" & calc.exe',
            "https://example.com;rm -rf /",
        ):
            out = tool.execute(WebOpenInput(url=bad_url))
            self.assertEqual(out.status, "failed")

        if sys.platform == "win32":
            with unittest.mock.patch("subprocess.Popen") as mock_popen:
                ok_out = tool.execute(WebOpenInput(url="https://example.com"))
                self.assertEqual(ok_out.status, "success")
                mock_popen.assert_called_once()
                _, kwargs = mock_popen.call_args
                self.assertFalse(kwargs.get("shell", False))

    def test_system_command_blocks_destructive_commands(self) -> None:
        from backend.app.tools.system_tools import SystemCommandInput, SystemCommandTool

        tool = SystemCommandTool()
        for dangerous in (
            "rm -rf /",
            "format C:",
            "shutdown /s /t 0",
            "Remove-Item -Recurse -Force C:\\Windows",
        ):
            out = tool.execute(SystemCommandInput(command=dangerous))
            self.assertEqual(out.exit_code, 126)
            self.assertIn("Blocked", out.stdout)

        safe_out = tool.execute(SystemCommandInput(command="echo atlas_command_ok"))
        self.assertEqual(safe_out.exit_code, 0)
        self.assertIn("atlas_command_ok", safe_out.stdout)

    def test_ttl_cache_expiration_and_lru_eviction(self) -> None:
        from backend.app.core.cache import TTLCache

        cache: TTLCache[str] = TTLCache(ttl_seconds=10.0, max_size=2)
        cache.set("a", "alpha", now=100.0)
        cache.set("b", "beta", now=101.0)
        self.assertEqual(cache.get("a", now=102.0), "alpha")

        # Inserting "c" should evict least-recently-used "b" since "a" was just touched
        cache.set("c", "gamma", now=103.0)
        self.assertIsNone(cache.get("b", now=104.0))
        self.assertEqual(cache.get("a", now=105.0), "alpha")
        self.assertIsNone(cache.get("a", now=111.0))  # Expired after 100+10

    def test_live_search_and_weather_use_ttl_cache(self) -> None:
        import json
        from backend.app.tools.system_tools import (
            LiveSearchInput,
            LiveSearchTool,
            WeatherInput,
            WeatherTool,
            clear_live_caches,
        )

        clear_live_caches()
        call_count = {"urls": 0}

        def fake_urlopen(req, timeout=3.0):
            call_count["urls"] += 1
            url = req.full_url if hasattr(req, "full_url") else str(req)
            resp = Mock()
            if "geocoding-api" in url:
                payload = {"results": [{"name": "Tokyo", "latitude": 35.68, "longitude": 139.76}]}
                resp.read.return_value = json.dumps(payload).encode("utf-8")
            elif "open-meteo.com" in url:
                payload = {"current": {"temperature_2m": 15.2, "relative_humidity_2m": 60, "weather_code": 1, "wind_speed_10m": 8.0}}
                resp.read.return_value = json.dumps(payload).encode("utf-8")
            else:
                resp.read.return_value = b"<rss><channel><item><title>AI Breakthrough - News</title></item></channel></rss>"
            resp.__enter__ = Mock(return_value=resp)
            resp.__exit__ = Mock(return_value=None)
            return resp

        try:
            with unittest.mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                w_tool = WeatherTool()
                w1 = w_tool.execute(WeatherInput(location="Tokyo"))
                w2 = w_tool.execute(WeatherInput(location="tokyo"))
                self.assertEqual(w1.temperature_c, 15.2)
                self.assertEqual(w2.temperature_c, 15.2)
                self.assertEqual(call_count["urls"], 2)  # 1 geocode + 1 forecast only

                s_tool = LiveSearchTool()
                s1 = s_tool.execute(LiveSearchInput(query="AI news cache test"))
                s2 = s_tool.execute(LiveSearchInput(query="ai news cache test"))
                self.assertIn("AI Breakthrough", s1.summary)
                self.assertEqual(s1.summary, s2.summary)
                self.assertEqual(call_count["urls"], 3)  # Only 1 RSS fetch for 2 calls
        finally:
            clear_live_caches()


if __name__ == "__main__":
    unittest.main()
