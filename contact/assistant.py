import json
from chat.answer_generator import ASSISTANT
from chat.config import setting


def contact_answer(llm, message, history, on_delta=None):
    prompt = json.dumps({'message': message, 'history': history, 'contact_email': setting('CONTACT_EMAIL', 'yue.cynthia.zhang@gmail.com')}, ensure_ascii=False)
    instruction = ASSISTANT + (
        ' The visitor wants to contact Yue Zhang. In one or two short sentences, first give the supplied contact_email if it is nonempty, '
        'then mention that they can alternatively use the leave-a-message form link provided by the website. '
        'If contact_email is empty, offer only the form. Never invent an email address. The website displays the form link separately. '
        'Do not ask whether to open the form, describe its fields or mention chat history. '
        'Do not create links, buttons, or bracketed placeholders in your text, and never claim a message has been sent.'
    )
    return llm.stream_answer(prompt, instruction, on_delta) if on_delta else llm.generate(prompt, instruction)
