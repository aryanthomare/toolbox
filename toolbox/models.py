from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

UNIDENTIFIED = "Unidentified"

Accuracy = Literal["none", "approximate", "from_datasheet", "verified"]
Source = Literal["manufacturer_model", "datasheet", "measured", "estimated"]
Coordinate = Annotated[float, Field(allow_inf_nan=False)]
Length = Annotated[float, Field(gt=0, allow_inf_nan=False)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Dimension(Strict):
    """An enclosure-critical feature. Millimetres, from the lower-left corner, Z = 0 at the underside."""

    name: str
    kind: Literal["mounting_hole", "connector", "tall_component", "other"]
    position: tuple[Coordinate, Coordinate, Coordinate]
    size: Annotated[tuple[Length, ...], Field(min_length=1, max_length=3)]
    source: Source
    source_note: str = ""


class CadDetails(Strict):
    accuracy: Accuracy
    overall: tuple[Length, Length, Length]
    overall_source: Source
    origin_note: str = ""
    dimensions: list[Dimension] = []


class OnshapeLink(Strict):
    element_id: str  # the uploaded file; empty until Onshape has confirmed it
    url: str
    sha256: str  # of the STEP file that was sent
    state: Literal["pending", "done", "failed", "outdated"]
    translation_id: str = ""


class PartFields(Strict):
    name: str = UNIDENTIFIED
    category: str = ""
    description: str = ""
    quantity: int = Field(1, ge=0)
    location: str = ""
    specs: dict[str, str] = {}
    datasheet_url: str = ""

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return value.strip() or UNIDENTIFIED

    @field_validator("specs")
    @classmethod
    def _one_line_each(cls, specs: dict[str, str]) -> dict[str, str]:
        for name, value in specs.items():
            if not name.strip() or ":" in name or len(f"{name}{value}x".splitlines()) > 1:
                raise ValueError(f"Each spec needs a name without a colon and a one-line value. Check: {name!r}")
        return specs

    @field_validator("datasheet_url")
    @classmethod
    def _web_address(cls, value: str) -> str:
        value = value.strip()
        if value and not value.lower().startswith(("https://", "http://")):
            raise ValueError("The datasheet link must start with https:// or http://")
        return value


class Part(PartFields):
    id: str
    photos: list[str] = []
    cad: CadDetails | None = None
    model_size: tuple[Length, Length, Length] | None = None  # measured from the STEP file
    model_sha256: str = ""  # of the STEP file
    onshape: OnshapeLink | None = None
