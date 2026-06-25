import json
import logging
import os
import aiofiles
import aio_pika
from urllib.parse import urlparse
from scraper.client import AsyncHTTPClient
from scraper.parser import DataParser
from scraper.config import ScraperConfig

logger = logging.getLogger(__name__)
RABBITMQ_URL = "amqp://guest:guest@localhost:5672/"

async def start_worker():
    connection = await aio_pika.connect_robust(RABBITMQ_URL)
    async with connection:
        channel = await connection.channel()
        await channel.set_qos(prefetch_count=3) # Restrict load on workers
        queue = await channel.declare_queue("scraping_tasks", durable=True)

        logger.info("🛠️ Scraper background consumer worker initiated successfully.")
        
        async with AsyncHTTPClient() as client:
            async for message in queue:
                async with message.process(): # Auto-acknowledges if no crash occurs
                    payload = json.loads(message.body.decode())
                    url = payload.get("url")
                    page_id = payload.get("page_id")
                    config_name = payload.get("config_name")
                    
                    html = await client.fetch(url)
                    if html:
                        config = None
                        
                        # 1. Attempt to load config specified in the message payload
                        if config_name:
                            # Add extension if not present
                            cf_name = config_name if config_name.endswith(".json") else f"{config_name}.json"
                            config_path = f"configs/{cf_name}"
                            if os.path.exists(config_path):
                                try:
                                    async with aiofiles.open(config_path, mode='r', encoding='utf-8') as f:
                                        content = await f.read()
                                        config = ScraperConfig.model_validate_json(content)
                                        logger.info(f"Loaded config {cf_name} from payload specification.")
                                except Exception as e:
                                    logger.error(f"Failed to load or parse payload config {cf_name}: {e}")
                        
                        # 2. Fallback: Check if there's a saved config matching the URL domain
                        if not config:
                            try:
                                parsed_url = urlparse(url)
                                domain = parsed_url.netloc
                                config_path = f"configs/{domain}.json"
                                if os.path.exists(config_path):
                                    async with aiofiles.open(config_path, mode='r', encoding='utf-8') as f:
                                        content = await f.read()
                                        config = ScraperConfig.model_validate_json(content)
                                        logger.info(f"Auto-detected and loaded config for domain: {domain}")
                            except Exception as e:
                                logger.error(f"Failed to auto-detect config for url {url}: {e}")
                                
                        # 3. Parse data
                        if config:
                            data = DataParser.parse_html(html, config)
                        else:
                            # Default back to legacy hardcoded books parser
                            logger.warning(f"No custom configuration found for {url}. Falling back to default books parser.")
                            data = DataParser.parse_books_page(html)
                        
                        # Save results cleanly to independent disk outputs
                        os.makedirs("data", exist_ok=True)
                        filename = f"data/batch_{page_id}.json"
                        async with aiofiles.open(filename, mode='w', encoding='utf-8') as f:
                            await f.write(json.dumps(data, indent=4))
                        
                        print(f"📦 [WORKER EVENT] Extracted and persisted data for page {page_id}", flush=True)
                        logger.info(f"✅ Extracted and persisted data for page {page_id}")