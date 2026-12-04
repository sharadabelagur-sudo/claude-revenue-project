"""Vector retrieval node (spec 11 FR-6.1): calls ``vector_search`` and writes ``vector_context``."""

from src.agents.retrieval_agent import RetrievalAgent
from src.agents.state import ROUTE_VECTOR
from src.agents.tools import RetrievalTool, vector_search


class VectorAgent(RetrievalAgent):
    source = ROUTE_VECTOR
    state_key = "vector_context"
    tool_name = "vector_search"

    def __init__(self, tool: RetrievalTool = vector_search) -> None:
        super().__init__(tool)
