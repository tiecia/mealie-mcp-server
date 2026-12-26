from mealie import MealieClient
from mcp.server.fastmcp import FastMCP

from .household import register_household_tools
from .legacy import register_legacy_tools
from .mealplans import register_mealplan_tools
from .organizers import register_organizer_tools
from .recipes import register_recipe_tools
from .shopping import register_shopping_tools


def register_all_tools(mcp: FastMCP, mealie: MealieClient) -> None:
    register_recipe_tools(mcp, mealie)
    register_organizer_tools(mcp, mealie)
    register_shopping_tools(mcp, mealie)
    register_mealplan_tools(mcp, mealie)
    register_household_tools(mcp, mealie)
    register_legacy_tools(mcp, mealie)
