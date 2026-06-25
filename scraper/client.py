import asyncio
import logging
import aiohttp
from aiohttp import TCPConnector
from typing import Optional

logger = logging.getLogger(__name__)

class AsyncHTTPClient:
    def __init__(self, max_connections: int = 5, timeout_seconds: int = 15):
        self.connector = TCPConnector(limit=max_connections, ttl_dns_cache=300)
        self.timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self.session: Optional[aiohttp.ClientSession] = None
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

    async def __aenter__(self):
        self.session = aiohttp.ClientSession(connector=self.connector, timeout=self.timeout, headers=self.headers)
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.session:
            await self.session.close()

    async def fetch(self, url: str, retries: int = 2) -> Optional[str]:
        if not self.session:
            raise RuntimeError("Session context not initialized.")
        
        current_delay = 2.0
        for attempt in range(retries):
            try:
                async with self.session.get(url, allow_redirects=True) as response:
                    if response.status == 200:
                        return await response.text()
                    if response.status not in [429, 500, 502, 503, 504]:
                        return None # Terminal client error
            except (aiohttp.ClientError, asyncio.TimeoutError):
                pass
            
            if attempt < retries - 1:
                await asyncio.sleep(current_delay)
                current_delay *= 2
        return None