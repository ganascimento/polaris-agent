from polaris.tools.registry import ToolContext, ToolGroup, register_group

META_TOOL_DESCRIPTION = "locale, LLM config, market rates, system status, costs"


def get_tools(context: ToolContext | None = None) -> list:
    return []


register_group(
    ToolGroup(
        name="system",
        meta_tool_description=META_TOOL_DESCRIPTION,
        get_tools=get_tools,
    )
)
