"""Pydantic models for structured field extraction."""

from pydantic import BaseModel, Field


class FieldExtraction(BaseModel):
    """A single extracted field with its provenance."""

    value: str | None = Field(
        default=None,
        description="The extracted value, as a string. Null if not found.",
    )
    unit: str | None = Field(
        default=None,
        description="The unit of measurement. Null if unitless.",
    )
    citation_text: str | None = Field(
        default=None,
        description="Verbatim quote from the datasheet containing this value.",
    )
    confidence: str = Field(
        default="medium",
        description="One of: 'high', 'medium', 'low'.",
    )
    notes: str | None = Field(default=None)


class FieldSpec(BaseModel):
    name: str
    display_name: str
    query: str
    search_terms: list[str]

    class Config:
        frozen = True