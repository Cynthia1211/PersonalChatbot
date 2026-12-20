from uuid import uuid4
from knowledge_sources.supabase import request


def save_message(name, contact_info, message):
    message_id = str(uuid4())
    request('POST', 'contact_messages', json={'id': message_id, 'name': name, 'contact_info': contact_info, 'message': message, 'notification_status': 'pending'})
    return message_id


def update_notification(message_id, status):
    request('PATCH', 'contact_messages', params={'id': f'eq.{message_id}'}, json={'notification_status': status})
