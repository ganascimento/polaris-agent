"""Generic ORM Model ↔ domain entity mapper.

Validates field alignment between a SQLAlchemy `Model` and a dataclass
`entity` at import time. Misalignment raises `MappingError` immediately,
before any query runs. Conversion is bidirectional.

Example:

    @dataclass
    class Invoice:
        id: str
        card_id: str
        total_value: Decimal
        status: InvoiceStatus

    class InvoiceMapper(Mapper[CreditCardInvoiceModel, Invoice]):
        model = CreditCardInvoiceModel
        entity = Invoice
        relationships = {"lines": InvoiceLineMapper}
        ignore_columns = frozenset({"ingested_at"})

    entity = InvoiceMapper.to_entity(row)
    row = InvoiceMapper.to_model(entity, row=existing_row)
"""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from types import UnionType
from typing import Any, ClassVar, Generic, TypeVar, Union, get_args, get_origin, get_type_hints

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import NoInspectionAvailable

from polaris.infra.db.base import Base


class MappingError(Exception):
    """Raised when a Mapper subclass declares an incompatible Model/entity pair."""


M = TypeVar("M", bound=Base)
E = TypeVar("E")


class Mapper(Generic[M, E]):
    model: ClassVar[type[Base]]
    entity: ClassVar[type]
    relationships: ClassVar[dict[str, type[Mapper]]] = {}
    ignore_columns: ClassVar[frozenset[str]] = frozenset()

    _abstract: ClassVar[bool] = True

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if not (_attr_set_on_class(cls, "model") and _attr_set_on_class(cls, "entity")):
            cls._abstract = True
            return
        cls._abstract = False
        cls._validate_alignment()

    @classmethod
    def _validate_alignment(cls) -> None:
        if not is_dataclass(cls.entity):
            raise MappingError(f"{cls.__name__}: entity {cls.entity.__name__} must be a dataclass")
        try:
            sa_meta = sa_inspect(cls.model)
        except NoInspectionAvailable as exc:
            raise MappingError(
                f"{cls.__name__}: model {cls.model.__name__} is not a SQLAlchemy mapper"
            ) from exc

        column_names = {c.key for c in sa_meta.columns} - cls.ignore_columns
        relationship_names = {r.key for r in sa_meta.relationships}
        entity_field_names = {f.name for f in fields(cls.entity)}

        unknown_ignored = cls.ignore_columns - {c.key for c in sa_meta.columns}
        if unknown_ignored:
            raise MappingError(
                f"{cls.__name__}: ignore_columns lists names not on model: "
                f"{sorted(unknown_ignored)}"
            )

        unmapped_entity = entity_field_names - (column_names | relationship_names)
        if unmapped_entity:
            raise MappingError(
                f"{cls.__name__}: entity fields with no ORM counterpart: {sorted(unmapped_entity)}"
            )

        missing_in_entity = column_names - entity_field_names
        if missing_in_entity:
            raise MappingError(
                f"{cls.__name__}: model columns not represented in entity: "
                f"{sorted(missing_in_entity)} "
                f"(add a field to entity, or list in `ignore_columns`)"
            )

        for rel_name, sub in cls.relationships.items():
            if rel_name not in relationship_names:
                raise MappingError(
                    f"{cls.__name__}: declared relationship {rel_name!r} "
                    f"is not on model {cls.model.__name__}"
                )
            if not (isinstance(sub, type) and issubclass(sub, Mapper)):
                raise MappingError(
                    f"{cls.__name__}: relationship {rel_name!r} must reference a Mapper subclass"
                )

        relationships_used = entity_field_names & relationship_names
        relationships_undeclared = relationships_used - set(cls.relationships)
        if relationships_undeclared:
            raise MappingError(
                f"{cls.__name__}: entity uses relationships {sorted(relationships_undeclared)} "
                f"but no Mapper declared in `relationships` (add a nested Mapper)"
            )

        cls._check_column_types(sa_meta, get_type_hints(cls.entity))

    @classmethod
    def _check_column_types(cls, sa_meta: Any, entity_hints: dict[str, Any]) -> None:
        for col in sa_meta.columns:
            if col.key in cls.ignore_columns or col.key not in entity_hints:
                continue
            entity_t = _strip_optional(entity_hints[col.key])
            try:
                col_t = col.type.python_type
            except (AttributeError, NotImplementedError):
                continue
            if not _types_compatible(entity_t, col_t):
                raise MappingError(
                    f"{cls.__name__}.{col.key}: entity expects {_format_type(entity_t)}, "
                    f"column yields {_format_type(col_t)}"
                )

    @classmethod
    def to_entity(cls, row: M) -> E:
        if cls._abstract:
            raise MappingError(f"{cls.__name__}: abstract mapper cannot convert")
        if not isinstance(row, cls.model):
            raise MappingError(
                f"{cls.__name__}.to_entity expects {cls.model.__name__}, got {type(row).__name__}"
            )
        sa_meta = sa_inspect(cls.model)
        kwargs: dict[str, Any] = {}
        for col in sa_meta.columns:
            if col.key in cls.ignore_columns:
                continue
            kwargs[col.key] = getattr(row, col.key)
        for rel_name, sub in cls.relationships.items():
            kwargs[rel_name] = _convert_related(getattr(row, rel_name), sub.to_entity)
        return cls.entity(**kwargs)  # type: ignore[call-arg]

    @classmethod
    def to_model(cls, entity: E, row: M | None = None) -> M:
        if cls._abstract:
            raise MappingError(f"{cls.__name__}: abstract mapper cannot convert")
        if not isinstance(entity, cls.entity):
            raise MappingError(
                f"{cls.__name__}.to_model expects {cls.entity.__name__}, "
                f"got {type(entity).__name__}"
            )
        creating = row is None
        if creating:
            row = cls.model()
        elif not isinstance(row, cls.model):
            raise MappingError(
                f"{cls.__name__}.to_model expects row of {cls.model.__name__} or None, "
                f"got {type(row).__name__}"
            )
        sa_meta = sa_inspect(cls.model)
        for col in sa_meta.columns:
            if col.key in cls.ignore_columns:
                continue
            setattr(row, col.key, getattr(entity, col.key))
        if creating:
            for rel_name, sub in cls.relationships.items():
                setattr(row, rel_name, _convert_related(getattr(entity, rel_name), sub.to_model))
        return row


def _attr_set_on_class(cls: type, name: str) -> bool:
    """True if `name` is a real attribute on `cls` (not just an annotation on Mapper itself)."""
    for klass in cls.__mro__:
        if klass is Mapper or klass is object:
            continue
        if name in klass.__dict__:
            return True
    return False


def _convert_related(value: Any, fn: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, list):
        return [fn(v) for v in value]
    return fn(value)


def _strip_optional(t: Any) -> Any:
    origin = get_origin(t)
    if origin is Union or origin is UnionType:
        non_none = [a for a in get_args(t) if a is not type(None)]
        if len(non_none) == 1:
            return non_none[0]
    return t


def _types_compatible(entity_t: Any, column_t: Any) -> bool:
    if entity_t is column_t:
        return True
    if not (isinstance(entity_t, type) and isinstance(column_t, type)):
        return False
    return issubclass(entity_t, column_t) or issubclass(column_t, entity_t)


def _format_type(t: Any) -> str:
    return getattr(t, "__name__", repr(t))
