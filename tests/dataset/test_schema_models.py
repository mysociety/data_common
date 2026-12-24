from __future__ import annotations

import pytest
from pydantic import ValidationError

from data_common.dataset.schema_models import ResourceMetadata
from data_common.dataset.site.models import (
    PublishedField,
    PublishedResource,
    PublishedSchema,
)


def test_preserve_descriptor_extensions_and_omitted_defaults() -> None:
    """
    Use the same typed schema in publication and site import without injecting defaults.
    """
    data = {
        "name": "visits",
        "path": "visits.csv",
        "_sheet_order": 2,
        "schema": {
            "fields": [
                {
                    "name": "person",
                    "custom": {"identifier": {"scheme": "example"}, "extra": 42},
                },
                {
                    "name": "year",
                    "type": "integer",
                    "constraints": {"minimum": 1990},
                    "format": "default",
                },
            ],
            "primaryKey": ["person", "year"],
            "foreignKeys": [
                {
                    "fields": "person",
                    "reference": {"resource": "people", "fields": "id"},
                }
            ],
            "missingValues": [""],
        },
    }
    source = ResourceMetadata.model_validate(data)
    assert source.schema.foreign_keys[0].reference.resource == "people"
    assert source.schema.primary_key == ["person", "year"]
    assert source.as_descriptor() == data
    published = PublishedResource.model_validate(source.as_descriptor())
    assert isinstance(published.schema, PublishedSchema)
    assert isinstance(published.schema.fields_by_name["person"], PublishedField)
    assert published.as_descriptor() == data


def test_only_published_resources_require_a_path() -> None:
    """
    Allow a minimal source before its first build.
    """
    source = ResourceMetadata(name="visits")
    assert source.as_descriptor() == {"name": "visits"}
    with pytest.raises(ValidationError, match="path"):
        PublishedResource.model_validate(source.as_descriptor())
