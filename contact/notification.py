import httpx
from chat.config import setting


def send_notification(name, contact_info, message, message_id):
    api_key = setting('RESEND_API_KEY')
    sender = setting('RESEND_FROM')
    recipient = setting('CONTACT_NOTIFY_EMAIL') or setting('CONTACT_EMAIL', 'yue.cynthia.zhang@gmail.com')
    if not api_key or not sender or not recipient:
        return 'not_configured'
    try:
        response = httpx.post('https://api.resend.com/emails', headers={'Authorization': f'Bearer {api_key}', 'Idempotency-Key': f'contact/{message_id}'}, json={
            'from': sender, 'to': [recipient], 'subject': 'New message from your website',
            'text': f'You received a message from your website.\n\nName: {name}\nContact: {contact_info or "Not provided"}\n\nMessage:\n{message}\n\nChat history was not included.',
        }, timeout=15)
        return 'accepted' if response.is_success else 'failed'
    except httpx.HTTPError:
        return 'failed'
