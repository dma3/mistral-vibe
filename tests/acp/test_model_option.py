from __future__ import annotations

from pathlib import Path
import tomllib
from typing import Any

from acp.schema import (
    SessionConfigOptionBoolean,
    SessionConfigOptionSelect,
    SessionConfigSelectOption,
)
import pytest
import tomli_w

from tests.stubs.fake_client import FakeClient
from vibe.acp.agent import (
    SESSION_ONLY_CONFIG_ENV,
    SESSION_ONLY_CONFIG_META_KEY,
    VibeAcpAgent,
)
from vibe.acp.exceptions import InvalidRequestError


def _connected_agent() -> VibeAcpAgent:
    agent = VibeAcpAgent()
    client = FakeClient()
    agent.on_connect(client)
    client.on_connect(agent)
    return agent


def _add_model(
    config_dir: Path, alias: str, thinking_levels: list[str] | None = None
) -> None:
    config_file = config_dir / "config.toml"
    config = tomllib.loads(config_file.read_text(encoding="utf-8"))
    config["models"].append({
        "name": "mistral-small-latest",
        "provider": "mistral",
        "alias": alias,
        **({"thinking_levels": thinking_levels} if thinking_levels else {}),
    })
    config_file.write_text(tomli_w.dumps(config), encoding="utf-8")


@pytest.mark.asyncio
async def test_the_model_option_picks_through_the_app_server(
    config_dir: Path, tmp_path: Path
) -> None:
    """*Prepare*: An ACP session over a real backend with two models.
    *Do*: Pick the other model, then a model the configuration does not offer.
    *Assert*: The app-server takes the first pick and refuses the second; the
    session stays on the model it picked.
    """
    _add_model(config_dir, "small")
    agent = _connected_agent()
    response = await agent.new_session(cwd=str(tmp_path), mcp_servers=[])

    try:
        await agent.set_config_option(
            config_id="model", session_id=response.session_id, value="small"
        )
        with pytest.raises(InvalidRequestError):
            await agent.set_config_option(
                config_id="model", session_id=response.session_id, value="nope"
            )
        session = agent.sessions[response.session_id]
        active = session.app_server.resources.config.current.active_model.alias
    finally:
        await agent.close()

    assert active == "small"


def _select(
    options: list[SessionConfigOptionSelect | SessionConfigOptionBoolean],
    option_id: str,
) -> SessionConfigOptionSelect:
    return next(
        option
        for option in options
        if isinstance(option, SessionConfigOptionSelect) and option.id == option_id
    )


@pytest.mark.asyncio
async def test_each_model_option_lists_its_thinking_levels(
    config_dir: Path, tmp_path: Path
) -> None:
    _add_model(config_dir, "small", thinking_levels=["off", "high"])
    agent = _connected_agent()
    response = await agent.new_session(cwd=str(tmp_path), mcp_servers=[])

    try:
        config = agent.sessions[response.session_id].app_server.resources.config
        expected = {
            model.alias: model.thinking_levels for model in config.current.models
        }
        model_option = _select(response.config_options or [], "model")
        picked = await agent.set_config_option(
            config_id="model", session_id=response.session_id, value="small"
        )
    finally:
        await agent.close()

    advertised = {
        option.value: (option.field_meta or {}).get("thinking_levels")
        for option in model_option.options
        if isinstance(option, SessionConfigSelectOption)
    }
    assert advertised == expected
    assert advertised["small"] == ["off", "high"]
    assert model_option.model_dump(by_alias=True)["options"][0]["_meta"]
    thinking = _select(picked.config_options, "thinking")
    assert [option.value for option in thinking.options] == ["off", "high"]


@pytest.mark.asyncio
async def test_the_thinking_option_uses_the_acp_thought_level_category(
    tmp_path: Path,
) -> None:
    agent = _connected_agent()
    try:
        response = await agent.new_session(cwd=str(tmp_path), mcp_servers=[])
    finally:
        await agent.close()

    options = {option.id: option for option in response.config_options or []}
    assert options["thinking"].category == "thought_level"


def _saved_config(config_dir: Path) -> dict[str, Any]:
    return tomllib.loads((config_dir / "config.toml").read_text(encoding="utf-8"))


def _saved_model(saved: dict[str, Any]) -> dict[str, Any]:
    return next(model for model in saved["models"] if model["alias"] == "small")


async def _pick_small_and_off(
    agent: VibeAcpAgent, session_id: str, config_dir: Path, *, meta: bool | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Pick `small`, then its unsaved level; answer config.toml either side."""
    forwarded = {} if meta is None else {SESSION_ONLY_CONFIG_META_KEY: meta}
    before = _saved_config(config_dir)
    await agent.set_config_option(
        config_id="model", session_id=session_id, value="small", **forwarded
    )
    await agent.set_config_option(
        config_id="thinking", session_id=session_id, value="off", **forwarded
    )
    return before, _saved_config(config_dir)


async def _session_config(agent: VibeAcpAgent, session_id: str) -> tuple[str, str]:
    config = agent.sessions[session_id].app_server.resources.config.current
    return config.active_model.alias, config.active_model.thinking


@pytest.mark.asyncio
async def test_the_variable_keeps_both_picks_in_the_session(
    config_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """*Prepare*: A client whose process sets the variable, on a model with levels.
    *Do*: Pick a model, then the level the user has not saved.
    *Assert*: The session runs both and the user's config.toml is left alone.
    """
    monkeypatch.setenv(SESSION_ONLY_CONFIG_ENV, "1")
    _add_model(config_dir, "small", thinking_levels=["off", "high"])
    agent = _connected_agent()
    response = await agent.new_session(cwd=str(tmp_path), mcp_servers=[])

    try:
        before, saved = await _pick_small_and_off(
            agent, response.session_id, config_dir
        )
        picked = await _session_config(agent, response.session_id)
    finally:
        await agent.close()

    assert picked == ("small", "off")
    assert saved == before


@pytest.mark.asyncio
async def test_a_client_can_ask_for_a_session_only_pick_per_request(
    config_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """*Prepare*: A client without the variable set in its process.
    *Do*: Ask for session-scoped picks in the request's own `_meta`.
    *Assert*: The session runs the picks and config.toml is left alone, so a
    picker scoped to one conversation needs no process-wide setting.
    """
    monkeypatch.delenv(SESSION_ONLY_CONFIG_ENV, raising=False)
    _add_model(config_dir, "small", thinking_levels=["off", "high"])
    agent = _connected_agent()
    response = await agent.new_session(cwd=str(tmp_path), mcp_servers=[])

    try:
        before, saved = await _pick_small_and_off(
            agent, response.session_id, config_dir, meta=True
        )
        picked = await _session_config(agent, response.session_id)
    finally:
        await agent.close()

    assert picked == ("small", "off")
    assert saved == before


@pytest.mark.asyncio
async def test_a_client_can_ask_for_a_saved_default_despite_the_variable(
    config_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """*Prepare*: A client whose process sets the variable.
    *Do*: Ask in the request's `_meta` for the pick to become the user's default.
    *Assert*: config.toml takes the model and its level, so the durable write
    stays reachable once the process-wide opt-in is on.
    """
    monkeypatch.setenv(SESSION_ONLY_CONFIG_ENV, "1")
    _add_model(config_dir, "small", thinking_levels=["off", "high"])
    agent = _connected_agent()
    response = await agent.new_session(cwd=str(tmp_path), mcp_servers=[])

    try:
        before, saved = await _pick_small_and_off(
            agent, response.session_id, config_dir, meta=False
        )
    finally:
        await agent.close()

    assert saved != before
    assert saved["active_model"] == "small"
    assert _saved_model(saved)["thinking"] == "off"


@pytest.mark.asyncio
async def test_a_pick_without_the_variable_becomes_the_users_default(
    config_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """*Prepare*: A client that did not ask for session-scoped picks.
    *Do*: Pick a model, then a thinking level.
    *Assert*: The pick is saved for that model in the user's config.toml, as
    before the session-scoped opt-in existed.
    """
    monkeypatch.delenv(SESSION_ONLY_CONFIG_ENV, raising=False)
    _add_model(config_dir, "small", thinking_levels=["off", "high"])
    agent = _connected_agent()
    response = await agent.new_session(cwd=str(tmp_path), mcp_servers=[])

    try:
        before, saved = await _pick_small_and_off(
            agent, response.session_id, config_dir
        )
    finally:
        await agent.close()

    assert saved != before
    assert saved["active_model"] == "small"
    assert _saved_model(saved)["thinking"] == "off"
