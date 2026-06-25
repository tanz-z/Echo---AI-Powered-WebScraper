from bs4 import BeautifulSoup
from typing import Dict, Any, List
from scraper.config import ScraperConfig, FieldDefinition

class DataParser:
    @staticmethod
    def parse_html(html_content: str, config: ScraperConfig) -> List[Dict[str, Any]]:
        # bs4 using lxml parser
        soup = BeautifulSoup(html_content, "lxml")
        extracted_data = []
        
        # If item_selector is provided, treat it as a list page
        if config.item_selector:
            items = soup.select(config.item_selector)
            for item in items:
                record = {}
                for field_name, field_def in config.fields.items():
                    val = DataParser._extract_field(item, field_def)
                    if val is not None:
                        record[field_name] = val
                if record:
                    extracted_data.append(record)
        else:
            # Single item extraction
            record = {}
            for field_name, field_def in config.fields.items():
                val = DataParser._extract_field(soup, field_def)
                if val is not None:
                    record[field_name] = val
            if record:
                extracted_data.append(record)
                
        return extracted_data

    @staticmethod
    def _extract_field(element, field_def: FieldDefinition) -> Any:
        try:
            # If selector is empty or ".", extract from the element itself
            if not field_def.selector or field_def.selector.strip() in [".", "self"]:
                target_element = element
            else:
                target_element = element.select_one(field_def.selector)
                
            if target_element is None:
                return None
                
            if field_def.extract == "text":
                return target_element.get_text(strip=True)
            elif field_def.extract == "attribute":
                if field_def.attribute:
                    val = target_element.get(field_def.attribute)
                    if isinstance(val, list):
                        val = " ".join(val)
                    return val.strip() if val else ""
                return None
            elif field_def.extract == "html":
                return str(target_element)
        except Exception:
            return None
        return None

    @staticmethod
    def parse_books_page(html_content: str) -> List[Dict[str, Any]]:
        # Maintain legacy support for backwards compatibility
        legacy_config = ScraperConfig(
            item_selector="article.product_pod",
            fields={
                "title": FieldDefinition(name="title", selector="h3 a", extract="attribute", attribute="title"),
                "price": FieldDefinition(name="price", selector="p.price_color", extract="text"),
                "availability": FieldDefinition(name="availability", selector="p.instock.availability", extract="text")
            }
        )
        return DataParser.parse_html(html_content, legacy_config)