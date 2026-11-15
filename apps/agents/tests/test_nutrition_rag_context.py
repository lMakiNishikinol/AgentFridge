"""A fixed authority view must not query an unrelated nutrition catalogue."""
from test_analysis_consumption import NOW, payload
from fridge_agents.analysis.graph import build_analysis_agent
from fridge_agents.analysis.handoff import AnalysisContext
from fridge_agents.analysis.tools import build_view_tools


def test_fixed_view_does_not_query_unrelated_catalogue(payload):
    class ForbiddenRag:
        def suggest(self, *args):
            raise AssertionError("fixed view must not query an unrelated catalogue")

    context = AnalysisContext.model_validate(payload)
    state = build_analysis_agent(build_view_tools(context), clock=lambda: NOW,
                                 nutrition_rag=ForbiddenRag()).invoke(
        {"input": payload["effective_input"]})
    assert state["result"].nutrition_record_id == "nutrition_demo"
    assert "nutrition_suggestions" not in state
