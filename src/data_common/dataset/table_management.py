from __future__ import annotations

import datetime
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypedDict

import numpy as np
import pandas as pd
from pandas.io.json import build_table_schema

from .schema_models import (
    INFERRED_CONSTRAINTS,
    FieldConstraints,
    FieldSchema,
    TableSchema,
)


class TypedFieldSchema(TypedDict):
    name: str
    type: str
    example: str | int | float
    constraints: dict[str, Any]
    description: str | None


class InferredSchema(TypedDict):
    """
    Mutable pandas output before publisher annotations are applied.
    """

    fields: list[TypedFieldSchema]


NON_SCALAR_TYPES = (list, tuple, set, dict, np.ndarray)


def expand_array(series: pd.Series) -> pd.Series:
    """
    This function takes in a series and returns a new series where any arrays have been expanded into separate rows.
    """
    # if any values are an np.ndarray - we need to convert them to a string to avoid a TypeError
    if any(isinstance(x, (list, tuple, np.ndarray)) for x in series):
        return series.apply(str)  # type: ignore
    return series


def refine_object_field_type(series: pd.Series, inferred_type: str) -> str:
    """
    Correct the field type pandas infers for an object-dtype column.

    build_table_schema derives types from the dtype alone, so every
    object-dtype column is reported as "string". Validation reads the file
    natively and sees the real Python values, so a column holding lists or
    booleans is then rejected against a "string" field. Frictionless has no
    type that accepts a numpy array - "array" and "object" both refuse one -
    so non-scalar columns are described as "any".
    """
    if inferred_type != "string":
        return inferred_type

    values = series.dropna()
    if values.empty:
        return inferred_type

    if any(isinstance(value, NON_SCALAR_TYPES) for value in values):
        return "any"
    if all(isinstance(value, (bool, np.bool_)) for value in values):
        return "boolean"
    return inferred_type


def is_unique(series: pd.Series) -> bool:
    """
    This function takes in a series and returns a boolean of whether or not all the values in the series are unique.
    """

    return len(series) == len(expand_array(series).astype(str).unique())


def get_example(series: pd.Series) -> str | int | float:
    try:
        str_series = series.dropna().apply(str)
        item = sorted(str_series)
    except ValueError:
        item = series
    if len(item) == 0:
        return ""
    if isinstance(item, dict):
        return str(item)
    if isinstance(item, pd.Series):
        item = item.iloc[0]
    else:
        item = str(item[0])
    if isinstance(item, bool):
        return str(item)
    if isinstance(item, float):
        return float(item)
    if isinstance(item, int):
        return int(item)
    return str(item)


class EnumPlaceholder:
    def __init__(self, func: Callable[[pd.Series], list]) -> None:
        self.func = func

    def process(self, series: pd.Series) -> list:
        return self.func(series)


class Schema:
    USE_UNIQUE = EnumPlaceholder(lambda series: series.unique().tolist())

    @classmethod
    def enhance_field(
        cls,
        df: pd.DataFrame,
        field: TypedFieldSchema,
        descriptions: dict[str, str],
        enums: dict[str, Any],
    ) -> TypedFieldSchema:
        col = df[field["name"]]
        field["type"] = refine_object_field_type(col, field["type"])
        field["description"] = descriptions.get(field["name"], None)
        # a uniqueness constraint on a non-scalar column cannot be enforced:
        # validation keys cells by value, and a numpy array is unhashable.
        unique = False if field["type"] == "any" else is_unique(col)
        field["constraints"] = {"unique": unique}
        if (example := get_example(col)) is not None:
            field["example"] = example
        if field["name"] in enums:
            enum_value = enums[field["name"]]
            if isinstance(enum_value, list):
                field["constraints"]["enum"] = enum_value
            if isinstance(enum_value, EnumPlaceholder):
                field["constraints"]["enum"] = enum_value.process(col)
            if isinstance(field["constraints"]["enum"], list):
                # sort the enum values
                field["constraints"]["enum"] = [
                    x for x in field["constraints"]["enum"] if x is not None
                ]
                if field["type"] in {"string", "date"}:
                    field["constraints"]["enum"] = [
                        str(x) for x in field["constraints"]["enum"]
                    ]

                field["constraints"]["enum"] = sorted(field["constraints"]["enum"])
        return field

    @classmethod
    def get_table_schema(
        cls,
        df: pd.DataFrame,
        descriptions: dict[str, str] | None = None,
        *,
        enums: dict[str, EnumPlaceholder | list[Any]] | None = None,
    ) -> InferredSchema:
        """
        Produce a table data schema for the dataframe
        https://specs.frictionlessdata.io/table-schema/
        """
        descriptions = descriptions or {}
        enums = enums or {}
        data: InferredSchema = build_table_schema(df, index=False, version=False)  # type: ignore
        for field in data["fields"]:
            col = df[field["name"]]
            if field["type"] == "string" and cls.is_date_column(col):
                field["type"] = "date"
        data["fields"] = [
            cls.enhance_field(df, field, descriptions, enums)
            for field in data["fields"]
        ]
        return data

    @staticmethod
    def is_date_column(series: pd.Series) -> bool:
        """
        Returns True if a string-typed Series actually contains datetime.date
        objects (as happens when pandas reads a date32 parquet column with nulls).
        """
        non_null = series.dropna()
        if len(non_null) == 0:
            return False
        return isinstance(non_null.iloc[0], datetime.date) and not isinstance(
            non_null.iloc[0], datetime.datetime
        )


def update_table_schema(
    path: Path, existing_schema: dict[str, Any] | None
) -> dict[str, Any]:
    """
    Reconcile a CSV or Parquet schema and return a serialisable descriptor.
    """
    if path.suffix == ".csv":
        df = pd.read_csv(path)
    elif path.suffix == ".parquet":
        df = pd.read_parquet(path)
    else:
        raise ValueError(f"Unsupported file type {path.suffix}")

    schema = infer_table_schema(df)
    if existing_schema:
        schema = preserve_field_metadata(
            schema, TableSchema.model_validate(existing_schema)
        )
    validate_key_columns(schema, path)
    return schema.as_descriptor()


def infer_table_schema(df: pd.DataFrame) -> TableSchema:
    """
    Infer enums only for low-cardinality scalar columns without missing values.
    """
    enums: dict[str, EnumPlaceholder | list[Any]] = {
        str(name): Schema.USE_UNIQUE
        for name, column in df.items()
        if not column.isna().any()
        and not any(isinstance(value, NON_SCALAR_TYPES) for value in column)
        and column.astype(str).nunique() < 15
    }
    return TableSchema.model_validate(Schema.get_table_schema(df, enums=enums))


def preserve_field_metadata(
    inferred: TableSchema, existing: TableSchema
) -> TableSchema:
    """
    Retain publisher annotations by column name in the new data order.
    """
    previous = existing.fields_by_name
    fields: list[FieldSchema] = []
    for field in inferred.fields:
        old = previous.get(field.name)
        if old is None:
            fields.append(field)
            continue
        constraints = old.constraints.model_dump(
            exclude_unset=True, exclude=set(INFERRED_CONSTRAINTS)
        )
        constraints.update(field.constraints.as_descriptor())
        fields.append(
            old.model_copy(
                update={
                    "type": field.type,
                    "example": field.example,
                    "constraints": FieldConstraints.model_validate(constraints),
                }
            )
        )
    return existing.model_copy(update={"fields": fields})


def validate_key_columns(schema: TableSchema, path: Path) -> None:
    """
    Reject references to local columns lost during schema inference.
    """
    names = schema.fields_by_name.keys()
    keys = [key.fields for key in schema.foreign_keys]
    if schema.primary_key is not None:
        keys.append(schema.primary_key)
    for key in keys:
        columns = [key] if isinstance(key, str) else key
        missing = set(columns).difference(names)
        if missing:
            raise ValueError(
                f"{path.name} key references missing columns: {sorted(missing)}"
            )
