# This fork

A fork of [mistralai/mistral-vibe](https://github.com/mistralai/mistral-vibe) with
one addition: ACP clients can keep the model and thinking level they pick in
their own session instead of having the pick saved as the user's default. See
[upstream #1704](https://github.com/mistralai/mistral-vibe/issues/1704).

## What it adds

`session/set_config_option` normally forwards a `model` or `thinking` pick to the
app server, which writes it to `config.toml` as the user's default
(`active_model`, `models/<alias>/thinking`). That is wrong for an editor that
scopes its picker to one conversation.

Set `VIBE_ACP_SESSION_ONLY_CONFIG` to a truthy value (`1`, `true`, `yes`, `on`,
case-insensitive) and `vibe-acp` sends `session_only`, so the app-server keeps
the pick in that session's own layer and `config.toml` is left untouched.
Unset, or any other value, gives the old behaviour: the pick persists.

Nothing else differs from upstream, so this fork tracks upstream releases
directly.

## Installing

```sh
git clone <this fork>
cd mistral-vibe      # this branch is acp-thinking-levels
uv sync --all-extras
uv run vibe-acp      # with VIBE_ACP_SESSION_ONLY_CONFIG=1 in the environment
```

Point your editor's ACP client at `uv run vibe-acp` (or the installed
`vibe-acp`) and set the variable in that process's environment.

## Rebasing onto the next upstream tag

```sh
git fetch upstream --tags          # git remote add upstream https://github.com/mistralai/mistral-vibe
git checkout acp-thinking-levels
git rebase <next-upstream-tag>
uv sync --all-extras
uv run pytest tests/acp/test_model_option.py -q
```

The change touches `vibe/app_server/_runtime_resources.py`,
`vibe/acp/agent.py` and `tests/acp/test_model_option.py`. Drop this file and the
commit once upstream #1704 lands.
