"""
Configuration resolution with provenance — NF-061 / CFG-01.

CFG-01: Every resolved value carries its source (DEFAULT, FILE, ENVIRONMENT,
  or OPTION/command-line).  Secret values are never included in origin reports
  or log output.  When two sources conflict on a policy-type setting, the
  more restrictive value wins.  An optional integration being absent does not
  raise an error — it resolves to None with source DEFAULT.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Config source precedence (CFG-01)
# ---------------------------------------------------------------------------


class ConfigSource(str, enum.Enum):
    """
    CFG-01: where a configuration value came from.
    Higher-ordinal values take precedence (OPTION wins over everything).
    """

    DEFAULT = "default"
    FILE = "file"
    ENVIRONMENT = "environment"
    OPTION = "option"


_PRECEDENCE: Dict[ConfigSource, int] = {
    ConfigSource.DEFAULT: 0,
    ConfigSource.FILE: 1,
    ConfigSource.ENVIRONMENT: 2,
    ConfigSource.OPTION: 3,
}


# ---------------------------------------------------------------------------
# Config entry
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConfigEntry:
    """CFG-01: one resolved config value with its origin."""

    key: str
    value: Any
    source: ConfigSource
    is_secret: bool = False


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class MissingRequiredConfigError(Exception):
    """CFG-01: raised when a required (non-optional) config key is missing."""


# ---------------------------------------------------------------------------
# Config resolver (CFG-01)
# ---------------------------------------------------------------------------


# Keys that are considered policy-type — when two sources conflict, the more
# restrictive (lower) value wins rather than the higher-precedence source.
_POLICY_KEYS: FrozenSet[str] = frozenset([
    "max_concurrent_jobs",
    "rate_limit",
    "allowed_destinations",
    "retention_days",
])

# Keys whose values must never appear in origin reports.
_SECRET_KEYS: FrozenSet[str] = frozenset([
    "api_key",
    "secret_key",
    "password",
    "token",
    "credentials",
])


class ConfigResolver:
    """
    CFG-01: resolves configuration with explicit precedence:
      OPTION > ENVIRONMENT > FILE > DEFAULT.

    For policy keys, the more restrictive (numerically lower) value wins,
    regardless of source precedence.

    Secret keys are never included in origin reports.
    Optional integration keys resolve to None without raising.
    """

    def __init__(self) -> None:
        # source → {key → value}
        self._layers: Dict[ConfigSource, Dict[str, Any]] = {
            ConfigSource.DEFAULT: {},
            ConfigSource.FILE: {},
            ConfigSource.ENVIRONMENT: {},
            ConfigSource.OPTION: {},
        }
        self._optional_keys: FrozenSet[str] = frozenset()

    def set_optional_keys(self, keys: FrozenSet[str]) -> None:
        """Mark keys as optional — absent value resolves to None, not an error."""
        self._optional_keys = keys

    def set_defaults(self, defaults: Dict[str, Any]) -> None:
        self._layers[ConfigSource.DEFAULT].update(defaults)

    def load_file(self, config: Dict[str, Any]) -> None:
        self._layers[ConfigSource.FILE].update(config)

    def load_environment(self, env: Dict[str, Any]) -> None:
        self._layers[ConfigSource.ENVIRONMENT].update(env)

    def load_options(self, opts: Dict[str, Any]) -> None:
        self._layers[ConfigSource.OPTION].update(opts)

    def resolve(self, key: str) -> ConfigEntry:
        """
        CFG-01: returns the winning value with its source.

        For policy keys, the more restrictive (lower numeric) value wins.
        For regular keys, the highest-precedence source wins.
        """
        is_secret = key in _SECRET_KEYS
        candidates: List[Tuple[ConfigSource, Any]] = [
            (src, self._layers[src][key])
            for src in ConfigSource
            if key in self._layers[src]
        ]

        if not candidates:
            if key in self._optional_keys:
                return ConfigEntry(key=key, value=None, source=ConfigSource.DEFAULT, is_secret=is_secret)
            raise MissingRequiredConfigError(f"config key '{key}' is missing and not optional")

        if key in _POLICY_KEYS:
            # CFG-01: restrictive policy prevails — pick the lowest (most restrictive) value
            winning = min(candidates, key=lambda c: c[1])
            return ConfigEntry(key=key, value=winning[1], source=winning[0], is_secret=is_secret)

        # CFG-01: highest-precedence source wins (OPTION > ENVIRONMENT > FILE > DEFAULT)
        winning = max(candidates, key=lambda c: _PRECEDENCE[c[0]])
        return ConfigEntry(key=key, value=winning[1], source=winning[0], is_secret=is_secret)

    def get_all_origins(self) -> Tuple[ConfigEntry, ...]:
        """
        CFG-01: returns all known keys with their resolved source.

        Secret keys are EXCLUDED — their origin is recorded but their value
        is never returned in this report.
        """
        all_keys = set()
        for layer in self._layers.values():
            all_keys.update(layer.keys())

        entries = []
        for key in sorted(all_keys):
            if key in _SECRET_KEYS:
                # CFG-01: secret values never appear in origin reports
                continue
            try:
                entry = self.resolve(key)
            except MissingRequiredConfigError:
                continue
            entries.append(entry)
        return tuple(entries)

    def optional_absent_is_none(self, key: str) -> Optional[Any]:
        """
        CFG-01: safe accessor for optional integration keys.
        Returns None without raising if the key is missing.
        """
        try:
            entry = self.resolve(key)
            return entry.value
        except MissingRequiredConfigError:
            return None
