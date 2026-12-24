from __future__ import annotations

from functools import cached_property
from typing import Any, Literal, NamedTuple

from pydantic import Field

from .package_models import DataPackageExtras
from .schema_models import Descriptor, ResourceMetadata
from .version_management import parse_semver

VersionRule = Literal["INITIAL", "MAJOR", "MINOR", "PATCH"]


class VersionChange(NamedTuple):
    """
    Pair the suggested increment with its changelog message.
    """

    severity: VersionRule
    message: str


class VersionResource(ResourceMetadata):
    """
    Include file identity and ordering when comparing two resolved resources.
    """

    sheet_order: int | None = Field(default=None, alias="_sheet_order")
    hash: str | None = None


class PackageSnapshot(Descriptor):
    """
    Index a resolved descriptor for comparison without changing publication data.
    """

    name: str
    version: str
    resources: list[VersionResource]
    custom: DataPackageExtras = Field(default_factory=DataPackageExtras)

    @cached_property
    def by_name(self) -> dict[str, VersionResource]:
        """
        Preserve resource order while indexing by resource name.
        """
        return {resource.name: resource for resource in self.resources}

    def comparable_metadata(self) -> dict[str, Any]:
        """
        Exclude build settings and legacy header-inclusive row counts.
        """
        return self.model_dump(
            by_alias=True,
            exclude_unset=True,
            exclude={
                "custom": True,
                "resources": {"__all__": {"custom": {"row_count"}}},
            },
        )


def compare_structure(old: VersionResource, new: VersionResource) -> str | None:
    """
    Identify breaking changes to existing columns before considering additions.
    """
    previous = old.schema.fields_by_name
    current = new.schema.fields_by_name
    removed = [name for name in previous if name not in current]
    if removed:
        return f"Existing resource field(s) removed: {','.join(removed)}"
    changed = [
        name for name, field in previous.items() if field.type != current[name].type
    ]
    if changed:
        return f"Existing resource field(s) type changed: {','.join(changed)}"
    if list(current)[: len(previous)] != list(previous):
        return f"Existing columns reordered or shifted in resource {old.name}"
    return None


def compare_data(
    previous: PackageSnapshot, current: PackageSnapshot
) -> VersionChange | None:
    """
    Ignore row-count differences for identical files, including legacy counts.
    """
    resources = current.by_name
    changed = [r for r in previous.resources if r.hash != resources[r.name].hash]
    resized = [
        r.name
        for r in changed
        if r.custom.row_count != resources[r.name].custom.row_count
    ]
    if resized:
        return VersionChange(
            "MINOR", f"Change in data for resource(s): {','.join(resized)}"
        )
    if changed:
        names = ",".join(r.name for r in changed)
        return VersionChange("PATCH", f"Minor change in data for resource(s): {names}")
    return None


def describe_change(label: str, before: Any, after: Any) -> str:
    """
    Name the changed property when only one nested leaf differs.
    """
    if isinstance(before, dict) and isinstance(after, dict):
        keys = [
            key
            for key in before.keys() | after.keys()
            if before.get(key) != after.get(key)
        ]
        if len(keys) == 1:
            key = keys[0]
            return describe_change(f"{label}.{key}", before.get(key), after.get(key))
        return f"{label} changed"
    return f"{label} changed from {before} to {after}"


def compare_resource_metadata(old: VersionResource, new: VersionResource) -> str | None:
    """
    Report the first descriptive change using the resource and field names.
    """
    for key in ("title", "description", "keywords"):
        before, after = getattr(old, key, None), getattr(new, key, None)
        if before != after:
            return describe_change(f"{old.name}: {key}", before, after)
    if (
        old.sheet_order != new.sheet_order
        or old.custom.dataset_order != new.custom.dataset_order
    ):
        return f"Sheet order changed for resource {old.title or old.name}"
    if old.custom.use_for != new.custom.use_for:
        return f"{old.name}: download guidance changed"
    if old.schema.primary_key != new.schema.primary_key:
        return f"{old.name}: primaryKey changed"
    if old.schema.foreign_keys != new.schema.foreign_keys:
        return f"{old.name}: foreignKeys changed"
    fields = new.schema.fields_by_name
    for field in old.schema.fields:
        before = field.as_descriptor()
        after = fields[field.name].as_descriptor()
        for key in ("description", "example", "custom", "title", "constraints"):
            if before.get(key) != after.get(key):
                return describe_change(
                    f"{old.name}.{field.name}: {key}", before.get(key), after.get(key)
                )
    return None


def compare_packages(
    previous: PackageSnapshot, current: PackageSnapshot
) -> VersionChange | None:
    """
    Prefer breaking changes across the whole package, then additions, then patches.
    """
    version = parse_semver(
        current.version + ".0" if current.version.count(".") == 1 else current.version
    )
    breaking: VersionRule = "MINOR" if version and version["major"] == "0" else "MAJOR"
    for key in ("name", "identifier", "licenses"):
        before, after = getattr(previous, key, None), getattr(current, key, None)
        if before != after:
            label = "License" if key == "licenses" else f"Datapackage {key}"
            return VersionChange(breaking, describe_change(label, before, after))

    resources = current.by_name
    appended: list[str] = []
    for old in previous.resources:
        new = resources.get(old.name)
        if new is None:
            return VersionChange(
                breaking, f"Existing resource {old.title} renamed or deleted"
            )
        if message := compare_structure(old, new):
            return VersionChange(breaking, message)
        appended.extend(
            field.name for field in new.schema.fields[len(old.schema.fields) :]
        )
    if appended:
        return VersionChange(
            "MINOR", f"New field(s) added to end of resource: {','.join(appended)}"
        )
    existing = previous.by_name
    added = [name for name in resources if name not in existing]
    if added:
        return VersionChange("MINOR", f"New resource(s) added: {','.join(added)}")
    if change := compare_data(previous, current):
        return change

    for key in ("title", "description", "keywords", "sources", "contributors"):
        before, after = getattr(previous, key, None), getattr(current, key, None)
        if before != after:
            return VersionChange("PATCH", f"{key} changed from '{before}' to '{after}'")
    for old in previous.resources:
        if message := compare_resource_metadata(old, resources[old.name]):
            return VersionChange("PATCH", message)
    if previous.custom.recipes != current.custom.recipes:
        return VersionChange("PATCH", "Query recipes changed")
    if previous.comparable_metadata() != current.comparable_metadata():
        raise ValueError("Unclassified descriptor change. Specify a version manually.")
    return None
