# Responsibility: Declare how this process reports on itself - log shape and tracing.
# (The optional Langfuse sink reads its keys from settings/providers.py, its one reader.)
# Owns: ObservabilitySettings, built once from the catalogue's declared defaults.
# Boundaries: reporting only; it changes no product behaviour and gates no data.
from __future__ import annotations

from dataclasses import dataclass

from meshpipeline.settings.env import bool_env, optional_env


@dataclass(frozen=True)
class ObservabilitySettings:
    log_level: str
    log_json: bool
    traces_enabled: bool
    traces_exporter: str
    service_name: str


def load_observability() -> ObservabilitySettings:
    return ObservabilitySettings(
        log_level=optional_env("LOG_LEVEL", "INFO").strip().upper(),
        log_json=optional_env("LOG_FORMAT", "").strip().lower() == "json",
        traces_enabled=bool_env("OTEL_TRACES_ENABLED", "false"),
        traces_exporter=optional_env("OTEL_TRACES_EXPORTER", "otlp").strip().lower(),
        service_name=optional_env("OTEL_SERVICE_NAME", "mesh-api"),
    )
