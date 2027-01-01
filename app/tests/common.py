"""The settings that the tests use. Import this before app."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.update(LANGUAGES_ALWAYS='en,zh,pt,it', OLLAMA_URL='http://127.0.0.1:9', SUBGEN_URL='http://127.0.0.1:9', TIDY_NAMES='true', MERGE_PAUSE='0')

import app  # noqa: E402

app.model_can = app.SOURCES  # As if Ollama had it
