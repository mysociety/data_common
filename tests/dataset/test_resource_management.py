from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest
from frictionless import Package
from openpyxl import load_workbook
from ruamel.yaml import YAML

from data_common.dataset.resource_management import (
    CompositeOptions,
    DataPackage,
    ValidationErrorItem,
)


def test_composite_options_are_resolved_to_a_typed_model(
    model_repository: Path,
) -> None:
    """
    Resolve all-resource defaults before composite builders consume them.
    """
    package = DataPackage(model_repository / "data" / "packages" / "people")

    options = package.get_composite_options("xlsx")

    assert isinstance(options, CompositeOptions)
    assert options.include == ["people"]
    assert options.exclude == []
    assert options.render is True


def test_package_validation_returns_named_error_records(
    model_repository: Path,
) -> None:
    """
    Return validation failures as named records rather than bare tuples.
    """
    package_path = model_repository / "data" / "packages" / "places"
    datapackage = package_path / "datapackage.yaml"
    datapackage.write_text(
        datapackage.read_text().replace(
            "description: A minimal dataset used to test defaults.\n", ""
        )
    )
    package = DataPackage(package_path)

    errors = package.validate(quiet=True)

    assert errors
    assert all(isinstance(error, ValidationErrorItem) for error in errors)


def test_rebuilding_unchanged_resource_preserves_derived_schema(
    model_repository: Path,
) -> None:
    """
    Preserve schema metadata when the resource content hash has not changed.
    """
    package = DataPackage(model_repository / "data" / "packages" / "people")
    package.rebuild_all_resources()
    resource_path = package.path / "people.resource.yaml"
    yaml = YAML()
    with resource_path.open() as stream:
        resource = yaml.load(stream)
    resource["schema"]["fields"][0]["example"] = "legacy example"
    with resource_path.open("w") as stream:
        yaml.dump(resource, stream)

    package.rebuild_all_resources()

    with resource_path.open() as stream:
        rebuilt_resource = YAML(typ="safe").load(stream)
    assert rebuilt_resource["schema"]["fields"][0]["example"] == "legacy example"


def test_legacy_row_count_does_not_bump_unchanged_data(
    model_repository: Path,
) -> None:
    """
    Ignore a legacy header-inclusive row count when the data hash is unchanged.
    """
    package = DataPackage(model_repository / "data" / "packages" / "people")
    package.rebuild_all_resources()
    package.store_version()

    stored_resource_path = package.path / "versions" / "1.0.0" / "people.resource.yaml"
    yaml = YAML()
    stored_resource = yaml.load(stored_resource_path)
    stored_resource["custom"]["row_count"] += 1
    with stored_resource_path.open("w") as stream:
        yaml.dump(stored_resource, stream)

    assert package.derive_bump_rule_from_change() is None


def test_changed_row_count_remains_a_minor_change(
    model_repository: Path,
) -> None:
    """
    Treat a genuine change in the number of data rows as a minor change.
    """
    package = DataPackage(model_repository / "data" / "packages" / "people")
    package.rebuild_all_resources()
    package.store_version()
    with (package.path / "people.csv").open("a") as stream:
        stream.write("4,Katherine,true\n")
    package.rebuild_all_resources()

    assert package.derive_bump_rule_from_change() == (
        "MINOR",
        "Change in data for resource(s): people",
    )


@pytest.mark.parametrize("names", [["A longer display name", None], [None, None], []])
def test_excel_column_widths_handle_missing_and_empty_values(
    model_repository: Path,
    monkeypatch: pytest.MonkeyPatch,
    names: list[str | None],
) -> None:
    """
    Build readable Excel sheets with missing string cells or no data rows.
    """
    configuration = model_repository / "pyproject.toml"
    configuration.write_text(
        configuration.read_text().replace(
            "[tool.dataset]\n",
            '[tool.dataset]\ncredit_url = "https://example.test/survey"\n',
        )
    )
    monkeypatch.chdir(model_repository)
    package = DataPackage(model_repository / "data" / "packages" / "people")
    pd.DataFrame(
        {
            "id": list(range(1, len(names) + 1)),
            "name": pd.Series(names, dtype="str"),
            "active": [True] * len(names),
        }
    ).to_csv(package.path / "people.csv", index=False)
    package.rebuild_all_resources()

    package.build_excel()

    workbook = load_workbook(package.build_path() / "people.xlsx")
    try:
        sheet = workbook["people"]
        assert sheet["B1"].value == "name"
        assert sheet.max_row == len(names) + 1
        expected_width = max([len("name"), *(len(name) for name in names if name)]) + 4
        assert sheet.column_dimensions["B"].width >= expected_width
        for row, name in enumerate(names, start=2):
            assert sheet.cell(row=row, column=2).value == name
    finally:
        workbook.close()


def test_composite_json_supports_nullable_numeric_and_boolean_columns(
    model_repository: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Export nullable extension values without inserting strings into typed arrays.
    """
    monkeypatch.chdir(model_repository)
    package = DataPackage(model_repository / "data/packages/people")
    pd.DataFrame(
        {
            "term": pd.Series([7, None, 0], dtype="Int64"),
            "active": pd.Series([True, None, False], dtype="boolean"),
            "amount": pd.Series([1.25, None, 0.0], dtype="Float64"),
            "name": pd.Series(["Senedd", None, ""], dtype="string"),
        }
    ).to_parquet(package.path / "nullable.parquet", index=False)
    package.rebuild_all_resources()

    package.build_composite_json()

    output = json.loads((package.build_path() / "people.json").read_text())
    resource = next(item for item in output["resources"] if item["name"] == "nullable")
    assert resource["data"] == [
        {"term": 7, "active": True, "amount": 1.25, "name": "Senedd"},
        {"term": "", "active": "", "amount": "", "name": ""},
        {"term": 0, "active": False, "amount": 0.0, "name": ""},
    ]
    assert type(resource["data"][0]["term"]) is int
    assert type(resource["data"][0]["active"]) is bool


def test_composite_json_preserves_dates_and_timestamps(
    model_repository: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Date bounds must reach JSON consumers instead of silently becoming null.
    """
    from datetime import date, datetime, timezone

    monkeypatch.chdir(model_repository)
    package = DataPackage(model_repository / "data/packages/people")
    pd.DataFrame(
        {
            "valid_until": [date(2026, 4, 8), None],
            "captured_at": [datetime(2026, 11, 11, 6, 17, tzinfo=timezone.utc), None],
        }
    ).to_parquet(package.path / "dates.parquet", index=False)
    (package.path / "dates.resource.yaml").write_text(
        "name: dates\npath: dates.parquet\nformat: parquet\n"
        "schema:\n  fields:\n  - name: valid_until\n    type: date\n"
        "  - name: captured_at\n    type: datetime\n"
    )

    package.build_composite_json()

    output = json.loads((package.build_path() / "people.json").read_text())
    resource = next(item for item in output["resources"] if item["name"] == "dates")
    assert resource["data"] == [
        {"valid_until": "2026-04-08", "captured_at": "2026-11-11T06:17:00+00:00"},
        {"valid_until": "", "captured_at": ""},
    ]


@pytest.mark.parametrize("force", [True, False])
def test_published_schema_retains_keys_and_custom_metadata(
    model_repository: Path, monkeypatch: pytest.MonkeyPatch, force: bool
) -> None:
    """
    Preserve declarations on unchanged forced builds and after adding data.
    """
    monkeypatch.chdir(model_repository)
    package = DataPackage(model_repository / "data/packages/people")
    package.rebuild_all_resources()
    package.store_version()
    path = package.path / "people.resource.yaml"
    yaml = YAML()
    resource = yaml.load(path)
    schema = resource["schema"]
    schema["primaryKey"] = "id"
    schema["foreignKeys"] = [
        {"fields": "id", "reference": {"resource": "", "fields": "id"}}
    ]
    field = schema["fields"][0]
    field["custom"] = {
        "identifier": {"scheme": "example:person", "role": "primary"},
        "note": "keep",
    }
    field["example"] = "stale"
    schema["fields"].reverse()
    yaml.dump(resource, path)
    if not force:
        with (package.path / "people.csv").open("a") as stream:
            stream.write("4,Katherine,true\n")
    package.rebuild_all_resources(force_schema=force)
    package.build_json()
    published = json.loads((package.build_path() / "datapackage.json").read_text())
    result = published["resources"][0]["schema"]
    assert result["primaryKey"] == "id"
    assert result["foreignKeys"] == schema["foreignKeys"]
    assert result["fields"][0]["custom"] == field["custom"]
    assert result["fields"][0]["constraints"]["required"]
    assert result["fields"][0]["example"] != "stale"
    assert "custom" not in result["fields"][1]
    if force:
        assert package.derive_bump_rule_from_change() == (
            "PATCH",
            "people: primaryKey changed",
        )


def test_validate_lookup_in_package_context(model_repository: Path) -> None:
    """
    Resolve sibling references and reject a value absent from the parent.
    """
    package = DataPackage(model_repository / "data/packages/people")
    lookup = package.path / "attendance.csv"
    lookup.write_text("person\n1\n")
    package.rebuild_all_resources()
    yaml = YAML()
    resource = package.resources()["attendance"]
    metadata = yaml.load(resource.resource_path)
    metadata.update(title="Attendance", description="One person attending.")
    schema = metadata["schema"]
    schema["fields"][0]["description"] = "Person attending"
    schema["fields"][0].pop("constraints")
    schema["foreignKeys"] = [
        {"fields": "person", "reference": {"resource": "people", "fields": "id"}}
    ]
    yaml.dump(metadata, resource.resource_path)
    (package.path / "orphan.resource.yaml").write_text("name: [invalid")
    assert resource.get_status().colour == "green"
    second = package.path / "bookings.csv"
    second.write_text(lookup.read_text())
    metadata.update(name="bookings", path=second.name)
    yaml.dump(metadata, second.with_suffix(".resource.yaml"))
    with (
        patch("data_common.dataset.resources.Package", wraps=Package) as factory,
        patch.object(DataPackage, "test_package", return_value=True),
    ):
        assert not package.validate()
        factory.assert_called_once()
        package.print_status()
        assert factory.call_count == 2
    lookup.write_text("person\n999\n")
    assert resource.get_status().colour == "red"


def test_query_recipe_change_is_publishable(model_repository: Path) -> None:
    """
    Allow a publisher to improve query examples without changing any rows.
    """
    package = DataPackage(model_repository / "data/packages/people")
    package.rebuild_all_resources()
    package.store_version()
    yaml = YAML()
    data = yaml.load(package.datapackage_path)
    data["custom"]["recipes"] = [
        {"question": "How many people?", "sql": "SELECT count(*) FROM people"}
    ]
    yaml.dump(data, package.datapackage_path)
    assert package.derive_bump_rule_from_change() == ("PATCH", "Query recipes changed")


def test_rebuild_rejects_missing_key_columns(model_repository: Path) -> None:
    """
    A renamed column must not silently break a declared composite key.
    """
    package = DataPackage(model_repository / "data/packages/people")
    resource = package.resources()["people"]
    yaml = YAML()
    metadata = yaml.load(resource.resource_path)
    metadata["schema"]["primaryKey"] = ["id", "former_name"]
    yaml.dump(metadata, resource.resource_path)
    with pytest.raises(ValueError, match="former_name"):
        package.rebuild_all_resources(force_schema=True)


def test_download_guidance_is_a_patch(model_repository: Path) -> None:
    """
    Treat changes to table selection guidance as documentation updates.
    """
    package = DataPackage(model_repository / "data/packages/people")
    package.rebuild_all_resources()
    package.store_version()
    path = package.path / "people.resource.yaml"
    yaml = YAML()
    resource = yaml.load(path)
    resource["custom"]["use_for"] = ["Find people"]
    yaml.dump(resource, path)
    assert package.derive_bump_rule_from_change() == (
        "PATCH",
        "people: download guidance changed",
    )


def test_auto_ban_reports_detected_change(model_repository: Path) -> None:
    """
    Show the detected reason even when no changelog message was supplied.
    """
    package = DataPackage(model_repository / "data/packages/people")
    with patch.object(
        DataPackage,
        "derive_bump_rule_from_change",
        return_value=("MAJOR", "Removed age"),
    ):
        with pytest.raises(ValueError, match="MAJOR.*Removed age"):
            package.bump_version_on_rule("AUTO", "", auto_ban=["MAJOR"])
