"""Knowledge-graph retrieval node (spec 11 FR-6.2): calls ``graph_search`` and writes ``graph_context``."""

from src.agents.retrieval_agent import RetrievalAgent
from src.agents.state import ROUTE_GRAPH
from src.agents.tools import RetrievalTool, graph_search


class GraphAgent(RetrievalAgent):
    source = ROUTE_GRAPH
    state_key = "graph_context"
    tool_name = "graph_search"

    def __init__(self, tool: RetrievalTool = graph_search) -> None:
        super().__init__(tool)
