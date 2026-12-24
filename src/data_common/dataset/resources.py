from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any, Literal, NamedTuple

import pandas as pd
from frictionless import FrictionlessException, Package, Resource, describe
from ruamel.yaml import YAML

from data_common.db import duck_query

from .field_definitions import FieldDefinitions
from .table_management import SchemaValidator, update_table_schema

AlertColour = Literal["red", "green", "orange", "blue"]


class ResourceStatus(NamedTuple):
    """
    Pair a human-readable resource status with its display colour.
    """

    message: str
    colour: AlertColour


class MissingDescription(NamedTuple):
    """
    Identify a missing metadata field and the item it describes.
    """

    field: str
    item: str


@dataclass
class ValidationContext:
    """
    Share sibling descriptors within one validation or status pass.
    """

    resources: list[DataResource]

    @cached_property
    def package(self) -> Package:
        """
        Load Frictionless resources only when a foreign key needs them.
        """
        return Package(
            resources=[
                resource.frictionless_resource()
                for resource in self.resources
                if resource.has_resource_yaml
            ]
        )


class DataResource:
    """
    Read, validate, and rebuild one dataset resource and its YAML metadata.
    """

    def __init__(self, path: Path, definitions: FieldDefinitions | None = None) -> None:
        self.path = path
        self.definitions = definitions

    @classmethod
    def discover(cls, directory: Path) -> list[DataResource]:
        """
        Share definitions across the active data files for one operation.
        """
        definitions = FieldDefinitions.load(directory)
        return [
            cls(path, definitions)
            for pattern in ("*.csv", "*.parquet")
            for path in directory.glob(pattern)
        ]

    def field_definitions(self) -> FieldDefinitions:
        """
        Standalone resources load defaults for each operation.
        """
        return self.definitions or FieldDefinitions.load(self.path.parent)

    def frictionless_resource(self, metadata: dict[str, Any] | None = None) -> Resource:
        """
        Resolve paths relative to the source directory when validating in memory.
        """
        return Resource(
            metadata if metadata is not None else self.get_resolved_metadata(),
            basepath=str(self.path.parent),
        )

    @property
    def slug(self) -> str:
        """
        Return the resource filename stem.
        """
        return self.path.stem

    def get_order(self, native_order: int = 999) -> int:
        """
        Return the configured sheet order or the supplied default.
        """
        description = self.source_metadata()
        old_style = description.get("_sheet_order")
        if old_style is not None:
            return int(old_style)
        return int(description.get("custom", {}).get("dataset_order", native_order))

    @property
    def resource_path(self) -> Path:
        """
        Return the YAML metadata path for this resource.
        """
        return self.path.parent / f"{self.slug}.resource.yaml"

    @property
    def has_resource_yaml(self) -> bool:
        """
        Return whether YAML metadata exists for this resource.
        """
        return self.resource_path.exists()

    def validate_descriptions(self, metadata: dict[str, Any] | None = None) -> str:
        """
        Return a summary of missing resource and field descriptions.
        """
        if not self.has_resource_yaml:
            return "Missing schema"

        problems: list[MissingDescription] = []
        description = metadata if metadata is not None else self.get_resource()
        if not description["title"]:
            problems.append(MissingDescription("title", "resource"))
        if not description["description"]:
            problems.append(MissingDescription("description", "resource"))

        for field in description["schema"]["fields"]:
            if not field.get("description"):
                problems.append(MissingDescription("description", field["name"]))

        if not problems:
            return ""
        details = [f"{problem.field} for {problem.item}" for problem in problems]
        return "Missing: " + ", ".join(details)

    def get_status(self, context: ValidationContext | None = None) -> ResourceStatus:
        """
        Validate the resource and return its display status.
        """
        if not self.has_resource_yaml:
            return ResourceStatus("No resource file", "red")
        try:
            metadata = self.get_resource()
            if description_error := self.validate_descriptions(metadata):
                return ResourceStatus(description_error, "red")
            if metadata["schema"].get("foreignKeys"):
                context = context or ValidationContext(self.discover(self.path.parent))
                package = context.package
                name = metadata.get("name", self.slug)
                validation = package.get_resource(name).validate().to_dict()
            else:
                validation = self.frictionless_resource(metadata).validate().to_dict()
        except (FrictionlessException, ValueError) as error:
            return ResourceStatus(str(error), "red")
        if validation["stats"]["errors"] > 0:
            tasks = validation.get("tasks", [])
            errors = validation.get("errors", [])
            details = tasks[0].get("errors", []) if tasks else errors
            return ResourceStatus(
                str(details or "Resource validation failed"),
                "red",
            )
        return ResourceStatus("Valid resource", "green")

    def get_df(self) -> pd.DataFrame:
        """
        Load the resource into a dataframe.
        """
        if self.path.suffix == ".csv":
            return pd.read_csv(self.path)
        if self.path.suffix == ".parquet":
            return pd.read_parquet(self.path)
        raise ValueError(f"Unhandled file type {self.path.suffix}")

    def source_metadata(self) -> dict[str, Any]:
        """
        Read only local declarations so rebuilding never copies inherited defaults.
        """
        if not self.has_resource_yaml:
            return {}
        return YAML(typ="safe").load(self.resource_path)

    def get_resolved_metadata(self) -> dict[str, Any]:
        """
        Apply inherited definitions to a fresh copy of the source descriptor.
        """
        metadata = self.source_metadata()
        schema = metadata.get("schema")
        if isinstance(schema, dict) and "fields" in schema:
            definitions = self.field_definitions()
            schema["fields"] = [
                definitions.resolve(field) for field in schema["fields"]
            ]
        return metadata

    def get_resource(
        self,
        inline_data: bool = False,
        is_geodata: bool = False,
    ) -> dict[str, Any]:
        """
        Load resource YAML, optionally embedding source records as JSON.
        """
        if not self.has_resource_yaml:
            return {}

        resource = self.get_resolved_metadata()
        if inline_data:
            dataframe = self.get_df()
            if is_geodata and "geometry" in dataframe.columns:
                dataframe = dataframe.drop(columns=["geometry"])
            resource["data"] = (
                dataframe.astype(object)
                .where(dataframe.notna(), "")
                .to_dict(orient="records")
            )
            resource["format"] = "json"
            resource.pop("scheme", None)
            resource.pop("path", None)
        return resource

    def get_metadata_df(self) -> pd.DataFrame:
        """
        Return field metadata formatted for composite output.
        """
        if not self.has_resource_yaml:
            raise ValueError(
                f"Trying to get metadata for {self.slug}, but not present."
            )
        resource = self.get_resource()
        dataframe = pd.DataFrame(resource["schema"]["fields"])
        dataframe["unique"] = dataframe["constraints"].apply(
            lambda value: "Yes" if value.get("unique", False) else "No"
        )
        dataframe["options"] = dataframe["constraints"].apply(
            lambda value: ", ".join(str(item) for item in value.get("enum", []))
        )
        dataframe = dataframe.drop(columns=["constraints"]).rename(
            columns={"name": "column"}
        )
        return dataframe[
            ["column", "description", "type", "example", "unique", "options"]
        ]

    def get_schema_from_file(
        self,
        existing_schema: SchemaValidator | None,
    ) -> SchemaValidator:
        """
        Infer a resource schema while preserving compatible existing metadata.
        """
        return update_table_schema(self.path, existing_schema)

    def rebuild_yaml(
        self,
        is_geodata: bool = False,
        *,
        force_schema: bool = False,
    ) -> None:
        """
        Rebuild resource YAML while preserving existing custom values.

        An unchanged file keeps its stored schema unless force_schema asks
        for the schema to be derived from the data again.
        """
        metadata = self.rebuild_metadata(
            is_geodata=is_geodata, force_schema=force_schema
        )
        self.write_metadata(metadata)

    def rebuild_metadata(
        self, *, is_geodata: bool = False, force_schema: bool = False
    ) -> dict[str, Any]:
        """
        Refresh the source descriptor without materialising inherited defaults.
        """
        existing_description = self.source_metadata()
        current_hash = hashlib.md5(
            self.path.read_bytes(),
            usedforsecurity=False,
        ).hexdigest()
        description = existing_description or describe(self.path).to_dict()
        existing_schema = existing_description.get("schema")
        unchanged = existing_description.get("hash") == current_hash
        if unchanged and existing_schema and not force_schema:
            description["schema"] = existing_schema
        else:
            description["schema"] = self.get_schema_from_file(existing_schema)
        definitions = self.field_definitions()
        for field in description["schema"]["fields"]:
            resolved = definitions.resolve(field)
            if field.get("description") is None and resolved.get("description"):
                field.pop("description", None)
        description["path"] = self.path.name

        if is_geodata:
            for field in description["schema"]["fields"]:
                if field["name"] == "geometry":
                    field["example"] = ""

        resource = {"title": None, "description": None, "custom": {}}
        resource.update(description)

        if self.path.suffix not in {".csv", ".parquet"}:
            raise ValueError("Resource must be CSV or Parquet")

        rows = duck_query(
            "SELECT COUNT(*) FROM {{ file_path }}",
            file_path=self.path,
        ).int()
        resource["custom"]["row_count"] = rows
        resource["hash"] = current_hash

        return resource

    def write_metadata(self, resource: dict[str, Any]) -> None:
        """
        Serialise source metadata using the existing YAML compatibility rules.
        """
        yaml = YAML()
        yaml.default_flow_style = False
        with io.StringIO() as stream:
            yaml.dump(resource, stream)
            yaml_text = stream.getvalue()

        replacements = {
            ": No\n": ": 'No'\n",
            ": Yes\n": ": 'Yes'\n",
            "- No\n": "- 'No'\n",
            "- Yes\n": "- 'Yes'\n",
            "- no\n": "- 'no'\n",
            "- yes\n": "- 'yes'\n",
        }
        for source, destination in replacements.items():
            yaml_text = yaml_text.replace(source, destination)
        yaml_text = re.sub(
            r"example: (\d{2}:\d{2})",
            r'example: "\1"',
            yaml_text,
        )
        # wrapping a long value leaves a space before the line break, which
        # every consumer of the file then has to carry as trailing whitespace
        yaml_text = "".join(f"{line.rstrip()}\n" for line in yaml_text.splitlines())

        self.resource_path.write_text(yaml_text)
        print(f"Updated config for {self.slug} to {self.resource_path}")
