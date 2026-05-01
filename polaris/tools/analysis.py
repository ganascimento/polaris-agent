from polaris.tools.registry import ToolContext, ToolGroup, register_group

META_TOOL_DESCRIPTION = "financial decision evaluation via multi-agent debate"


def get_tools(context: ToolContext | None = None) -> list:
    return []


register_group(
    ToolGroup(
        name="analysis",
        meta_tool_description=META_TOOL_DESCRIPTION,
        get_tools=get_tools,
    )
)
