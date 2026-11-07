import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("AMO_DOMAIN", "example.amocrm.ru")
os.environ.setdefault("AMO_TOKEN", "test")
os.environ.setdefault("WHISPER_API_KEY", "test")
os.environ.setdefault("DEEPSEEK_API_KEY", "test")
os.environ.setdefault("PBX_ORIGIN", "https://pbx.example.com")
os.environ.setdefault("PBX_PROXY", "http://10.0.0.1:8845")
