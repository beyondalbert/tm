from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from tm.ai.catalog import ProviderPreset
from tm.ai.types import Model
from tm.cli.models_cmd import (
    _extract_model_entries,
    _extract_model_ids,
    app,
    build_provider,
    clear_default_if_matches,
    edit_model_entry,
    edit_provider_entry,
    fetch_model_entries,
    fetch_model_ids,
    merge_provider,
    remove_provider,
    set_default,
    sync_provider,
    update_default_model,
)
from tm.config import read_toml

runner = CliRunner()


def _write_local_models(path: Path) -> None:
    path.write_text(
        """[providers.local_llm]
name = "local_llm"
api = "openai-completions"
base_url = "http://llg.stkg.ltd/v1"
default_model = "Qwen3.8-Flash-Next"
models_mode = "replace"

[[providers.local_llm.models]]
id = "Qwen3.8-Flash-Next"
context_window = 1048576
max_tokens = 131072
reasoning = true

[[providers.local_llm.models]]
id = "DeepSeek-V4.1-Flash-1214"
context_window = 128000
max_tokens = 8192
reasoning = false
input_cost = 0.5
""",
        encoding="utf-8",
    )


def test_build_provider_shape() -> None:
    spec = build_provider(
        "local",
        base_url="http://127.0.0.1:11434/v1",
        model_id="qwen2.5:7b",
        context_window=32768,
        max_tokens=4096,
        reasoning=False,
    )
    assert spec["api"] == "openai-completions"
    assert spec["base_url"] == "http://127.0.0.1:11434/v1"
    assert spec["default_model"] == "qwen2.5:7b"
    assert spec["models"][0]["id"] == "qwen2.5:7b"
    assert spec["models"][0]["context_window"] == 32768
    assert "api_key_env" not in spec


def test_build_provider_with_api_key_env() -> None:
    spec = build_provider(
        "local",
        base_url="http://host/v1",
        model_id="m",
        context_window=1024,
        max_tokens=128,
        reasoning=True,
        api_key_env="LOCAL_KEY",
    )
    assert spec["api_key_env"] == "LOCAL_KEY"
    assert spec["models"][0]["reasoning"] is True


def test_merge_provider_preserves_other_providers(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    path.write_text(
        '[providers.other]\napi = "openai-completions"\nbase_url = "http://h/v1"\n',
        encoding="utf-8",
    )
    merge_provider(
        path,
        "local",
        build_provider(
            "local",
            base_url="http://127.0.0.1:11434/v1",
            model_id="m",
            context_window=1024,
            max_tokens=128,
            reasoning=False,
        ),
    )
    data = read_toml(path)
    assert set(data["providers"]) == {"other", "local"}
    assert data["providers"]["local"]["models"][0]["id"] == "m"


def test_set_default_preserves_settings(tmp_path: Path) -> None:
    path = tmp_path / "settings.toml"
    path.write_text('temperature = 0.2\nauto_compact = false\n', encoding="utf-8")
    set_default(path, "local", "qwen2.5:7b")
    data = read_toml(path)
    assert data["provider"] == "local"
    assert data["model"] == "qwen2.5:7b"
    assert data["temperature"] == 0.2
    assert data["auto_compact"] is False


def test_merge_provider_updates_in_place_and_preserves_model_extras(
    tmp_path: Path,
) -> None:
    path = tmp_path / "models.toml"
    path.write_text(
        """[providers.local]
name = "My Local"
api = "openai-completions"
base_url = "http://old/v1"
default_model = "old"

[[providers.local.models]]
id = "old"
context_window = 1000
max_tokens = 100
input_cost = 0.5
""",
        encoding="utf-8",
    )
    merge_provider(
        path,
        "local",
        build_provider(
            "local",
            base_url="http://new/v1",
            model_id="old",
            context_window=2000,
            max_tokens=200,
            reasoning=False,
        ),
    )
    provider = read_toml(path)["providers"]["local"]
    assert provider["name"] == "My Local"  # custom name preserved
    assert provider["base_url"] == "http://new/v1"
    model = provider["models"][0]
    assert model["context_window"] == 2000
    assert model["max_tokens"] == 200
    assert model["input_cost"] == 0.5  # extra field preserved


def test_merge_provider_renames_a_single_model_keeping_extras(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    path.write_text(
        """[providers.local]
api = "openai-completions"
base_url = "http://h/v1"
default_model = "old"

[[providers.local.models]]
id = "old"
context_window = 1000
max_tokens = 100
output_cost = 1.5
""",
        encoding="utf-8",
    )
    merge_provider(
        path,
        "local",
        build_provider(
            "local",
            base_url="http://h/v1",
            model_id="new",
            context_window=4096,
            max_tokens=512,
            reasoning=True,
        ),
    )
    provider = read_toml(path)["providers"]["local"]
    assert provider["default_model"] == "new"
    model = provider["models"][0]
    assert model["id"] == "new"
    assert model["output_cost"] == 1.5
    assert model["reasoning"] is True



def _sync_preset(*models: Model) -> ProviderPreset:
    return ProviderPreset(
        id="deepseek",
        name="DeepSeek",
        base_url="https://api.deepseek.com/v1",
        api_key_env=("DEEPSEEK_API_KEY",),
        models=models,
        default_model=models[0].id if models else None,
    )


def test_extract_model_ids_openai_and_google_shapes() -> None:
    assert _extract_model_ids({"data": [{"id": "a"}, {"id": "b"}, {"id": "a"}]}) == [
        "a",
        "b",
    ]
    assert _extract_model_ids({"models": ["x", {"name": "models/y"}]}) == ["x", "y"]
    google = {
        "models": [
            {"name": "models/gemini-chat", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/embedding", "supportedGenerationMethods": ["embedContent"]},
        ]
    }
    assert _extract_model_ids(google, google=True) == ["gemini-chat"]


def test_extract_model_entries_reads_reasoning_shapes() -> None:
    payload = {
        "data": [
            {"id": "a", "reasoning": True},
            {"id": "b", "supported_parameters": ["temperature", "reasoning"]},
            {"id": "c", "supported_parameters": ["temperature"]},
            {"id": "d", "capabilities": {"reasoning": True}},
            {"id": "e", "thinking": {"supported": True}},
            {"id": "f"},
        ]
    }
    by_id = {entry["id"]: entry for entry in _extract_model_entries(payload)}
    assert by_id["a"]["reasoning"] is True
    assert by_id["b"]["reasoning"] is True
    assert by_id["c"]["reasoning"] is False
    assert by_id["d"]["reasoning"] is True
    assert by_id["e"]["reasoning"] is True
    assert "reasoning" not in by_id["f"]


def test_extract_model_entries_google_thinking() -> None:
    payload = {
        "models": [
            {
                "name": "models/gemini-thinking",
                "supportedGenerationMethods": ["generateContent"],
                "thinking": True,
            },
            {
                "name": "models/gemini-plain",
                "supportedGenerationMethods": ["generateContent"],
            },
        ]
    }
    entries = _extract_model_entries(payload, google=True)
    assert entries[0] == {"id": "gemini-thinking", "reasoning": True}
    assert entries[1] == {"id": "gemini-plain"}


def test_fetch_model_ids_openai_compatible(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict = {}

    def fake_request(url: str, headers: dict[str, str], timeout: float) -> dict:
        seen.update(url=url, headers=headers, timeout=timeout)
        return {"data": [{"id": "one"}, {"id": "two"}]}

    monkeypatch.setattr("tm.cli.models_cmd._request_json", fake_request)
    preset = ProviderPreset(
        id="p",
        name="P",
        base_url="https://api.example.com/v1",
        models=(Model(id="old", provider="p"),),
    )
    assert fetch_model_ids(preset, "sk-test", timeout=5) == ["one", "two"]
    assert seen["url"] == "https://api.example.com/v1/models"
    assert seen["headers"]["Authorization"] == "Bearer sk-test"
    assert seen["timeout"] == 5


def test_fetch_model_entries_keeps_reasoning_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_request(url: str, headers: dict[str, str], timeout: float) -> dict:
        return {
            "data": [
                {"id": "thinking", "reasoning": True},
                {"id": "plain"},
            ]
        }

    monkeypatch.setattr("tm.cli.models_cmd._request_json", fake_request)
    preset = ProviderPreset(
        id="p",
        name="P",
        base_url="https://api.example.com/v1",
        models=(),
    )
    assert fetch_model_entries(preset, None, timeout=5) == [
        {"id": "thinking", "reasoning": True},
        {"id": "plain"},
    ]


def test_sync_provider_mirrors_server_and_preserves_metadata(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    path.write_text(
        """[providers.deepseek]
api = "openai-completions"
base_url = "https://api.deepseek.com/v1"
default_model = "removed"

[[providers.deepseek.models]]
id = "removed"
context_window = 1000

[[providers.deepseek.models]]
id = "kept"
context_window = 4096
max_tokens = 512
input_cost = 0.5
custom_field = "keep-me"
""",
        encoding="utf-8",
    )
    preset = _sync_preset(
        Model(id="kept", provider="deepseek", context_window=4096, max_tokens=512),
        Model(id="fresh", provider="deepseek", context_window=200000, max_tokens=8192),
    )
    sync_provider(path, "deepseek", ["fresh", "kept"], preset=preset)

    provider = read_toml(path)["providers"]["deepseek"]
    assert provider["models_mode"] == "replace"
    assert provider["default_model"] == "kept"
    assert [item["id"] for item in provider["models"]] == ["fresh", "kept"]
    kept = provider["models"][1]
    assert kept["context_window"] == 4096
    assert kept["input_cost"] == 0.5
    assert kept["custom_field"] == "keep-me"
    assert provider["models"][0]["context_window"] == 200000


def test_sync_provider_append_keeps_old_models(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    path.write_text(
        """[providers.deepseek]
default_model = "old"
models_mode = "replace"

[[providers.deepseek.models]]
id = "old"
""",
        encoding="utf-8",
    )
    sync_provider(
        path,
        "deepseek",
        ["fresh"],
        preset=_sync_preset(Model(id="fresh", provider="deepseek")),
        append=True,
    )

    provider = read_toml(path)["providers"]["deepseek"]
    assert "models_mode" not in provider
    assert provider["default_model"] == "old"
    assert [item["id"] for item in provider["models"]] == ["fresh", "old"]


def test_sync_provider_applies_server_reasoning_metadata(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    path.write_text(
        """[providers.deepseek]
default_model = "kept"

[[providers.deepseek.models]]
id = "kept"
reasoning = true

[[providers.deepseek.models]]
id = "manual"
reasoning = true
""",
        encoding="utf-8",
    )
    preset = _sync_preset(
        Model(id="kept", provider="deepseek", reasoning=True),
        Model(id="fresh", provider="deepseek"),
    )
    sync_provider(
        path,
        "deepseek",
        ["fresh", "kept", "manual"],
        preset=preset,
        metadata={
            "fresh": {"reasoning": True},
            "kept": {"reasoning": False},
        },
    )
    provider = read_toml(path)["providers"]["deepseek"]
    by_id = {item["id"]: item for item in provider["models"]}
    assert by_id["fresh"]["reasoning"] is True
    assert by_id["kept"]["reasoning"] is False
    assert by_id["manual"]["reasoning"] is True


def test_sync_models_cli_passes_reasoning_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_file = tmp_path / "models.toml"
    models_file.write_text(
        """[providers.deepseek]
api = "openai-completions"
base_url = "https://api.deepseek.com/v1"
""",
        encoding="utf-8",
    )
    preset = _sync_preset(Model(id="fresh", provider="deepseek"))
    monkeypatch.setattr("tm.cli.models_cmd.models_path", lambda: models_file)
    monkeypatch.setattr(
        "tm.cli.models_cmd.load_presets", lambda _dir: {"deepseek": preset}
    )
    monkeypatch.setattr("tm.cli.models_cmd._provider_api_key", lambda _preset: None)
    monkeypatch.setattr(
        "tm.cli.models_cmd.fetch_model_entries",
        lambda _preset, _key, timeout=20.0: [
            {"id": "fresh", "reasoning": True},
            {"id": "plain"},
        ],
    )
    result = runner.invoke(app, ["sync", "deepseek"])
    assert result.exit_code == 0, result.output
    assert "reasoning metadata from server: 1 model(s)" in result.output
    provider = read_toml(models_file)["providers"]["deepseek"]
    by_id = {item["id"]: item for item in provider["models"]}
    assert by_id["fresh"]["reasoning"] is True
    assert by_id["plain"]["reasoning"] is False


def test_sync_provider_uses_default_when_present(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    path.write_text(
        "[providers.deepseek]\ndefault_model = \"b\"\n", encoding="utf-8"
    )
    sync_provider(
        path,
        "deepseek",
        ["a", "b"],
        preset=_sync_preset(
            Model(id="a", provider="deepseek"), Model(id="b", provider="deepseek")
        ),
    )
    assert read_toml(path)["providers"]["deepseek"]["default_model"] == "b"


def test_remove_provider_keeps_others(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    path.write_text(
        '[providers.other]\napi = "openai-completions"\nbase_url = "http://h/v1"\n'
        '[providers.local]\napi = "openai-completions"\nbase_url = "http://h2/v1"\n',
        encoding="utf-8",
    )
    remove_provider(path, "local")
    providers = read_toml(path)["providers"]
    assert "local" not in providers
    assert "other" in providers


def test_clear_default_when_matching(tmp_path: Path) -> None:
    path = tmp_path / "settings.toml"
    path.write_text('provider = "local"\nmodel = "m"\n', encoding="utf-8")
    assert clear_default_if_matches(path, "local") is True
    data = read_toml(path)
    assert "provider" not in data
    assert "model" not in data


def test_clear_default_noop_when_not_matching(tmp_path: Path) -> None:
    path = tmp_path / "settings.toml"
    path.write_text('provider = "other"\nmodel = "m"\n', encoding="utf-8")
    assert clear_default_if_matches(path, "local") is False
    assert read_toml(path)["provider"] == "other"


def test_edit_model_entry_preserves_default_and_other_fields(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    _write_local_models(path)
    updated = edit_model_entry(
        path, "local_llm", "DeepSeek-V4.1-Flash-1214", reasoning=True
    )
    assert updated["reasoning"] is True
    assert updated["context_window"] == 128000
    assert updated["max_tokens"] == 8192
    assert updated["input_cost"] == 0.5
    provider = read_toml(path)["providers"]["local_llm"]
    assert provider["default_model"] == "Qwen3.8-Flash-Next"
    assert provider["models"][0]["reasoning"] is True


def test_edit_model_entry_omitted_reasoning_keeps_existing(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    _write_local_models(path)
    edit_model_entry(path, "local_llm", "Qwen3.8-Flash-Next", context_window=2048)
    model = read_toml(path)["providers"]["local_llm"]["models"][0]
    assert model["reasoning"] is True
    assert model["context_window"] == 2048


def test_edit_model_entry_explicit_false(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    _write_local_models(path)
    edit_model_entry(path, "local_llm", "Qwen3.8-Flash-Next", reasoning=False)
    model = read_toml(path)["providers"]["local_llm"]["models"][0]
    assert model["reasoning"] is False


def test_edit_model_entry_missing_model_raises(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    _write_local_models(path)
    with pytest.raises(ValueError, match="not found"):
        edit_model_entry(path, "local_llm", "missing", reasoning=True)


def test_edit_model_entry_rename_default_updates_provider_default(
    tmp_path: Path,
) -> None:
    path = tmp_path / "models.toml"
    _write_local_models(path)
    updated = edit_model_entry(
        path, "local_llm", "Qwen3.8-Flash-Next", rename="Qwen3.8"
    )
    assert updated["id"] == "Qwen3.8"
    provider = read_toml(path)["providers"]["local_llm"]
    assert provider["default_model"] == "Qwen3.8"


def test_edit_model_entry_make_default(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    _write_local_models(path)
    edit_model_entry(
        path, "local_llm", "DeepSeek-V4.1-Flash-1214", make_default=True
    )
    provider = read_toml(path)["providers"]["local_llm"]
    assert provider["default_model"] == "DeepSeek-V4.1-Flash-1214"


def test_edit_model_entry_duplicate_rename_raises(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    _write_local_models(path)
    with pytest.raises(ValueError, match="already exists"):
        edit_model_entry(
            path,
            "local_llm",
            "DeepSeek-V4.1-Flash-1214",
            rename="Qwen3.8-Flash-Next",
        )


def test_edit_provider_entry_updates_and_validates(tmp_path: Path) -> None:
    path = tmp_path / "models.toml"
    _write_local_models(path)
    updated = edit_provider_entry(
        path,
        "local_llm",
        base_url="http://new/v1",
        api_key_env="LOCAL_KEY",
        default_model="DeepSeek-V4.1-Flash-1214",
    )
    assert updated["base_url"] == "http://new/v1"
    assert updated["api_key_env"] == "LOCAL_KEY"
    assert updated["default_model"] == "DeepSeek-V4.1-Flash-1214"

    edit_provider_entry(path, "local_llm", api_key_env="")
    assert "api_key_env" not in read_toml(path)["providers"]["local_llm"]

    with pytest.raises(ValueError, match="not found"):
        edit_provider_entry(path, "local_llm", default_model="missing")
    with pytest.raises(ValueError, match="base URL"):
        edit_provider_entry(path, "local_llm", base_url="ftp://bad")


def test_update_default_model_only_matches(tmp_path: Path) -> None:
    settings = tmp_path / "settings.toml"
    settings.write_text(
        'provider = "local_llm"\nmodel = "old"\nthinking = "low"\n',
        encoding="utf-8",
    )
    assert update_default_model(settings, "local_llm", "old", "new") is True
    data = read_toml(settings)
    assert data["model"] == "new"
    assert data["thinking"] == "low"
    assert update_default_model(settings, "local_llm", "old", "newer") is False


def test_edit_model_cli_reasoning_flag_preserves_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_file = tmp_path / "models.toml"
    settings_file = tmp_path / "settings.toml"
    _write_local_models(models_file)
    settings_file.write_text(
        'provider = "local_llm"\nmodel = "Qwen3.8-Flash-Next"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr("tm.cli.models_cmd.models_path", lambda: models_file)
    monkeypatch.setattr("tm.cli.models_cmd.settings_path", lambda: settings_file)

    result = runner.invoke(
        app,
        [
            "edit-model",
            "local_llm",
            "DeepSeek-V4.1-Flash-1214",
            "--reasoning",
            "--yes",
        ],
    )
    assert result.exit_code == 0, result.output
    provider = read_toml(models_file)["providers"]["local_llm"]
    assert provider["default_model"] == "Qwen3.8-Flash-Next"
    assert provider["models"][1]["reasoning"] is True
    assert provider["models"][1]["context_window"] == 128000
    assert read_toml(settings_file)["model"] == "Qwen3.8-Flash-Next"


def test_edit_model_cli_omitted_reasoning_preserves_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_file = tmp_path / "models.toml"
    settings_file = tmp_path / "settings.toml"
    _write_local_models(models_file)
    monkeypatch.setattr("tm.cli.models_cmd.models_path", lambda: models_file)
    monkeypatch.setattr("tm.cli.models_cmd.settings_path", lambda: settings_file)

    result = runner.invoke(
        app,
        [
            "edit-model",
            "local_llm",
            "Qwen3.8-Flash-Next",
            "--context-window",
            "2048",
            "--yes",
        ],
    )
    assert result.exit_code == 0, result.output
    model = read_toml(models_file)["providers"]["local_llm"]["models"][0]
    assert model["reasoning"] is True
    assert model["context_window"] == 2048


def test_edit_model_cli_default_updates_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_file = tmp_path / "models.toml"
    settings_file = tmp_path / "settings.toml"
    _write_local_models(models_file)
    settings_file.write_text(
        'provider = "local_llm"\nmodel = "Qwen3.8-Flash-Next"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr("tm.cli.models_cmd.models_path", lambda: models_file)
    monkeypatch.setattr("tm.cli.models_cmd.settings_path", lambda: settings_file)

    result = runner.invoke(
        app,
        [
            "edit-model",
            "local_llm",
            "DeepSeek-V4.1-Flash-1214",
            "--reasoning",
            "--default",
            "--yes",
        ],
    )
    assert result.exit_code == 0, result.output
    provider = read_toml(models_file)["providers"]["local_llm"]
    assert provider["default_model"] == "DeepSeek-V4.1-Flash-1214"
    assert read_toml(settings_file)["model"] == "DeepSeek-V4.1-Flash-1214"


def test_edit_model_cli_missing_model_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_file = tmp_path / "models.toml"
    _write_local_models(models_file)
    monkeypatch.setattr("tm.cli.models_cmd.models_path", lambda: models_file)

    result = runner.invoke(
        app, ["edit-model", "local_llm", "missing", "--reasoning", "--yes"]
    )
    assert result.exit_code == 1


def test_edit_provider_cli_updates_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_file = tmp_path / "models.toml"
    _write_local_models(models_file)
    monkeypatch.setattr("tm.cli.models_cmd.models_path", lambda: models_file)

    result = runner.invoke(
        app,
        [
            "edit",
            "local_llm",
            "--base-url",
            "http://new/v1",
            "--default-model",
            "DeepSeek-V4.1-Flash-1214",
            "--yes",
        ],
    )
    assert result.exit_code == 0, result.output
    provider = read_toml(models_file)["providers"]["local_llm"]
    assert provider["base_url"] == "http://new/v1"
    assert provider["default_model"] == "DeepSeek-V4.1-Flash-1214"


def test_list_local_shows_model_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_file = tmp_path / "models.toml"
    _write_local_models(models_file)
    monkeypatch.setattr("tm.cli.models_cmd.models_path", lambda: models_file)

    result = runner.invoke(app, ["list"])
    assert result.exit_code == 0, result.output
    assert "DeepSeek-V4.1-Flash-1214 | reasoning=false" in result.output
    assert "Qwen3.8-Flash-Next | reasoning=true" in result.output
    assert "[default]" in result.output
