"""Unit tests for the generic ORM ↔ entity Mapper.

Test models live on a private DeclarativeBase to avoid colliding with the
real `polaris.db.base.Base` metadata.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from polaris.db.mapper import Mapper, MappingError


class _TestBase(DeclarativeBase):
    pass


class _Status(str, enum.Enum):
    draft = "draft"
    closed = "closed"


# ── flat model + entity ───────────────────────────────────────────────────


class SimpleRowModel(_TestBase):
    __tablename__ = "mapper_simple_row"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    description: Mapped[str] = mapped_column(String(120), nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    status: Mapped[_Status] = mapped_column(SQLEnum(_Status, name="mapper_simple_status"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


@dataclass
class SimpleRow:
    id: str
    description: str
    value: Decimal
    status: _Status


class SimpleRowMapper(Mapper[SimpleRowModel, SimpleRow]):
    model = SimpleRowModel
    entity = SimpleRow
    ignore_columns = frozenset({"created_at"})


# ── parent + child relationship ───────────────────────────────────────────


class ParentRowModel(_TestBase):
    __tablename__ = "mapper_parent_row"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(String(80), nullable=False)
    children: Mapped[list["ChildRowModel"]] = relationship(
        back_populates="parent", cascade="all, delete-orphan"
    )


class ChildRowModel(_TestBase):
    __tablename__ = "mapper_child_row"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    parent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("mapper_parent_row.id"), nullable=False
    )
    label: Mapped[str] = mapped_column(String(40), nullable=False)
    weight: Mapped[int] = mapped_column(Integer, nullable=False)
    parent: Mapped[ParentRowModel] = relationship(back_populates="children")


@dataclass
class ChildRow:
    id: str
    parent_id: str
    label: str
    weight: int


@dataclass
class ParentRow:
    id: str
    title: str
    children: list[ChildRow] = field(default_factory=list)


class ChildRowMapper(Mapper[ChildRowModel, ChildRow]):
    model = ChildRowModel
    entity = ChildRow


class ParentRowMapper(Mapper[ParentRowModel, ParentRow]):
    model = ParentRowModel
    entity = ParentRow
    relationships = {"children": ChildRowMapper}


# ─────────────────────────────────────────────────────────────────────────
# Validation
# ─────────────────────────────────────────────────────────────────────────


def test_aligned_mapper_loads_without_error():
    assert SimpleRowMapper.entity is SimpleRow
    assert SimpleRowMapper.model is SimpleRowModel
    assert SimpleRowMapper._abstract is False


def test_entity_must_be_dataclass():
    class NotADataclass:
        id: str
        description: str
        value: Decimal
        status: _Status

    with pytest.raises(MappingError, match="must be a dataclass"):

        class BadMapper(Mapper[SimpleRowModel, NotADataclass]):
            model = SimpleRowModel
            entity = NotADataclass
            ignore_columns = frozenset({"created_at"})


def test_model_must_be_sqlalchemy_mapper():
    class NotAModel:
        pass

    @dataclass
    class Whatever:
        id: str

    with pytest.raises(MappingError, match="not a SQLAlchemy mapper"):

        class BadMapper(Mapper[NotAModel, Whatever]):  # type: ignore[type-var]
            model = NotAModel  # type: ignore[assignment]
            entity = Whatever


def test_entity_field_with_no_orm_counterpart_raises():
    @dataclass
    class TooManyFields:
        id: str
        description: str
        value: Decimal
        status: _Status
        ghost: str

    with pytest.raises(MappingError, match="no ORM counterpart.*ghost"):

        class BadMapper(Mapper[SimpleRowModel, TooManyFields]):
            model = SimpleRowModel
            entity = TooManyFields
            ignore_columns = frozenset({"created_at"})


def test_model_column_missing_from_entity_raises():
    @dataclass
    class TooFewFields:
        id: str
        description: str
        value: Decimal

    with pytest.raises(MappingError, match="not represented in entity"):

        class BadMapper(Mapper[SimpleRowModel, TooFewFields]):
            model = SimpleRowModel
            entity = TooFewFields
            ignore_columns = frozenset({"created_at"})


def test_ignore_columns_with_unknown_name_raises():
    with pytest.raises(MappingError, match="ignore_columns lists names not on model"):

        class BadMapper(Mapper[SimpleRowModel, SimpleRow]):
            model = SimpleRowModel
            entity = SimpleRow
            ignore_columns = frozenset({"created_at", "nonexistent"})


def test_type_mismatch_raises():
    @dataclass
    class WrongTypes:
        id: int  # wrong: column is str
        description: str
        value: Decimal
        status: _Status

    with pytest.raises(MappingError, match=r"\.id: entity expects int, column yields str"):

        class BadMapper(Mapper[SimpleRowModel, WrongTypes]):
            model = SimpleRowModel
            entity = WrongTypes
            ignore_columns = frozenset({"created_at"})


def test_optional_types_are_compatible():
    @dataclass
    class WithOptional:
        id: str | None
        description: str
        value: Decimal
        status: _Status

    class OkMapper(Mapper[SimpleRowModel, WithOptional]):
        model = SimpleRowModel
        entity = WithOptional
        ignore_columns = frozenset({"created_at"})

    assert OkMapper._abstract is False


def test_undeclared_relationship_in_entity_raises():
    @dataclass
    class BadParent:
        id: str
        title: str
        children: list[ChildRow] = field(default_factory=list)

    with pytest.raises(MappingError, match="no Mapper declared"):

        class BadMapper(Mapper[ParentRowModel, BadParent]):
            model = ParentRowModel
            entity = BadParent


def test_declared_relationship_not_on_model_raises():
    @dataclass
    class TitleOnly:
        id: str
        title: str

    with pytest.raises(MappingError, match="relationship 'phantom'.*not on model"):

        class BadMapper(Mapper[ParentRowModel, TitleOnly]):
            model = ParentRowModel
            entity = TitleOnly
            relationships = {"phantom": ChildRowMapper}


def test_relationship_value_must_be_mapper_subclass():
    class NotAMapper:
        pass

    with pytest.raises(MappingError, match="must reference a Mapper subclass"):

        class BadMapper(Mapper[ParentRowModel, ParentRow]):
            model = ParentRowModel
            entity = ParentRow
            relationships = {"children": NotAMapper}  # type: ignore[dict-item]


# ─────────────────────────────────────────────────────────────────────────
# Conversion: to_entity
# ─────────────────────────────────────────────────────────────────────────


def test_to_entity_copies_columns_and_skips_ignored():
    row = SimpleRowModel(
        id="abc",
        description="rent",
        value=Decimal("1500.00"),
        status=_Status.draft,
        created_at=datetime(2026, 1, 1),
    )
    entity = SimpleRowMapper.to_entity(row)
    assert entity == SimpleRow(
        id="abc",
        description="rent",
        value=Decimal("1500.00"),
        status=_Status.draft,
    )


def test_to_entity_walks_list_relationship():
    parent = ParentRowModel(id="p1", title="january")
    parent.children = [
        ChildRowModel(id="c1", parent_id="p1", label="rent", weight=1),
        ChildRowModel(id="c2", parent_id="p1", label="netflix", weight=2),
    ]
    entity = ParentRowMapper.to_entity(parent)
    assert entity == ParentRow(
        id="p1",
        title="january",
        children=[
            ChildRow(id="c1", parent_id="p1", label="rent", weight=1),
            ChildRow(id="c2", parent_id="p1", label="netflix", weight=2),
        ],
    )


def test_to_entity_rejects_wrong_row_type():
    with pytest.raises(MappingError, match="to_entity expects SimpleRowModel"):
        SimpleRowMapper.to_entity(object())  # type: ignore[arg-type]


# ─────────────────────────────────────────────────────────────────────────
# Conversion: to_model
# ─────────────────────────────────────────────────────────────────────────


def test_to_model_creates_new_row():
    entity = SimpleRow(
        id="abc",
        description="rent",
        value=Decimal("1500.00"),
        status=_Status.draft,
    )
    row = SimpleRowMapper.to_model(entity)
    assert isinstance(row, SimpleRowModel)
    assert row.id == "abc"
    assert row.description == "rent"
    assert row.value == Decimal("1500.00")
    assert row.status == _Status.draft


def test_to_model_updates_existing_row_in_place():
    existing = SimpleRowModel(
        id="abc",
        description="old",
        value=Decimal("100.00"),
        status=_Status.draft,
        created_at=datetime(2026, 1, 1),
    )
    entity = SimpleRow(
        id="abc",
        description="new",
        value=Decimal("200.00"),
        status=_Status.closed,
    )
    returned = SimpleRowMapper.to_model(entity, row=existing)
    assert returned is existing
    assert existing.description == "new"
    assert existing.value == Decimal("200.00")
    assert existing.status == _Status.closed
    # ignore_columns must remain untouched on the existing row
    assert existing.created_at == datetime(2026, 1, 1)


def test_to_model_rejects_wrong_entity_type():
    with pytest.raises(MappingError, match="to_model expects SimpleRow"):
        SimpleRowMapper.to_model(object())  # type: ignore[arg-type]


def test_to_model_rejects_wrong_row_type():
    entity = SimpleRow(
        id="abc",
        description="rent",
        value=Decimal("1500.00"),
        status=_Status.draft,
    )
    with pytest.raises(MappingError, match="row of SimpleRowModel"):
        SimpleRowMapper.to_model(entity, row=object())  # type: ignore[arg-type]


def test_to_model_handles_list_relationship():
    entity = ParentRow(
        id="p1",
        title="january",
        children=[
            ChildRow(id="c1", parent_id="p1", label="rent", weight=1),
            ChildRow(id="c2", parent_id="p1", label="netflix", weight=2),
        ],
    )
    row = ParentRowMapper.to_model(entity)
    assert isinstance(row, ParentRowModel)
    assert row.id == "p1"
    assert row.title == "january"
    assert len(row.children) == 2
    assert all(isinstance(c, ChildRowModel) for c in row.children)
    assert row.children[0].label == "rent"
    assert row.children[1].label == "netflix"


def test_to_model_handles_empty_list_relationship():
    entity = ParentRow(id="p1", title="empty")
    row = ParentRowMapper.to_model(entity)
    assert row.children == []


def test_to_model_update_preserves_existing_relationships():
    """When row is provided, only columns are synced — relationships are left
    untouched. This avoids destructive delete+insert cycles on cascade
    relationships and lets the caller orchestrate child updates explicitly."""
    existing_children = [
        ChildRowModel(id="c1", parent_id="p1", label="old-rent", weight=1),
        ChildRowModel(id="c2", parent_id="p1", label="old-netflix", weight=2),
    ]
    existing = ParentRowModel(id="p1", title="january")
    existing.children = existing_children

    entity = ParentRow(
        id="p1",
        title="january-updated",
        children=[
            ChildRow(id="c1", parent_id="p1", label="new-rent", weight=10),
        ],
    )

    returned = ParentRowMapper.to_model(entity, row=existing)
    assert returned is existing
    assert existing.title == "january-updated"
    # Relationships untouched: same model instances still attached, no replacement
    assert len(existing.children) == 2
    assert existing.children[0] is existing_children[0]
    assert existing.children[1] is existing_children[1]
    assert existing.children[0].label == "old-rent"


# ─────────────────────────────────────────────────────────────────────────
# Abstract mapper
# ─────────────────────────────────────────────────────────────────────────


def test_abstract_mapper_cannot_convert():
    class HalfBaked(Mapper[SimpleRowModel, SimpleRow]):
        pass  # no model/entity assigned → stays abstract

    assert HalfBaked._abstract is True
    with pytest.raises(MappingError, match="abstract mapper"):
        HalfBaked.to_entity(SimpleRowModel())  # type: ignore[arg-type]
    with pytest.raises(MappingError, match="abstract mapper"):
        HalfBaked.to_model(
            SimpleRow(id="x", description="y", value=Decimal("0"), status=_Status.draft)
        )
