from __future__ import annotations

import pytest

from data_common.dataset.version_comparison import (
    PackageSnapshot,
    VersionChange,
    VersionResource,
    compare_packages,
)


def table(name: str, *columns: str, role: str = "subject") -> VersionResource:
    """
    Describe a resource with an annotated identifier and optional other columns.
    """
    fields = [{"name": column, "type": "string"} for column in columns]
    return VersionResource.model_validate(
        {
            "name": name,
            "title": name,
            "schema": {
                "fields": [
                    {
                        "name": "id",
                        "type": "string",
                        "custom": {"identifier": {"role": role}},
                    },
                    *fields,
                ]
            },
        }
    )


def snapshot(*tables: VersionResource, version: str = "1.0.0") -> PackageSnapshot:
    """
    Compare descriptors without filesystem or version directory fixtures.
    """
    return PackageSnapshot(name="example", version=version, resources=list(tables))


@pytest.mark.parametrize(
    ("version", "severity"), [("1.0.0", "MAJOR"), ("0.5.0", "MINOR"), ("0.5", "MINOR")]
)
def test_removal_takes_precedence_over_appending_a_field(
    version: str, severity: str
) -> None:
    """
    Retain the strongest change even when the first resource only adds a column.
    """
    before = snapshot(table("people"), table("events"), version=version)
    after = snapshot(table("people", "age"), version=version)
    change = compare_packages(before, after)
    assert change is not None
    assert change.severity == severity
    assert "events" in change.message


@pytest.mark.parametrize(
    ("columns", "severity"),
    [
        (["age", "name", "city"], "MINOR"),
        (["age", "city", "name"], "MAJOR"),
        (["name", "age"], "MAJOR"),
        (["age"], "MAJOR"),
    ],
)
def test_column_order(columns: list[str], severity: str) -> None:
    """
    Allow trailing columns while protecting existing positional readers.
    """
    before = snapshot(table("people", "age", "name"))
    after = snapshot(table("people", *columns))
    change = compare_packages(before, after)
    assert change is not None and change.severity == severity


def test_message_identifies_changed_property_without_mutating_input() -> None:
    """
    Isolate a changed identifier role without printing whole metadata objects.
    """
    before = snapshot(table("people"))
    after = snapshot(table("people", role="primary"))
    original = before.as_descriptor()
    assert compare_packages(before, after) == VersionChange(
        "PATCH", "people.id: custom.identifier.role changed from subject to primary"
    )
    assert before.as_descriptor() == original


def test_addition_ignores_also_edited_resource() -> None:
    """
    Include only new resource names in the addition message.
    """
    before = snapshot(table("people"))
    after = snapshot(table("people", role="primary"), table("events"))
    assert compare_packages(before, after) == VersionChange(
        "MINOR", "New resource(s) added: events"
    )


def test_unrecognised_change_still_requires_a_decision() -> None:
    """
    Unknown properties must not be discarded by descriptor comparison.
    """
    before = snapshot(table("people"))
    after = PackageSnapshot.model_validate(
        {**before.as_descriptor(), "new_extension": True}
    )
    with pytest.raises(ValueError, match="Unclassified"):
        compare_packages(before, after)
