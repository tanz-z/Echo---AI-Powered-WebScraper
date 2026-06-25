from pydantic import BaseModel, Field
from typing import Dict, Optional, Literal

class FieldDefinition(BaseModel):
    name: str = Field(..., description="The name of the field to extract")
    selector: str = Field(..., description="The CSS selector for this field")
    extract: Literal["text", "attribute", "html"] = Field("text", description="Type of data extraction")
    attribute: Optional[str] = Field(None, description="HTML attribute to extract (if extract is 'attribute')")

class ScraperConfig(BaseModel):
    item_selector: Optional[str] = Field(None, description="CSS selector for list containers. If empty, the page will be parsed as a single item.")
    fields: Dict[str, FieldDefinition] = Field(..., description="Dictionary mapping field names to field definitions")
