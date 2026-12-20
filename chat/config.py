import os
import re
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / '.env')


def setting(name, default=''):
    return os.getenv(name, default).strip()


def gemini_keys():
    backup_names = sorted(
        (name for name in os.environ if re.fullmatch(r'GEMINI_API_KEY_BACKUP_[1-9][0-9]*', name)),
        key=lambda name: int(name.rsplit('_', 1)[1]),
    )
    return list(dict.fromkeys(value for name in ['GEMINI_API_KEY', *backup_names] if (value := setting(name))))
