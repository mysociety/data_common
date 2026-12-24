from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

INFERRED_CONSTRAINTS = frozenset({"unique", "enum"})
KeyColumns = str | list[str]


class Descriptor(BaseModel):
    """
    Preserve publisher extensions and the distinction between defaults and omissions.
    """

    model_config = ConfigDict(extra="allow", frozen=True)

    def as_descriptor(self) -> dict[str, Any]:
        """
        Use Frictionless property names at file and public API boundaries.
        """
        return self.model_dump(by_alias=True, exclude_unset=True)


class ForeignKeyReference(Descriptor):
    """
    An empty resource name refers to the table containing the key.
    """

    resource: str = ""
    fields: KeyColumns


class ForeignKey(Descriptor):
    """
    Connect one or more local columns to a reference.
    """

    fields: KeyColumns
    reference: ForeignKeyReference


class FieldConstraints(Descriptor):
    """
    Carry inferred constraints alongside publisher-defined validation rules.
    """

    unique: bool = False
    required: bool = False
    enum: list[Any] = Field(default_factory=list)


class FieldCustom(Descriptor):
    """
    Keep publisher-specific annotations independent of any one vocabulary.
    """

    concept: str | None = None
    identifier: Any = None


class FieldSchema(Descriptor):
    """
    Represent a source or resolved field, including optional local overrides.
    """

    name: str
    type: str = "string"
    title: str | None = None
    description: str | None = ""
    example: Any = None
    constraints: FieldConstraints = Field(default_factory=FieldConstraints)
    custom: FieldCustom = Field(default_factory=FieldCustom)
    shared_field: str | Literal[False] | None = None


class TableSchema(Descriptor):
    """
    Describe ordered columns and their relationships.
    """

    fields: list[FieldSchema] = Field(default_factory=list)
    primary_key: KeyColumns | None = Field(default=None, alias="primaryKey")
    foreign_keys: list[ForeignKey] = Field(default_factory=list, alias="foreignKeys")

    @property
    def fields_by_name(self) -> dict[str, FieldSchema]:
        """
        Index columns for reconciliation and comparison in declaration order.
        """
        return {field.name: field for field in self.fields}


class ResourceCustom(Descriptor):
    """
    Describe a table's purpose and row count.
    """

    row_count: int | None = None
    dataset_order: int | None = None
    use_for: list[str] = Field(default_factory=list)


class ResourceMetadata(Descriptor):
    """
    Describe a table before or after its file path is inferred.
    """

    name: str
    title: str | None = ""
    description: str | None = ""
    custom: ResourceCustom = Field(default_factory=ResourceCustom)
    resource_schema: TableSchema = Field(default_factory=TableSchema, alias="schema")

    @property
    def schema(self) -> TableSchema:
        """
        Expose the table schema under its descriptor name.
        """
        return self.resource_schema
