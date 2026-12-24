from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from ruamel.yaml import YAML

from data_common.dataset.field_definitions import (
    FieldDefinitions,
    SharedFieldDefinition,
)
from data_common.dataset.resource_management import DataPackage


@pytest.fixture
def people(model_repository: Path, monkeypatch: pytest.MonkeyPatch) -> DataPackage:
    """
    Define an identifier once and specialise it for this package.
    """
    monkeypatch.chdir(model_repository)
    package = DataPackage(model_repository / "data/packages/people")
    (package.path.parent / "shared_fields.yaml").write_text(
        """shared_fields:
  id:
    type: integer
    description: Person identifier
    constraints:
      minimum: 1
    custom:
      concept: example:person
      identifier:
        scheme: example:people
        role: subject
"""
    )
    yaml = YAML()
    metadata = yaml.load(package.datapackage_path)
    metadata["custom"]["shared_fields"] = {
        "id": {"title": "Person", "custom": {"identifier": {"role": "reference"}}}
    }
    yaml.dump(metadata, package.datapackage_path)
    path = package.path / "people.resource.yaml"
    resource = yaml.load(path)
    field = resource["schema"]["fields"][0]
    del field["description"]
    field["custom"] = {"identifier": {"role": "primary"}}
    yaml.dump(resource, path)
    package.rebuild_all_resources(force_schema=True)
    return package


def test_shared_fields_reach_all_outputs(people: DataPackage) -> None:
    """
    Keep local overrides sparse across forced builds and publish complete schemas.
    """
    people.rebuild_all_resources(force_schema=True)
    resource = people.resources()["people"]
    local = resource.source_metadata()["schema"]["fields"][0]
    assert not local.get("description")
    assert local["custom"] == {"identifier": {"role": "primary"}}
    assert "minimum" not in local["constraints"]
    assert resource.get_status().colour == "green"
    assert resource.get_metadata_df().iloc[0]["description"] == "Person identifier"
    people.build_json()
    people.build_composite_json()
    for filename in ["datapackage.json", "people.json"]:
        published = json.loads((people.build_path() / filename).read_text())
        assert "shared_fields" not in published.get("custom", {})
        field = published["resources"][0]["schema"]["fields"][0]
        assert field["title"] == "Person"
        assert field["description"] == "Person identifier"
        assert field["constraints"]["minimum"] == 1
        assert field["constraints"]["required"]
        assert field["custom"] == {
            "concept": "example:person",
            "identifier": {"scheme": "example:people", "role": "primary"},
        }


def test_reference_and_opt_out(people: DataPackage) -> None:
    """
    Inherit by explicit name, respect local overrides and isolate nested values.
    """
    definitions = FieldDefinitions.load(people.path)
    alias = {
        "name": "person_b",
        "type": "integer",
        "shared_field": "id",
        "description": "Peer",
    }
    resolved = definitions.resolve(alias)
    assert resolved["name"] == "person_b"
    assert resolved["description"] == "Peer"
    assert "shared_field" not in resolved
    assert resolved["custom"]["identifier"]["role"] == "reference"
    resolved["custom"]["identifier"]["role"] = "other"
    assert definitions.resolve(alias)["custom"]["identifier"]["role"] == "reference"
    assert definitions.resolve(
        {"name": "id", "type": "string", "shared_field": False}
    ) == {"name": "id", "type": "string"}
    with pytest.raises(ValueError, match="unknown shared_field"):
        definitions.resolve({**alias, "shared_field": "typo"})
    with pytest.raises(ValueError, match="expects integer"):
        definitions.resolve({**alias, "type": "string"})


@pytest.mark.parametrize("constraint", ["unique", "enum"])
def test_inferred_constraints_stay_local(constraint: str) -> None:
    """
    Reject repository or package defaults for data-dependent constraints.
    """
    with pytest.raises(ValidationError):
        SharedFieldDefinition(constraints={constraint: True})


def test_stored_version_freezes_definitions(people: DataPackage) -> None:
    """
    A new definition changes live validation and bump detection only.
    """
    people.store_version()
    stored = DataPackage(people.path / "versions/1.0.0")
    assert not stored.extras.shared_fields
    assert people.derive_bump_rule_from_change() is None
    previous = stored.get_current_datapackage_json()
    path = people.path.parent / "shared_fields.yaml"
    path.write_text(path.read_text().replace("Person identifier", "Person key"))
    change = people.derive_bump_rule_from_change()
    assert change and change[0] == "PATCH"
    assert (
        people.resources()["people"].get_resource()["schema"]["fields"][0][
            "description"
        ]
        == "Person key"
    )
    path.write_text(path.read_text().replace("minimum: 1", "minimum: 2"))
    assert people.resources()["people"].get_status().colour == "red"
    assert stored.resources()["people"].get_status().colour == "green"
    assert stored.get_current_datapackage_json() == previous
