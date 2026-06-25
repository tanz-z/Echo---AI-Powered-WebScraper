import asyncio
import json
import os
import csv
import io
import logging
from contextlib import asynccontextmanager
from typing import List, Dict, Any, Optional, Literal
from urllib.parse import urlparse

from fastapi import FastAPI, Request, HTTPException, Header
from fastapi.responses import HTMLResponse, StreamingResponse, FileResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, HttpUrl, Field

import aio_pika
import aiofiles

from scraper.worker import start_worker
from scraper.client import AsyncHTTPClient
from scraper.parser import DataParser
from scraper.config import ScraperConfig, FieldDefinition
from scraper.ai import GeminiScraperClient

# Setup loggers
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

RABBITMQ_URL = "amqp://guest:guest@localhost:5672/"

class ScrapePayload(BaseModel):
    base_url: str = Field(..., description="Target base URL or page URL template containing {} or {page}")
    total_pages: int = Field(5, ge=1)
    config_name: Optional[str] = Field(None, description="Name of configuration to use")

class TestScrapePayload(BaseModel):
    url: str
    mode: Literal["manual", "ai_selectors", "ai_direct"]
    fields: Optional[List[str]] = None
    config: Optional[ScraperConfig] = None

class ConfigSavePayload(BaseModel):
    name: str
    config: ScraperConfig

# Lifespan manager to manage background worker runtime elegantly
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Ensure folders exist
    os.makedirs("configs", exist_ok=True)
    os.makedirs("data", exist_ok=True)
    
    # Initialize background consumer tasks cleanly
    worker_task = asyncio.create_task(start_worker())
    yield
    # Cleanup task loops gracefully on server shutdown
    worker_task.cancel()
    await asyncio.gather(worker_task, return_exceptions=True)

app = FastAPI(lifespan=lifespan)
templates = Jinja2Templates(directory="templates")

@app.get("/", response_class=HTMLResponse)
async def read_dashboard(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

@app.get("/logo.png")
async def get_logo():
    logo_path = os.path.join(os.path.dirname(__file__), "logo.png")
    if os.path.exists(logo_path):
        return FileResponse(logo_path, media_type="image/png")
    raise HTTPException(status_code=404, detail="Logo not found")

# ----------------- CONFIG MANAGEMENT -----------------

@app.get("/api/v1/configs")
async def list_configs():
    configs = []
    if os.path.exists("configs"):
        for filename in os.listdir("configs"):
            if filename.endswith(".json"):
                name = filename[:-5]
                try:
                    async with aiofiles.open(f"configs/{filename}", mode="r") as f:
                        content = await f.read()
                        data = json.loads(content)
                        configs.append({"name": name, "config": data})
                except Exception as e:
                    logger.error(f"Error reading config {filename}: {e}")
    return configs

@app.post("/api/v1/configs")
async def save_config(payload: ConfigSavePayload):
    try:
        os.makedirs("configs", exist_ok=True)
        # Validate filename to prevent path traversal
        safe_name = "".join(c for c in payload.name if c.isalnum() or c in "._-")
        if not safe_name:
            raise HTTPException(status_code=400, detail="Invalid config name")
            
        filename = f"configs/{safe_name}.json"
        
        async with aiofiles.open(filename, mode="w") as f:
            await f.write(payload.config.model_dump_json(indent=2))
            
        return {"status": "saved", "name": safe_name}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save config: {str(e)}")

@app.delete("/api/v1/configs/{config_name}")
async def delete_config(config_name: str):
    safe_name = "".join(c for c in config_name if c.isalnum() or c in "._-")
    filename = f"configs/{safe_name}.json"
    if os.path.exists(filename):
        os.remove(filename)
        return {"status": "deleted"}
    raise HTTPException(status_code=404, detail="Configuration not found")


# ----------------- DATASETS MANAGEMENT -----------------

@app.get("/api/v1/datasets")
async def list_datasets():
    datasets = []
    if os.path.exists("data"):
        for filename in os.listdir("data"):
            if filename.endswith(".json"):
                path = f"data/{filename}"
                stat = os.stat(path)
                try:
                    async with aiofiles.open(path, mode="r") as f:
                        content = await f.read()
                        data = json.loads(content)
                        item_count = len(data) if isinstance(data, list) else 1
                except Exception:
                    item_count = 0
                
                datasets.append({
                    "filename": filename,
                    "size_bytes": stat.st_size,
                    "modified_time": stat.st_mtime,
                    "item_count": item_count
                })
    # Sort by modified time descending
    datasets.sort(key=lambda x: x["modified_time"], reverse=True)
    return datasets

@app.get("/api/v1/datasets/{filename}")
async def get_dataset(filename: str, format: str = "json"):
    safe_filename = "".join(c for c in filename if c.isalnum() or c in "._-")
    path = f"data/{safe_filename}"
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Dataset not found")
        
    if format == "json":
        return FileResponse(path, media_type="application/json", filename=safe_filename)
    elif format == "csv":
        try:
            async with aiofiles.open(path, mode="r") as f:
                content = await f.read()
                data = json.loads(content)
            
            if not isinstance(data, list) or len(data) == 0:
                # Return empty CSV
                return StreamingResponse(io.StringIO(""), media_type="text/csv")
                
            # Get headers from first element keys
            headers = list(data[0].keys())
            
            output = io.StringIO()
            writer = csv.DictWriter(output, fieldnames=headers)
            writer.writeheader()
            for row in data:
                # Stringify complex fields if any
                cleaned_row = {}
                for k, v in row.items():
                    if isinstance(v, (dict, list)):
                        cleaned_row[k] = json.dumps(v)
                    else:
                        cleaned_row[k] = str(v) if v is not None else ""
                writer.writerow(cleaned_row)
                
            output.seek(0)
            csv_filename = safe_filename.replace(".json", ".csv")
            return StreamingResponse(
                output, 
                media_type="text/csv", 
                headers={"Content-Disposition": f"attachment; filename={csv_filename}"}
            )
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to generate CSV: {str(e)}")
            
    raise HTTPException(status_code=400, detail="Invalid format. Supported formats: json, csv")

@app.delete("/api/v1/datasets/{filename}")
async def delete_dataset(filename: str):
    safe_filename = "".join(c for c in filename if c.isalnum() or c in "._-")
    path = f"data/{safe_filename}"
    if os.path.exists(path):
        os.remove(path)
        return {"status": "deleted"}
    raise HTTPException(status_code=404, detail="Dataset not found")


# ----------------- SCRAPING ACTIONS -----------------

@app.post("/api/v1/test-scrape")
async def test_scrape(payload: TestScrapePayload, x_gemini_key: Optional[str] = Header(None)):
    try:
        async with AsyncHTTPClient() as client:
            html = await client.fetch(payload.url)
            
        if not html:
            raise HTTPException(status_code=400, detail="Failed to fetch target URL page content.")
            
        # Initialize Gemini client using header or environment variable
        api_key = x_gemini_key or os.environ.get("GEMINI_API_KEY")
        
        extracted_data = []
        selectors_generated = None
        
        if payload.mode == "manual":
            if not payload.config:
                raise HTTPException(status_code=400, detail="Configuration is required for manual mode")
            extracted_data = DataParser.parse_html(html, payload.config)
            
        elif payload.mode == "ai_selectors":
            if not api_key:
                raise HTTPException(status_code=400, detail="Gemini API Key is required for AI features.")
            if not payload.fields:
                raise HTTPException(status_code=400, detail="Fields to extract must be specified.")
                
            gemini = GeminiScraperClient(api_key=api_key)
            # 1. Synthesize selectors
            config = await gemini.generate_selectors(html, payload.fields)
            if config:
                selectors_generated = config.model_dump()
                # 2. Run standard parser with generated selectors
                extracted_data = DataParser.parse_html(html, config)
            else:
                raise HTTPException(status_code=500, detail="Failed to synthesize selectors from HTML structure")
                
        elif payload.mode == "ai_direct":
            if not api_key:
                raise HTTPException(status_code=400, detail="Gemini API Key is required for AI features.")
            if not payload.fields:
                raise HTTPException(status_code=400, detail="Fields to extract must be specified.")
                
            gemini = GeminiScraperClient(api_key=api_key)
            extracted_data = await gemini.parse_semantically(html, payload.fields)
            
        return {
            "status": "success",
            "item_count": len(extracted_data),
            "data": extracted_data,
            "selectors_generated": selectors_generated
        }
    except Exception as e:
        logger.error(f"Test scrape error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/v1/enqueue")
async def enqueue_scraping_tasks(payload: ScrapePayload):
    try:
        # Establish non-blocking resilient connection pool connection to RabbitMQ
        connection = await aio_pika.connect_robust(RABBITMQ_URL)
        async with connection:
            channel = await connection.channel()
            queue = await channel.declare_queue("scraping_tasks", durable=True)
            
            # Loop and cleanly dump independent job units into our durable broker queue
            for page in range(1, payload.total_pages + 1):
                # Format URL based on page placeholder
                url = payload.base_url
                if "{}" in url:
                    url = url.replace("{}", str(page))
                elif "{page}" in url:
                    url = url.replace("{page}", str(page))
                elif url == "https://books.toscrape.com":
                    # Keep backward compatibility legacy books parsing url
                    url = f"https://books.toscrape.com/catalogue/page-{page}.html"
                else:
                    # Append query string if no formatting placeholders are supplied
                    connector = "&" if "?" in url else "?"
                    url = f"{url}{connector}page={page}"
                
                task_body = {
                    "url": url,
                    "page_id": page,
                    "config_name": payload.config_name
                }
                
                await channel.default_exchange.publish(
                    aio_pika.Message(
                        body=json.dumps(task_body).encode(),
                        delivery_mode=aio_pika.DeliveryMode.PERSISTENT
                    ),
                    routing_key=queue.name
                )
                
        return {
            "status": "dispatched",
            "message": "Scraping transaction batches securely written to message log.",
            "pages_enqueued": payload.total_pages
        }
    except Exception as e:
        logger.error(f"RabbitMQ dispatch error: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to access Message Broker: {str(e)}")

if __name__ == "__main__":
    import uvicorn
    # Make sure to run 'docker-compose up -d' before starting server
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)