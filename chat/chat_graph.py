from typing import Any, Literal, TypedDict
from langgraph.graph import END, START, StateGraph
from langchain_core.runnables import RunnableConfig
from .tool_selector import select_tools
from . import agent_tools
from .answer_generator import personal_answer, general_answer
from contact.assistant import contact_answer


class State(TypedDict, total=False):
    message: str
    history: list[dict[str, Any]]
    tools: list[str]
    intent: Literal['personal', 'general', 'contact']
    context: list[dict[str, Any]]
    contact_email: str
    answer: str
    sources: list[dict[str, str]]
    actions: list[dict[str, str]]


def build_graph(llm):
    def select(state, config: RunnableConfig):
        options = config.get('configurable', {})
        if options.get('progress'): options['progress']('routing')
        return {'tools': select_tools(llm, state['message'], state.get('history', []))}

    def execute(state, config: RunnableConfig):
        selected = state['tools']
        result = {'sources': [], 'actions': []}
        if 'search_knowledge' in selected:
            progress = config.get('configurable', {}).get('progress')
            if progress: progress('retrieving')
            result.update(agent_tools.search_knowledge(state['message'], state.get('history', [])))
        if 'get_contact_options' in selected:
            contact = agent_tools.get_contact_options()
            result['contact_email'] = contact['contact_email']
            result['actions'].append(contact['action'])
        if 'get_resume' in selected:
            result['actions'].append(agent_tools.get_resume())
        # Keep the existing public intent contract for older clients.
        result['intent'] = 'personal' if 'search_knowledge' in selected else 'contact' if 'get_contact_options' in selected else 'general'
        return result

    def answer(state, config: RunnableConfig):
        options = config.get('configurable', {})
        if options.get('progress'): options['progress']('answering')
        message, history = state['message'], state.get('history', [])
        delta = options.get('answer_delta')
        if 'search_knowledge' in state['tools']:
            text = personal_answer(llm, message, history, state['context'], delta, tools=state['tools'], contact_email=state.get('contact_email'))
        elif 'get_contact_options' in state['tools']:
            text = contact_answer(llm, message, history, delta, tools=state['tools'], contact_email=state.get('contact_email'))
        else:
            text = general_answer(llm, message, history, delta, tools=state['tools'])
        return {'answer': text}

    graph = StateGraph(State)
    for name, fn in [('select_tools', select), ('execute_tools', execute), ('answer', answer)]:
        graph.add_node(name, fn)
    graph.add_edge(START, 'select_tools')
    graph.add_edge('select_tools', 'execute_tools')
    graph.add_edge('execute_tools', 'answer')
    graph.add_edge('answer', END)
    return graph.compile()

# python -c 'from chat.chat_graph import build_graph; from chat.gemini import Gemini; print(build_graph(Gemini()).get_graph().draw_mermaid())'
