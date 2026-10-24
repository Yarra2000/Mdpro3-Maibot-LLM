"""Exercise the installed SDK and NapCat upload chain without delivering messages."""

import ast
import asyncio
import base64
from collections.abc import Mapping
import logging
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from test_deck_file_send import deck_host


def test_deck_file_sdk_components_expose_only_deck_selector(deck_host):
    plugin, _ctx = deck_host
    components = {entry["name"]: entry for entry in plugin.get_components()}
    tool = components["ygo_deck_send"]
    assert tool["type"] == "TOOL"
    assert tool["metadata"]["handler_name"] == "tool_send_deck"
    assert tool["metadata"]["visibility"] == "visible"
    assert tool["metadata"]["chat_scope"] == "all"
    parameters = tool["metadata"]["parameters"]
    assert [parameter["name"] for parameter in parameters] == ["deck"]
    assert parameters[0]["required"] is True
    assert parameters[0]["param_type"] == "string"
    assert not tool["metadata"]["parameters_raw"]
    command = components["ygo_cmd_deck_send"]
    assert command["type"] == "COMMAND"
    assert command["metadata"]["handler_name"] == "cmd_send_deck"
    for name, hook in (
        ("ygo_deck_file_planner_context", "maisaka.planner.before_request"),
        ("ygo_deck_file_reply_context", "maisaka.replyer.before_request"),
    ):
        assert components[name]["type"] == "HOOK_HANDLER"
        assert components[name]["metadata"]["hook"] == hook
        assert components[name]["metadata"]["enabled"] is True


@pytest.fixture
def native_file_api():
    root = Path(os.environ.get("MAIBOT_HOST_ROOT", "/MaiMBot"))
    adapter = root / "plugins/MaiBot-Napcat-Adapter"
    if not (adapter / "apis/file.py").is_file():
        pytest.skip("Native file upload contract is checked in the production image")

    from maibot_sdk.capabilities.api import APICapability

    # Importing the adapter starts runtime components. Extract only the installed
    # pure API methods; all normalization and response handling remain unchanged.
    namespace = {"Mapping": Mapping, "asyncio": asyncio}

    def load_methods(relative, name, methods, bases=()):
        source = adapter / relative
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == name)
        selected = [n for n in node.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in methods]
        assert {n.name for n in selected} == set(methods)
        # Preserve staticmethod/classmethod binding, but omit SDK registration.
        for method in selected:
            method.decorator_list = [d for d in method.decorator_list
                                     if isinstance(d, ast.Name) and d.id in {"staticmethod", "classmethod"}]
        for index, base in enumerate(bases):
            namespace[f"_NativeBase{index}"] = base
        node.bases = [ast.Name(id=f"_NativeBase{i}", ctx=ast.Load()) for i in range(len(bases))]
        node.decorator_list = []
        node.body = selected
        module = ast.Module(body=[ast.ImportFrom(module="__future__",
                            names=[ast.alias(name="annotations")], level=0), node], type_ignores=[])
        exec(compile(ast.fix_missing_locations(module), str(source), "exec"), namespace)
        return namespace[name]

    support = load_methods("apis/support.py", "NapCatApiSupportMixin", {
        "_normalize_non_empty_string", "_normalize_params", "_require_action_service", "_call_napcat_action",
    })
    api_type = load_methods("apis/file.py", "NapCatFileApiMixin", {
        "api_action_upload_group_file", "api_action_upload_private_file",
    }, (support,))
    service_type = load_methods("services/action_service.py", "NapCatActionService", {"call_action"})
    state = SimpleNamespace(calls=[], sdk_calls=[], host_results=[],
                            response={"status": "ok", "retcode": 0, "data": {}})

    async def capture(action_name, params):
        state.calls.append((action_name, dict(params)))
        return dict(state.response)

    service = service_type()
    service._transport = SimpleNamespace(call_action=capture)
    endpoint = api_type()
    endpoint._action_service = service
    # The real availability check runs, using our already initialized service.
    # Initializing the production transport itself would open a QQ connection.
    endpoint._ensure_runtime_components = lambda: None

    handlers = {
        "adapter.napcat.file.upload_group_file": endpoint.api_action_upload_group_file,
        "adapter.napcat.file.upload_private_file": endpoint.api_action_upload_private_file,
    }

    # The Host wraps successful adapter results in {success: True, result: ...}.
    # SDK APICapability returns that wrapper unchanged. Exercise the actual Host
    # method as well, so a raw NapCat mock cannot hide a broken unwrap boundary.
    source = root / "src/plugin_runtime/capabilities/components.py"
    tree = ast.parse(source.read_text(encoding="utf-8-sig"))
    method = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.AsyncFunctionDef) and n.name == "_cap_api_call")
    method.decorator_list = []
    timeout_import = next(n for n in tree.body if isinstance(n, ast.ImportFrom)
                          and any(alias.name == "resolve_component_rpc_timeout_ms" for alias in n.names))
    host_namespace = {"logger": logging.getLogger("native-deck-file-host-test"),
                      "__package__": "src.plugin_runtime.capabilities"}
    host_module = ast.Module(body=[ast.ImportFrom(module="__future__",
                             names=[ast.alias(name="annotations")], level=0), timeout_import, method],
                             type_ignores=[])
    exec(compile(ast.fix_missing_locations(host_module), str(source), "exec"), host_namespace)

    async def invoke_api(*, plugin_id, component_name, args, timeout_ms):
        assert plugin_id == "MaiBot-Napcat-Adapter" and timeout_ms > 0
        handler = next(value for value in handlers.values() if value.__name__ == component_name)
        response = await handler(**args)
        return SimpleNamespace(error=None, payload={"success": True, "result": response})

    def resolve_api_target(plugin_id, api_name, version):
        assert plugin_id == "mai-play-ygo-linux" and version in {"", "1"}
        handler = handlers[api_name]
        entry = SimpleNamespace(dynamic=False, name=api_name, full_name=api_name, version="1",
                                plugin_id="MaiBot-Napcat-Adapter", handler_name=handler.__name__, timeout_ms=60000)
        return SimpleNamespace(invoke_api=invoke_api), entry, ""

    manager = SimpleNamespace(_resolve_api_target=resolve_api_target)

    async def dispatch(capability, **kwargs):
        assert capability == "api.call"
        assert set(kwargs) == {"api_name", "version", "args"}
        assert kwargs["version"] in {"", "1"}
        state.sdk_calls.append((capability, kwargs))
        result = await host_namespace["_cap_api_call"](manager, "mai-play-ygo-linux", capability, kwargs)
        state.host_results.append(result)
        return result

    state.api = APICapability(SimpleNamespace(call_capability=dispatch))
    return state


@pytest.mark.parametrize("stream,target_field,target_id,action", [
    ("s", "group_id", "222", "upload_group_file"),
    ("private", "user_id", "111", "upload_private_file"),
])
async def test_deck_bytes_reach_native_upload_api(native_file_api, deck_host, stream, target_field, target_id, action):
    plugin, ctx = deck_host
    ctx.api = native_file_api.api
    selected = plugin._deck_pool.list_decks("222" if stream == "s" else stream)[0]
    expected = selected.ydk_path.read_bytes()

    result = await plugin.tool_send_deck(deck="1", stream_id=stream, chat_id=stream)

    assert result["success"] is True
    assert len(native_file_api.calls) == len(native_file_api.sdk_calls) == 1
    assert native_file_api.host_results == [{"success": True, "result": native_file_api.response}]
    action_name, params = native_file_api.calls[0]
    assert action_name == action
    assert str(params[target_field]) == target_id
    assert ("user_id" if target_field == "group_id" else "group_id") not in params
    assert params["name"].endswith(".ydk")
    assert params["file"].startswith("base64://")
    payload = base64.b64decode(params["file"][len("base64://"):], validate=True)
    assert payload == expected
    text = payload.decode("utf-8-sig")
    assert all(marker in text.splitlines() for marker in ("#main", "#extra", "!side"))
    parse = sys.modules[type(plugin).__module__].parse_deck_code
    parsed = parse(text)
    source = parse(expected.decode("utf-8-sig"))
    assert parsed.main and (parsed.main, parsed.extra, parsed.side) == (source.main, source.extra, source.side)


@pytest.mark.parametrize("response", [
    {"status": "failed", "retcode": 1200, "wording": "upload rejected", "data": {}},
    {"retcode": 0, "data": {"file_id": "not-confirmed"}},
])
async def test_native_upload_failure_never_becomes_success(native_file_api, deck_host, response):
    plugin, ctx = deck_host
    ctx.api = native_file_api.api
    native_file_api.response = response

    result = await plugin.tool_send_deck(deck="1", stream_id="s", chat_id="s")

    assert result["success"] is False
    assert len(native_file_api.calls) == 1
    assert native_file_api.calls[0][0] == "upload_group_file"
    assert len(native_file_api.host_results) == 1
    assert native_file_api.host_results[0]["success"] is False
