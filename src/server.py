import logging
import os

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

from mealie import MealieClient
from tools import register_all_tools

load_dotenv()

log_level_name = os.getenv("LOG_LEVEL", "INFO")
logging.basicConfig(
    level=getattr(logging, log_level_name.upper(), logging.INFO),
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(), logging.FileHandler("mealie_mcp_server.log")],
)
logger = logging.getLogger("mealie-mcp")

mcp = FastMCP("mealie")

base_url = os.getenv("MEALIE_BASE_URL")
api_key = os.getenv("MEALIE_API_KEY")
if not base_url or not api_key:
    raise ValueError("MEALIE_BASE_URL and MEALIE_API_KEY must be set")

mealie = MealieClient(base_url, api_key)
register_all_tools(mcp, mealie)

if __name__ == "__main__":
    logger.info({"message": "Starting Mealie MCP Server"})
    mcp.run(transport="stdio")
