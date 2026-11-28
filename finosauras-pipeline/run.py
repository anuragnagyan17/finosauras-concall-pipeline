"""
Entrypoint script for the Finosauras Concall Intelligence Pipeline.
Single command that starts FastAPI server + Uvicorn + background watcher polling loop together.
"""

import asyncio
import logging

import uvicorn

from config import settings
from models import init_db
from server.app import app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("run")


async def main():
    """
    Initializes database tables and runs Uvicorn.
    The FastAPI lifespan handler in server/app.py automatically starts the
    continuous watcher polling loop and WebSocket broadcasting in the background.
    """
    logger.info("Initializing Finosauras Concall Pipeline...")
    init_db()

    server_config = uvicorn.Config(
        app=app,
        host=settings.SERVER_HOST,
        port=settings.SERVER_PORT,
        log_level="info",
    )
    server = uvicorn.Server(server_config)
    logger.info(f"Serving Finosauras UI and API on http://{settings.SERVER_HOST}:{settings.SERVER_PORT}")
    await server.serve()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Finosauras pipeline stopped.")
