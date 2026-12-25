"""Interactive setup for local OpenAI-compatible model providers."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

import tomli_w
import typer
from rich.console import Console

from tm.ai.catalog import ProviderPreset
from tm.ai.types import Model
from tm.ai.user_models import (
    DEFAULT_CONTEXT_WINDOW,
    DEFAULT_MAX_TOKENS,
    UserModelError,
    load_presets,
)
from tm.config import config_dir, load_credentials, read_toml, save_credential

app = typer.Typer(
    add_completion=False,
    help="Manage user-defined model providers (models.toml).",
)
console = Console()

_DEFAULT_BASE_URL = "http://127.0.0.1:11434/v1"
_DEFAULT_CONTEXT = 32768
_DEFAULT_MAX_TOKENS = 4096
_SYNC_TIMEOUT = 20.0
_ANTHROPIC_VERSION = "2023-06-01"
_GOOGLE_DEFAULT_BASE = "https://generativelanguage.googleapis.com"


class ModelSyncError(ValueError):
    """Raised when a provider's model list cannot be fetched or written."""


def models_path(directory: Path | None = None) -> Path:
    return (directory or config_dir()) / "models.toml"


def settings_path(directory: Path | None = None) -> Path:
    return (directory or config_dir()) / "settings.toml"


def _write_toml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        tomli_w.dump(data, handle)


def build_provider(
    provider_id: str,
    *,
    base_url: str,
    model_id: str,
    context_window: int,
    max_tokens: int,
    reasoning: bool,
    api_key_env: str | None = None,
) -> dict:
    spec: dict = {
        "name": provider_id,
        "api": "openai-completions",
        "base_url": base_url,
        "default_model": model_id,
        "models": [
            {
                "id": model_id,
                "context_window": context_window,
                "max_tokens": max_tokens,
                "reasoning": reasoning,
            }
        ],
    }
    if api_key_env:
        spec["api_key_env"] = api_key_env
    return spec


def merge_provider(path: Path, provider_id: str, spec: dict) -> Path:
    """Add a provider, or merge into an existing one (preserving extra fields)."""
    data = read_toml(path) if path.exists() else {}
    providers = data.get("providers")
    if not isinstance(providers, dict):
        providers = {}
    existing = providers.get(provider_id)
    if isinstance(existing, dict):
        merged = dict(existing)
        merged["api"] = spec.get("api", merged.get("api", "openai-completions"))
        merged["base_url"] = spec.get("base_url", merged.get("base_url"))
        merged["default_model"] = spec.get("default_model", merged.get("default_model"))
        if not existing.get("name") or str(existing.get("name")) == provider_id:
            merged["name"] = spec.get("name", provider_id)
        if spec.get("api_key_env"):
            merged["api_key_env"] = spec["api_key_env"]
        else:
            merged.pop("api_key_env", None)

        old_models = [
            dict(item)
            for item in existing.get("models", [])
            if isinstance(item, dict)
        ]
        old_default = str(existing.get("default_model") or "")
        new_models = [
            item for item in spec.get("models", []) if isinstance(item, dict)
        ]
        for new in new_models:
            new_id = str(new.get("id", ""))
            index = next(
                (i for i, item in enumerate(old_models) if str(item.get("id", "")) == new_id),
                None,
            )
            if index is not None:
                old_models[index] = {**old_models[index], **new}
            elif len(old_models) == 1 and str(old_models[0].get("id", "")) == old_default:
                # Renamed the only model: keep its costs / extra fields.
                old_models[0] = {**old_models[0], **new}
            else:
                old_models.append(dict(new))
        merged["models"] = old_models
        providers[provider_id] = merged
    else:
        providers[provider_id] = spec
    data["providers"] = providers
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        tomli_w.dump(data, handle)
    return path


def set_default(path: Path, provider_id: str, model_id: str) -> Path:
    """Set ``provider``/``model`` in ``settings.toml``, preserving other keys."""
    data = read_toml(path) if path.exists() else {}
    data["provider"] = provider_id
    data["model"] = model_id
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        tomli_w.dump(data, handle)
    return path


def _join_url(base_url: str, path: str) -> str:
    return base_url.rstrip("/") + "/" + path.lstrip("/")


def _versioned_url(base_url: str, version: str, path: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/" + version):
        return _join_url(base, path)
    return _join_url(base, f"{version}/{path}")


def _display_url(url: str) -> str:
    """Drop the query string so API keys never appear in error messages."""
    parts = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def _request_json(url: str, headers: dict[str, str], timeout: float) -> Any:
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
    except urllib.error.HTTPError as exc:
        raise ModelSyncError(
            f"GET {_display_url(url)} failed: HTTP {exc.code} {exc.reason}"
        ) from exc
    except urllib.error.URLError as exc:
        raise ModelSyncError(
            f"GET {_display_url(url)} failed: {exc.reason}"
        ) from exc
    except OSError as exc:
        raise ModelSyncError(f"GET {_display_url(url)} failed: {exc}") from exc
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ModelSyncError(
            f"GET {_display_url(url)} returned invalid JSON: {exc}"
        ) from exc


def _entry_reasoning(entry: dict) -> bool | None:
    """Read a reasoning/thinking capability flag from one /models entry."""
    for key in ("reasoning", "supports_reasoning", "supports_thinking", "thinking"):
        if key not in entry:
            continue
        value = entry[key]
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in ("true", "false"):
            return value.lower() == "true"
        if isinstance(value, dict):
            for nested in ("supported", "enabled", "default"):
                if isinstance(value.get(nested), bool):
                    return bool(value[nested])

    capabilities = entry.get("capabilities")
    if isinstance(capabilities, dict):
        for key in ("reasoning", "thinking"):
            value = capabilities.get(key)
            if isinstance(value, bool):
                return value
            if isinstance(value, dict):
                for nested in ("supported", "enabled"):
                    if isinstance(value.get(nested), bool):
                        return bool(value[nested])

    params = entry.get("supported_parameters")
    if isinstance(params, (list, tuple)):
        lowered = {str(item).lower() for item in params}
        if "reasoning" in lowered or "include_reasoning" in lowered:
            return True
        if lowered:
            return False

    for key in ("features", "tags"):
        values = entry.get(key)
        if isinstance(values, (list, tuple)):
            lowered = {str(item).lower() for item in values}
            if "reasoning" in lowered or "thinking" in lowered:
                return True
    return None


def _extract_model_entries(payload: Any, *, google: bool = False) -> list[dict]:
    """Read model ids and optional reasoning metadata from /models payloads."""
    if isinstance(payload, list):
        entries: list[Any] = payload
    elif isinstance(payload, dict):
        raw = payload.get("data")
        if raw is None:
            raw = payload.get("models")
        if raw is None and "id" in payload:
            entries = [payload]
        else:
            entries = raw if isinstance(raw, list) else []
    else:
        entries = []

    result: list[dict] = []
    seen: set[str] = set()
    for entry in entries:
        reasoning: bool | None = None
        if isinstance(entry, str):
            model_id = entry
        elif isinstance(entry, dict):
            if google:
                methods = entry.get("supportedGenerationMethods")
                if isinstance(methods, list) and "generateContent" not in methods:
                    continue
            raw_id = entry.get("id") or entry.get("name")
            model_id = str(raw_id) if raw_id is not None else ""
            reasoning = _entry_reasoning(entry)
        else:
            continue
        if model_id.startswith("models/"):
            model_id = model_id[len("models/") :]
        if model_id and model_id not in seen:
            seen.add(model_id)
            item: dict = {"id": model_id}
            if reasoning is not None:
                item["reasoning"] = reasoning
            result.append(item)
    return result


def _extract_model_ids(payload: Any, *, google: bool = False) -> list[str]:
    """Read model ids from the common list shapes used by these APIs."""
    return [entry["id"] for entry in _extract_model_entries(payload, google=google)]


def _fetch_model_payload(
    preset: ProviderPreset, api_key: str | None, *, timeout: float = _SYNC_TIMEOUT
) -> tuple[Any, bool]:
    headers = {"Accept": "application/json"}
    if preset.api == "openai-completions":
        if not preset.base_url:
            raise ModelSyncError(f"provider '{preset.id}' has no base_url")
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = _request_json(_join_url(preset.base_url, "models"), headers, timeout)
        return payload, False

    if preset.api == "anthropic-messages":
        if api_key:
            headers["x-api-key"] = api_key
        headers["anthropic-version"] = _ANTHROPIC_VERSION
        base = preset.base_url or "https://api.anthropic.com"
        payload = _request_json(_versioned_url(base, "v1", "models"), headers, timeout)
        return payload, False

    if preset.api == "google-generative-ai":
        base = preset.base_url or _GOOGLE_DEFAULT_BASE
        url = _versioned_url(base, "v1beta", "models")
        query = {"pageSize": "1000"}
        if api_key:
            query["key"] = api_key
        payload = _request_json(f"{url}?{urllib.parse.urlencode(query)}", headers, timeout)
        return payload, True

    raise ModelSyncError(
        f"provider '{preset.id}' uses api '{preset.api}', which does not support sync"
    )


def fetch_model_entries(
    preset: ProviderPreset, api_key: str | None, *, timeout: float = _SYNC_TIMEOUT
) -> list[dict]:
    """Fetch model ids and any reasoning metadata exposed by the provider."""
    payload, google = _fetch_model_payload(preset, api_key, timeout=timeout)
    return _extract_model_entries(payload, google=google)


def fetch_model_ids(
    preset: ProviderPreset, api_key: str | None, *, timeout: float = _SYNC_TIMEOUT
) -> list[str]:
    """Fetch the current model ids for a provider."""
    return [
        entry["id"] for entry in fetch_model_entries(preset, api_key, timeout=timeout)
    ]


def _model_entry(model: Model) -> dict:
    entry: dict = {
        "id": model.id,
        "context_window": model.context_window,
        "max_tokens": model.max_tokens,
        "reasoning": model.reasoning,
    }
    for field in ("input_cost", "output_cost", "cache_read_cost"):
        value = getattr(model, field)
        if value is not None:
            entry[field] = value
    return entry


def sync_provider(
    path: Path,
    provider_id: str,
    model_ids: list[str],
    *,
    preset: ProviderPreset,
    append: bool = False,
    metadata: dict[str, dict] | None = None,
) -> Path:
    """Write a provider model list to ``models.toml``.

    The default mode mirrors the server list and sets ``models_mode = "replace"``
    so stale built-in entries disappear. ``append`` keeps models that the
    server did not return and removes the replace marker. ``metadata`` may carry
    per-model capability fields (currently ``reasoning``) reported by the
    server; values not reported there keep the existing or catalog setting.
    """
    data = read_toml(path) if path.exists() else {}
    providers = data.get("providers")
    if not isinstance(providers, dict):
        providers = {}
    existing = providers.get(provider_id)
    merged = dict(existing) if isinstance(existing, dict) else {}

    old_models = [
        dict(item) for item in merged.get("models", []) if isinstance(item, dict)
    ]
    old_by_id = {str(item.get("id", "")): item for item in old_models}
    fetched = list(dict.fromkeys(model_ids))
    if append:
        fetched.extend(m.id for m in preset.models if m.id not in fetched)
        fetched.extend(model_id for model_id in old_by_id if model_id not in fetched)
    if not fetched:
        raise ModelSyncError(f"provider '{provider_id}' returned no models")

    known = {model.id: model for model in preset.models}
    new_models: list[dict] = []
    for model_id in fetched:
        old = old_by_id.get(model_id)
        entry = dict(old) if old is not None else {}
        model = known.get(model_id)
        if model is not None:
            entry.update(_model_entry(model))
        else:
            entry.setdefault("context_window", DEFAULT_CONTEXT_WINDOW)
            entry.setdefault("max_tokens", DEFAULT_MAX_TOKENS)
            entry.setdefault("reasoning", False)
        server_reasoning = (metadata or {}).get(model_id, {}).get("reasoning")
        if isinstance(server_reasoning, bool):
            entry["reasoning"] = server_reasoning
        entry["id"] = model_id
        new_models.append(entry)

    merged["models"] = new_models
    current_default = str(merged.get("default_model") or "")
    if current_default in fetched:
        default_model = current_default
    elif preset.default_model in fetched:
        default_model = preset.default_model
    else:
        default_model = fetched[0]
    merged["default_model"] = default_model
    if append:
        merged.pop("models_mode", None)
    else:
        merged["models_mode"] = "replace"
    providers[provider_id] = merged
    data["providers"] = providers

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        tomli_w.dump(data, handle)
    return path


def _provider_api_key(preset: ProviderPreset) -> str | None:
    stored = load_credentials().get(preset.id)
    if stored:
        return stored
    for env in preset.api_key_env:
        value = os.environ.get(env)
        if value:
            return value
    return None


def _store_key(provider: str, key: str) -> None:
    saved = save_credential(provider, key)
    console.print(
        f"stored API key for '{provider}' in [bold]{saved}[/bold]: {key}"
    )


def remove_provider(path: Path, provider_id: str) -> None:
    """Delete a provider from ``models.toml``, preserving the rest."""
    data = read_toml(path) if path.exists() else {}
    providers = data.get("providers")
    if isinstance(providers, dict):
        providers.pop(provider_id, None)
        data["providers"] = providers
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        tomli_w.dump(data, handle)


def clear_default_if_matches(settings_file: Path, provider_id: str) -> bool:
    """Drop the provider/model default from settings.toml if it points here."""
    if not settings_file.exists():
        return False
    data = read_toml(settings_file)
    if data.get("provider") != provider_id:
        return False
    data.pop("provider", None)
    data.pop("model", None)
    settings_file.parent.mkdir(parents=True, exist_ok=True)
    with settings_file.open("wb") as handle:
        tomli_w.dump(data, handle)
    return True


def _existing_provider(path: Path, provider_id: str) -> dict | None:
    if not path.exists():
        return None
    providers = read_toml(path).get("providers")
    if not isinstance(providers, dict):
        return None
    spec = providers.get(provider_id)
    return spec if isinstance(spec, dict) else None


def _default_model_entry(existing: dict | None) -> dict:
    if not existing:
        return {}
    models = [item for item in existing.get("models", []) if isinstance(item, dict)]
    if not models:
        return {}
    default = str(existing.get("default_model") or "")
    for item in models:
        if str(item.get("id", "")) == default:
            return item
    return dict(models[0])


def _find_model_entry(existing: dict | None, model_id: str) -> dict | None:
    if not existing:
        return None
    for item in existing.get("models", []):
        if isinstance(item, dict) and str(item.get("id", "")) == model_id:
            return item
    return None


def edit_provider_entry(
    path: Path,
    provider_id: str,
    *,
    base_url: str | None = None,
    api_key_env: str | None = None,
    default_model: str | None = None,
) -> dict:
    """Update provider-level fields without touching model metadata."""
    data = read_toml(path) if path.exists() else {}
    providers = data.get("providers")
    if not isinstance(providers, dict):
        raise ValueError(f"provider '{provider_id}' is not in {path}")
    spec = providers.get(provider_id)
    if not isinstance(spec, dict):
        raise ValueError(f"provider '{provider_id}' is not in {path}")

    updated = dict(spec)
    if base_url is not None:
        base_url = base_url.strip()
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("base URL must start with http:// or https://")
        updated["base_url"] = base_url
    if api_key_env is not None:
        value = api_key_env.strip()
        if value:
            updated["api_key_env"] = value
        else:
            updated.pop("api_key_env", None)
    if default_model is not None:
        if _find_model_entry(updated, default_model) is None:
            raise ValueError(
                f"model '{default_model}' not found in provider '{provider_id}'"
            )
        updated["default_model"] = default_model

    providers[provider_id] = updated
    data["providers"] = providers
    _write_toml(path, data)
    return updated


def edit_model_entry(
    path: Path,
    provider_id: str,
    model_id: str,
    *,
    context_window: int | None = None,
    max_tokens: int | None = None,
    reasoning: bool | None = None,
    rename: str | None = None,
    make_default: bool = False,
) -> dict:
    """Update one model entry, preserving fields that were not requested."""
    data = read_toml(path) if path.exists() else {}
    providers = data.get("providers")
    if not isinstance(providers, dict):
        raise ValueError(f"provider '{provider_id}' is not in {path}")
    spec = providers.get(provider_id)
    if not isinstance(spec, dict):
        raise ValueError(f"provider '{provider_id}' is not in {path}")

    models = [dict(item) for item in spec.get("models", []) if isinstance(item, dict)]
    index = next(
        (
            i
            for i, item in enumerate(models)
            if str(item.get("id", "")) == model_id
        ),
        None,
    )
    if index is None:
        raise ValueError(f"model '{model_id}' not found in provider '{provider_id}'")
    if context_window is not None and context_window <= 0:
        raise ValueError("context window must be positive")
    if max_tokens is not None and max_tokens <= 0:
        raise ValueError("max tokens must be positive")

    new_id = model_id
    if rename is not None:
        new_id = rename.strip()
        if not new_id:
            raise ValueError("new model id must not be empty")
        if new_id != model_id and any(
            str(item.get("id", "")) == new_id for item in models
        ):
            raise ValueError(
                f"model '{new_id}' already exists in provider '{provider_id}'"
            )

    updated = dict(models[index])
    if context_window is not None:
        updated["context_window"] = context_window
    if max_tokens is not None:
        updated["max_tokens"] = max_tokens
    if reasoning is not None:
        updated["reasoning"] = reasoning
    if new_id != model_id:
        updated["id"] = new_id
    models[index] = updated

    merged = dict(spec)
    merged["models"] = models
    old_default = str(spec.get("default_model") or "")
    if make_default or (new_id != model_id and old_default == model_id):
        merged["default_model"] = new_id
    providers[provider_id] = merged
    data["providers"] = providers
    _write_toml(path, data)
    return updated


def update_default_model(
    path: Path, provider_id: str, old_model_id: str, new_model_id: str
) -> bool:
    """Update settings.toml when it points at a renamed model."""
    if not path.exists():
        return False
    data = read_toml(path)
    if data.get("provider") != provider_id or data.get("model") != old_model_id:
        return False
    data["model"] = new_model_id
    _write_toml(path, data)
    return True


def _configure(
    provider: str,
    *,
    base_url: str | None,
    model: str | None,
    context_window: int | None,
    max_tokens: int | None,
    reasoning: bool | None,
    api_key_env: str | None,
    api_key: str | None,
    make_default: bool,
    assume_yes: bool,
) -> None:
    models_file = models_path()
    existing = _existing_provider(models_file, provider)
    default_base = str((existing or {}).get("base_url") or _DEFAULT_BASE_URL)
    default_model = str((existing or {}).get("default_model") or "")
    if not default_model:
        default_model = str(_default_model_entry(existing).get("id") or "")
    default_key_env = str((existing or {}).get("api_key_env") or "")

    if assume_yes:
        base_url = base_url if base_url is not None else default_base
        model = model or default_model
        if not model:
            console.print("[red]--model is required with --yes[/red]")
            raise typer.Exit(code=1)
        if api_key_env is None:
            api_key_env = default_key_env or None
    else:
        # add-local lets you pick/rename the provider; edit-local is fixed
        # to its positional argument so it edits in place rather than
        # silently creating a new provider.
        provider = typer.prompt("Provider id", default=provider)
        existing = _existing_provider(models_file, provider)
        default_base = str((existing or {}).get("base_url") or _DEFAULT_BASE_URL)
        default_model = str((existing or {}).get("default_model") or "")
        if not default_model:
            default_model = str(_default_model_entry(existing).get("id") or "")
        default_key_env = str((existing or {}).get("api_key_env") or "")
        if base_url is None:
            base_url = typer.prompt("Base URL", default=default_base)
        model = model or typer.prompt(
            "Model id (see the server's /v1/models)", default=default_model
        )
        if api_key is None:
            answer = typer.prompt(
                "Paste the API key (blank if the endpoint ignores keys)",
                default="",
                show_default=False,
            ).strip()
            api_key = answer or None
        if api_key_env is None:
            answer = typer.prompt(
                "API key env var (leave blank if none)",
                default=default_key_env,
                show_default=False,
            ).strip()
            api_key_env = answer or None
        make_default = typer.confirm(
            "Set as the default provider/model?", default=make_default
        )

    assert model is not None
    base_url = (base_url or _DEFAULT_BASE_URL).strip()
    if not base_url.startswith(("http://", "https://")):
        console.print("[red]base URL must start with http:// or https://[/red]")
        raise typer.Exit(code=1)

    # Resolve defaults from the target model, not from the provider's default.
    existing = _existing_provider(models_file, provider)
    target = _find_model_entry(existing, model)
    default_context = (
        int(target.get("context_window", _DEFAULT_CONTEXT))
        if target is not None
        else _DEFAULT_CONTEXT
    )
    default_max = (
        int(target.get("max_tokens", _DEFAULT_MAX_TOKENS))
        if target is not None
        else _DEFAULT_MAX_TOKENS
    )
    default_reasoning = (
        bool(target.get("reasoning", False)) if target is not None else False
    )

    if assume_yes:
        if context_window is None:
            context_window = default_context
        if max_tokens is None:
            max_tokens = default_max
        if reasoning is None:
            reasoning = default_reasoning
    else:
        if context_window is None:
            context_window = typer.prompt(
                "Context window (tokens)", default=default_context, type=int
            )
        if max_tokens is None:
            max_tokens = typer.prompt(
                "Max output tokens", default=default_max, type=int
            )
        if reasoning is None:
            reasoning = typer.confirm(
                "Is it a reasoning model?", default=default_reasoning
            )

    assert context_window is not None and max_tokens is not None and reasoning is not None
    if context_window <= 0 or max_tokens <= 0:
        console.print("[red]context window and max tokens must be positive[/red]")
        raise typer.Exit(code=1)

    if api_key:
        _store_key(provider, api_key)

    spec = build_provider(
        provider,
        base_url=base_url,
        model_id=model,
        context_window=context_window,
        max_tokens=max_tokens,
        reasoning=reasoning,
        api_key_env=api_key_env,
    )
    merge_provider(models_file, provider, spec)
    action = "updated" if existing is not None else "wrote"
    console.print(f"{action} [bold]{models_file}[/bold] (provider '{provider}')")

    if make_default:
        settings_file = set_default(settings_path(), provider, model)
        console.print(
            f"set default in [bold]{settings_file}[/bold]: {provider}/{model}"
        )

    console.print("restart tm, then verify with: [bold]tm --list-models[/bold]")


@app.command("add")
def add_local(
    provider: str = typer.Option("local", "--provider", help="Provider id."),
    base_url: Optional[str] = typer.Option(
        None, "--base-url", help="OpenAI-compatible base URL (usually ends with /v1)."
    ),
    model: Optional[str] = typer.Option(None, "--model", help="Model id served by the endpoint."),
    context_window: Optional[int] = typer.Option(
        None, "--context-window", help="Model context window in tokens."
    ),
    max_tokens: Optional[int] = typer.Option(
        None, "--max-tokens", help="Maximum output tokens."
    ),
    reasoning: Optional[bool] = typer.Option(
        None, "--reasoning/--no-reasoning", help="Reasoning model."
    ),
    api_key_env: Optional[str] = typer.Option(
        None, "--api-key-env", help="Env var holding the key (omit for local servers)."
    ),
    api_key: Optional[str] = typer.Option(
        None, "--api-key", help="Store this API key for the provider (overrides env)."
    ),
    make_default: bool = typer.Option(
        True, "--default/--no-default", help="Also set it as the default provider/model."
    ),
    assume_yes: bool = typer.Option(
        False, "--yes", "-y", help="Do not prompt; require --model."
    ),
) -> None:
    """Add a custom OpenAI-compatible model (Ollama, LM Studio, vLLM, a hosted
    endpoint, DeepSeek, ...). Works for both local and remote base URLs.

    Re-running it for an existing provider pre-fills the current values and
    updates them in place, preserving other models and extra fields.
    """
    _configure(
        provider,
        base_url=base_url,
        model=model,
        context_window=context_window,
        max_tokens=max_tokens,
        reasoning=reasoning,
        api_key_env=api_key_env,
        api_key=api_key,
        make_default=make_default,
        assume_yes=assume_yes,
    )


@app.command("edit")
def edit_local(
    provider: str = typer.Argument("local", help="Provider id to edit."),
    base_url: Optional[str] = typer.Option(None, "--base-url", help="New base URL."),
    api_key_env: Optional[str] = typer.Option(
        None, "--api-key-env", help="Env var holding the key (empty to remove)."
    ),
    api_key: Optional[str] = typer.Option(
        None, "--api-key", help="Store this API key for the provider (overrides env)."
    ),
    default_model: Optional[str] = typer.Option(
        None, "--default-model", help="Set the provider's default model."
    ),
    make_default: bool = typer.Option(
        False,
        "--default/--no-default",
        help="Also set it as the default provider/model in settings.toml.",
    ),
    assume_yes: bool = typer.Option(
        False, "--yes", "-y", help="Do not prompt; keep values not given."
    ),
) -> None:
    """Edit provider-level fields; use `tm models edit-model` for model metadata."""
    path = models_path()
    existing = _existing_provider(path, provider)
    if existing is None:
        console.print(f"[red]provider '{provider}' is not in {path}[/red]")
        raise typer.Exit(code=1)

    if not assume_yes:
        if base_url is None:
            base_url = typer.prompt(
                "Base URL", default=str(existing.get("base_url") or _DEFAULT_BASE_URL)
            )
        if api_key_env is None:
            api_key_env = typer.prompt(
                "API key env var (leave blank if none)",
                default=str(existing.get("api_key_env") or ""),
                show_default=False,
            ).strip()
        if default_model is None:
            answer = typer.prompt(
                "Default model",
                default=str(existing.get("default_model") or ""),
            ).strip()
            default_model = answer or None
        if api_key is None:
            answer = typer.prompt(
                "Paste the API key (blank to keep current)",
                default="",
                show_default=False,
            ).strip()
            api_key = answer or None
        make_default = typer.confirm(
            "Set as the default provider/model?", default=make_default
        )

    if api_key:
        _store_key(provider, api_key)
    try:
        updated = edit_provider_entry(
            path,
            provider,
            base_url=base_url,
            api_key_env=api_key_env,
            default_model=default_model,
        )
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    if make_default:
        target = str(updated.get("default_model") or "")
        if not target:
            console.print("[red]provider has no default model[/red]")
            raise typer.Exit(code=1)
        settings_file = set_default(settings_path(), provider, target)
        console.print(
            f"set default in [bold]{settings_file}[/bold]: {provider}/{target}"
        )
    console.print(f"updated [bold]{path}[/bold] (provider '{provider}')")


@app.command("edit-model")
def edit_model(
    provider: str = typer.Argument(..., help="Provider id."),
    model: str = typer.Argument(..., help="Model id to edit."),
    context_window: Optional[int] = typer.Option(
        None, "--context-window", help="Model context window in tokens."
    ),
    max_tokens: Optional[int] = typer.Option(
        None, "--max-tokens", help="Maximum output tokens."
    ),
    reasoning: Optional[bool] = typer.Option(
        None, "--reasoning/--no-reasoning", help="Reasoning model."
    ),
    rename: Optional[str] = typer.Option(
        None, "--rename", help="Rename the model id."
    ),
    make_default: bool = typer.Option(
        False,
        "--default/--no-default",
        help="Set this model as the default provider/model.",
    ),
    assume_yes: bool = typer.Option(
        False, "--yes", "-y", help="Do not prompt; keep values not given."
    ),
) -> None:
    """Edit one model entry without changing the provider default unless --default is given."""
    path = models_path()
    existing = _existing_provider(path, provider)
    if existing is None:
        console.print(f"[red]provider '{provider}' is not in {path}[/red]")
        raise typer.Exit(code=1)
    current = _find_model_entry(existing, model)
    if current is None:
        console.print(
            f"[red]model '{model}' is not in provider '{provider}'[/red]"
        )
        raise typer.Exit(code=1)

    if not assume_yes:
        base_context = int(current.get("context_window", _DEFAULT_CONTEXT))
        base_max = int(current.get("max_tokens", _DEFAULT_MAX_TOKENS))
        base_reasoning = bool(current.get("reasoning", False))
        if context_window is None:
            context_window = typer.prompt(
                "Context window (tokens)", default=base_context, type=int
            )
        if max_tokens is None:
            max_tokens = typer.prompt(
                "Max output tokens", default=base_max, type=int
            )
        if reasoning is None:
            reasoning = typer.confirm(
                "Is it a reasoning model?", default=base_reasoning
            )
        if rename is None:
            answer = typer.prompt(
                "New model id (blank to keep)", default="", show_default=False
            ).strip()
            rename = answer or None
        make_default = typer.confirm(
            "Set as the default provider/model?", default=make_default
        )

    try:
        updated = edit_model_entry(
            path,
            provider,
            model,
            context_window=context_window,
            max_tokens=max_tokens,
            reasoning=reasoning,
            rename=rename,
            make_default=make_default,
        )
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    new_id = str(updated.get("id", model))
    if make_default:
        settings_file = set_default(settings_path(), provider, new_id)
        console.print(
            f"set default in [bold]{settings_file}[/bold]: {provider}/{new_id}"
        )
    elif new_id != model and str(existing.get("default_model") or "") == model:
        settings_file = settings_path()
        if update_default_model(settings_file, provider, model, new_id):
            console.print(
                f"updated default in [bold]{settings_file}[/bold]: {provider}/{new_id}"
            )
    console.print(
        f"updated [bold]{path}[/bold]: {provider}/{new_id} "
        f"(reasoning={str(bool(updated.get('reasoning', False))).lower()}, "
        f"context={updated.get('context_window', '?')}, "
        f"max_tokens={updated.get('max_tokens', '?')})"
    )


@app.command("sync")
def sync_models(
    provider: str = typer.Argument(..., help="Provider id to sync."),
    append: bool = typer.Option(
        False,
        "--append",
        help="Keep models the server did not return instead of mirroring its list.",
    ),
    timeout: float = typer.Option(
        _SYNC_TIMEOUT, "--timeout", help="Request timeout in seconds."
    ),
) -> None:
    """Fetch a provider's current model list and write it to models.toml.

    By default the server list replaces the built-in catalog for that provider,
    so removed/renamed models disappear from `tm --list-models`. Use --append to
    keep the old entries as well.
    """
    try:
        presets = load_presets(config_dir())
    except UserModelError as exc:
        console.print(f"[red]models.toml: {exc}[/red]")
        raise typer.Exit(code=1) from exc
    preset = presets.get(provider)
    if preset is None:
        console.print(f"[red]Unknown provider: {provider}[/red]")
        console.print(f"Known providers: {', '.join(sorted(presets))}")
        raise typer.Exit(code=1)
    if timeout <= 0:
        console.print("[red]--timeout must be positive[/red]")
        raise typer.Exit(code=1)

    try:
        entries = fetch_model_entries(preset, _provider_api_key(preset), timeout=timeout)
        model_ids = [entry["id"] for entry in entries]
        metadata = {
            str(entry["id"]): entry
            for entry in entries
            if isinstance(entry.get("reasoning"), bool)
        }
        path = sync_provider(
            models_path(),
            provider,
            model_ids,
            preset=preset,
            append=append,
            metadata=metadata,
        )
    except ModelSyncError as exc:
        console.print(f"[red]{exc}[/red]")
        if preset.api_key_env:
            console.print(f"[dim]check the key with: tm --login {provider}[/dim]")
        raise typer.Exit(code=1) from exc

    mode = "append" if append else "replace"
    console.print(
        f"synced {len(model_ids)} model(s) for '{provider}' ({mode}) into [bold]{path}[/bold]"
    )
    if metadata:
        console.print(f"reasoning metadata from server: {len(metadata)} model(s)")
    else:
        console.print(
            "server did not report reasoning metadata; existing values kept"
        )
    console.print("verify with: [bold]tm --list-models[/bold]")


@app.command("delete")
def delete_provider(
    provider: str = typer.Argument(..., help="Provider id to remove."),
    force: bool = typer.Option(False, "--force", "-f", help="Do not ask for confirmation."),
) -> None:
    """Delete a provider and clear it as the default if set."""
    path = models_path()
    if _existing_provider(path, provider) is None:
        console.print(f"[red]provider '{provider}' is not in {path}[/red]")
        raise typer.Exit(code=1)
    if not force and not typer.confirm(f"Remove provider '{provider}' from {path}?"):
        console.print("aborted")
        return
    remove_provider(path, provider)
    if clear_default_if_matches(settings_path(), provider):
        console.print(
            f"cleared default in [bold]{settings_path()}[/bold] (was provider '{provider}')"
        )
    console.print(f"removed provider '{provider}' from [bold]{path}[/bold]")


@app.command("list")
def list_local() -> None:
    """List providers and their models from models.toml."""
    path = models_path()
    if not path.exists():
        console.print("no models.toml yet (create one with `tm models add`)")
        return
    data = read_toml(path)
    providers = data.get("providers", {})
    if not isinstance(providers, dict) or not providers:
        console.print(f"no providers in {path}")
        return
    for provider_id, spec in providers.items():
        if not isinstance(spec, dict):
            continue
        base_url = spec.get("base_url", "")
        default = str(spec.get("default_model", ""))
        console.print(
            f"{provider_id} | {base_url} | default={default}", markup=False
        )
        models = spec.get("models", [])
        if not isinstance(models, list):
            continue
        for item in models:
            if not isinstance(item, dict):
                continue
            model_id = str(item.get("id", ""))
            reasoning = "true" if bool(item.get("reasoning", False)) else "false"
            context = item.get("context_window", "?")
            max_tokens = item.get("max_tokens", "?")
            marker = " [default]" if model_id == default else ""
            console.print(
                f"  {model_id} | reasoning={reasoning} | "
                f"context={context} | max_tokens={max_tokens}{marker}",
                markup=False,
            )
    console.print(f"[dim]{path}[/dim]")


__all__ = [
    "ModelSyncError",
    "add_local",
    "app",
    "build_provider",
    "clear_default_if_matches",
    "delete_provider",
    "edit_local",
    "edit_model",
    "edit_model_entry",
    "edit_provider_entry",
    "fetch_model_entries",
    "fetch_model_ids",
    "list_local",
    "merge_provider",
    "models_path",
    "remove_provider",
    "set_default",
    "settings_path",
    "sync_models",
    "sync_provider",
    "update_default_model",
]
