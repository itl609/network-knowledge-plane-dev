"""The agentic loop as a LangGraph state machine.

    learner -> scout -> (changes?) -> profiler -> extractor -> classifier
            -> reconciler -> scribe -> publisher
                     \\-> (only reviewer feedback) -> scribe -> publisher
                     \\-> (nothing new, branch still needs its PR) -> publisher
                     \\-> (nothing new) -> END

Each node is one agent with one job. Nodes share serialisable state (ids,
candidates, hashes); services live in the ``RunContext`` captured here.
"""

from __future__ import annotations

import operator
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from nkp.agents import classifier, extractor, learner, profiler, publisher, reconciler, scout, scribe
from nkp.context import RunContext


class LoopState(TypedDict, total=False):
    run_id: str
    branch: str
    open_pr: dict | None
    needs_pr: bool
    changed_item_ids: list[str]
    new_hashes: dict[str, str]
    systems: dict[str, int]
    candidates: list[dict]
    extractor_questions: list[dict]
    failed_item_ids: list[str]
    summaries_refreshed: list[str]
    published: bool
    pr_url: str | None
    trace: Annotated[list[str], operator.add]


AGENTS = {
    "learner": learner.run,
    "scout": scout.run,
    "profiler": profiler.run,
    "extractor": extractor.run,
    "classifier": classifier.run,
    "reconciler": reconciler.run,
    "scribe": scribe.run,
    "publisher": publisher.run,
}


def _node(ctx: RunContext, name: str):
    fn = AGENTS[name]

    async def call(state: LoopState) -> dict[str, Any]:
        ctx.log.info("agent %s: start", name)
        update = await fn(ctx, dict(state)) or {}
        update["trace"] = [name]
        return update

    return call


def _after_scout(ctx: RunContext):
    def route(state: LoopState) -> str:
        if state.get("changed_item_ids"):
            return "profiler"
        r = ctx.report
        if r.rulings_applied or r.approved_on_merge or r.added:  # reviewer feedback changed the wiki
            return "scribe"
        if state.get("needs_pr"):  # branch has unpublished knowledge from a failed run
            return "publisher"
        return END

    return route


def build_graph(ctx: RunContext, checkpointer: Any = None):
    g = StateGraph(LoopState)
    for name in AGENTS:
        g.add_node(name, _node(ctx, name))
    g.add_edge(START, "learner")
    g.add_edge("learner", "scout")
    g.add_conditional_edges("scout", _after_scout(ctx), ["profiler", "scribe", "publisher", END])
    g.add_edge("profiler", "extractor")
    g.add_edge("extractor", "classifier")
    g.add_edge("classifier", "reconciler")
    g.add_edge("reconciler", "scribe")
    g.add_edge("scribe", "publisher")
    g.add_edge("publisher", END)
    return g.compile(checkpointer=checkpointer)


def mermaid(ctx: RunContext) -> str:
    return build_graph(ctx).get_graph().draw_mermaid()


def checkpoint_path(ctx: RunContext) -> Path:
    return ctx.work_dir / "checkpoints.sqlite"
