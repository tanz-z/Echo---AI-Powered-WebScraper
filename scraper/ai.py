import os
import json
import logging
import httpx
from bs4 import BeautifulSoup, Comment
from typing import List, Dict, Any, Optional
from scraper.config import ScraperConfig, FieldDefinition

logger = logging.getLogger(__name__)

def clean_html(html_content: str) -> str:
    """
    Cleans HTML content to minimize token usage for Gemini API.
    Removes scripts, styles, metadata, svgs, and inline attributes.
    """
    try:
        soup = BeautifulSoup(html_content, "lxml")
        
        # Remove noisy elements
        for tag in soup(["script", "style", "noscript", "svg", "iframe", "head", "meta", "link", "img"]):
            tag.decompose()
            
        # Remove comments
        for comment in soup.find_all(text=lambda text: isinstance(text, Comment)):
            comment.extract()
            
        # Walk elements and strip non-structural attributes to keep size small
        allowed_attrs = ["class", "id", "href"]
        for el in soup.find_all(True):
            attrs = list(el.attrs.keys())
            for attr in attrs:
                if attr not in allowed_attrs:
                    del el[attr]
                    
        cleaned = str(soup)
        # Simple whitespace normalization
        return "\n".join([line.strip() for line in cleaned.splitlines() if line.strip()])
    except Exception as e:
        logger.warning(f"Failed to clean HTML: {e}. Using raw HTML.")
        return html_content

class GeminiScraperClient:
    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY")
        self.api_url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent"

    async def generate_selectors(self, html_content: str, fields: List[str]) -> Optional[ScraperConfig]:
        """
        Calls Gemini to analyze HTML and generate a ScraperConfig containing CSS selectors.
        """
        if not self.api_key:
            raise ValueError("Gemini API Key is missing.")

        cleaned = clean_html(html_content)
        
        prompt = f"""You are an expert web scraping assistant.
Analyze this HTML document and generate the correct CSS selectors to extract the list of items described by the requested fields.

Requested Fields: {json.dumps(fields)}

Return a JSON object conforming to the following structure:
{{
  "item_selector": "CSS selector for the list containers/parent element containing each item (e.g. 'article.product_pod' or 'div.product-card'). If this is a single item detail page and not a list, return null.",
  "fields": {{
    "field_name": {{
      "name": "field_name",
      "selector": "CSS selector to extract this field inside the parent element (or relative to body if item_selector is null)",
      "extract": "one of 'text', 'attribute', or 'html'",
      "attribute": "name of attribute to extract (only if extract is 'attribute', e.g. 'href' or 'src')"
    }}
  }}
}}

Requirements:
1. The CSS selectors must be valid and accurately target the elements in the HTML.
2. Keep selectors as simple and robust as possible.
3. Class names in CSS selectors must match the class attributes in the HTML.
4. If a field value is an attribute (like a link or image source), use 'attribute' for 'extract' and specify the attribute name.

HTML Content:
{cleaned[:20000]}
"""

        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": prompt}
                    ]
                }
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.1
            }
        }

        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                f"{self.api_url}?key={self.api_key}",
                headers={"Content-Type": "application/json"},
                json=payload
            )
            
            if response.status_code != 200:
                logger.error(f"Gemini API returned error {response.status_code}: {response.text}")
                raise Exception(f"Gemini API Error: {response.text}")

            result = response.json()
            text_response = result["contents"][0]["parts"][0]["text"]
            
            # Parse the JSON response
            config_data = json.loads(text_response)
            
            # Convert to ScraperConfig Pydantic model
            fields_dict = {}
            for k, v in config_data.get("fields", {}).items():
                fields_dict[k] = FieldDefinition(
                    name=v.get("name", k),
                    selector=v.get("selector"),
                    extract=v.get("extract", "text"),
                    attribute=v.get("attribute")
                )
            
            return ScraperConfig(
                item_selector=config_data.get("item_selector"),
                fields=fields_dict
            )

    async def parse_semantically(self, html_content: str, fields: List[str]) -> List[Dict[str, Any]]:
        """
        Calls Gemini to directly parse the HTML and return the structured JSON data.
        """
        if not self.api_key:
            raise ValueError("Gemini API Key is missing.")

        cleaned = clean_html(html_content)
        
        prompt = f"""You are an expert data extraction assistant.
Extract structured data from the following HTML content matching the requested fields.

Requested Fields: {json.dumps(fields)}

Return a JSON array of items, where each item contains the requested fields.
Do not return any explanatory text or markdown, only the raw JSON array of objects.

HTML Content:
{cleaned[:30000]}
"""

        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": prompt}
                    ]
                }
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.2
            }
        }

        async with httpx.AsyncClient(timeout=45.0) as client:
            response = await client.post(
                f"{self.api_url}?key={self.api_key}",
                headers={"Content-Type": "application/json"},
                json=payload
            )
            
            if response.status_code != 200:
                logger.error(f"Gemini API returned error {response.status_code}: {response.text}")
                raise Exception(f"Gemini API Error: {response.text}")

            result = response.json()
            text_response = result["contents"][0]["parts"][0]["text"]
            
            extracted_data = json.loads(text_response)
            if not isinstance(extracted_data, list):
                if isinstance(extracted_data, dict):
                    # Sometimes the model wraps a single object or lists under a key
                    for key, val in extracted_data.items():
                        if isinstance(val, list):
                            return val
                    return [extracted_data]
                return []
            return extracted_data
