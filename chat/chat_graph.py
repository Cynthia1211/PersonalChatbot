from typing import Any, Literal, TypedDict
from langgraph.graph import END, START, StateGraph
from langchain_core.runnables import RunnableConfig
from .intent_router import classify
from .chunk_builder import build_chunks, source_metadata
from .grounded_context import build_context
from .answer_generator import personal_answer, general_answer
from contact.assistant import contact_answer


class State(TypedDict, total=False):
    message: str
    history: list[dict[str, Any]]
    intent: Literal['personal', 'general', 'contact']
    answer: str
    sources: list[dict[str, str]]
    action: dict[str, str]
    wants_resume: bool


def build_graph(llm):
    def route(state, config: RunnableConfig):
        options = config.get('configurable', {})
        if options.get('progress'): options['progress']('routing')
        return classify(llm, state['message'], state.get('history', []))

    def personal(state, config: RunnableConfig):
        options = config.get('configurable', {})
        if options.get('progress'): options['progress']('retrieving')
        history = state.get('history', [])
        chunks = build_chunks(state['message'], history)
        if options.get('progress'): options['progress']('answering')
        return {'answer': personal_answer(llm, state['message'], history, build_context(chunks), options.get('answer_delta'), wants_resume=state.get('wants_resume', False)), 'sources': source_metadata(chunks)}

    def general(state, config: RunnableConfig):
        options = config.get('configurable', {})
        if options.get('progress'): options['progress']('answering')
        return {'answer': general_answer(llm, state['message'], state.get('history', []), options.get('answer_delta'), wants_resume=state.get('wants_resume', False)), 'sources': []}

    def contact(state, config: RunnableConfig):
        options = config.get('configurable', {})
        if options.get('progress'): options['progress']('answering')
        answer = contact_answer(llm, state['message'], state.get('history', []), options.get('answer_delta'), wants_resume=state.get('wants_resume', False))
        return {'answer': answer, 'sources': [], 'action': {'type': 'open_contact_form'}}

    graph = StateGraph(State)
    for name, fn in [('route', route), ('personal', personal), ('general', general), ('contact', contact)]:
        graph.add_node(name, fn)
    graph.add_edge(START, 'route')
    graph.add_conditional_edges('route', lambda state: state['intent'], {'personal': 'personal', 'general': 'general', 'contact': 'contact'})
    for name in ('personal', 'general', 'contact'):
        graph.add_edge(name, END)
    return graph.compile()

# command to get Mermaid code for https://mermaid.ai/app/dashboard
# python -c 'from chat.chat_graph import build_graph; from chat.gemini import Gemini; print(build_graph(Gemini()).get_graph().draw_mermaid())'
