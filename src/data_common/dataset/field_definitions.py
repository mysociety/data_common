from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from ruamel.yaml import YAML


class SharedFieldDefinition(BaseModel):
    """
    Describe inheritable metadata. The type is an assertion about the source.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str | None = None
    description: str | None = None
    type: str | None = None
    constraints: dict[str, Any] = Field(default_factory=dict)
    custom: dict[str, Any] = Field(default_factory=dict)

    @field_validator("constraints")
    @classmethod
    def check_constraints(cls, value: dict[str, Any]) -> dict[str, Any]:
        """
        Keep data-derived constraints on individual resources.
        """
        if {"unique", "enum"}.intersection(value):
            raise ValueError("Set unique and enum on individual resources")
        return value


def merge_metadata(
    base: Mapping[str, Any], overrides: Mapping[str, Any]
) -> dict[str, Any]:
    """
    Merge nested mappings without sharing mutable values between fields.
    """
    result = deepcopy(dict(base))
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_metadata(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


class FieldDefinitions(BaseModel):
    """
    Resolve local publisher defaults without consulting a remote vocabulary.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    shared_fields: dict[str, SharedFieldDefinition] = Field(default_factory=dict)

    @classmethod
    def load(cls, directory: Path) -> FieldDefinitions:
        """
        Combine repository and package definitions. Stored versions are complete.
        """
        if directory.parent.name == "versions":
            return cls()
        yaml = YAML(typ="safe")
        path = directory.parent / "shared_fields.yaml"
        repository = (
            cls.model_validate(yaml.load(path) or {}) if path.exists() else cls()
        )
        package = directory / "datapackage.yaml"
        if not package.exists():
            return repository
        custom = yaml.load(package).get("custom") or {}
        return cls(
            shared_fields=merge_metadata(
                repository.model_dump(exclude_unset=True).get("shared_fields", {}),
                custom.get("shared_fields", {}),
            )
        )

    def resolve(self, field: Mapping[str, Any]) -> dict[str, Any]:
        """
        Resolve by exact name, explicit reference or a false opt-out.
        """
        local = dict(field)
        name = local["name"]
        reference = local.pop("shared_field", name)
        if reference is False:
            return local
        if not isinstance(reference, str) or reference not in self.shared_fields:
            if "shared_field" in field:
                raise ValueError(f"{name}: unknown shared_field {reference!r}")
            return local
        definition = self.shared_fields[reference]
        if definition.type and definition.type != local.get("type"):
            raise ValueError(
                f"{name}: shared field {reference} expects {definition.type}, found {local.get('type')}"
            )
        # Inference leaves a null placeholder for an unwritten description.
        if local.get("description") is None:
            local.pop("description", None)
        return merge_metadata(
            definition.model_dump(exclude_unset=True, exclude_none=True), local
        )

    def resolve_resource(self, path: Path) -> dict[str, Any]:
        """
        Read one descriptor and expand its fields for all downstream consumers.
        """
        resource = YAML(typ="safe").load(path)
        schema = resource.get("schema")
        if isinstance(schema, dict) and "fields" in schema:
            schema["fields"] = [self.resolve(field) for field in schema["fields"]]
        return resource
