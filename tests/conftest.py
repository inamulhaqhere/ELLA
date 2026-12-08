"""Point the key store at a throwaway file for the whole test run.

Keys the owner saved from the browser live in ``var/keys.json`` and are merged
into the process environment when the server starts. A test process that read
that file would pick the owner's provider and embedding model, so the suite
would pass on a clean checkout and fail on the owner's own machine. Setting the
override before any test module is imported keeps both cases identical.
"""
import os
import tempfile
from pathlib import Path

os.environ["ELLA_KEYS_FILE"] = str(Path(tempfile.mkdtemp(prefix="ella-keys-")) / "keys.json")

# Same reason for the brain keys this machine exports (the vault keeps a Google
# AI Studio key in GOOGLE_AI_STUDIO_KEY): with a real key visible the suite
# reaches the vendors — a live agent eval that costs money, and chat tests whose
# fakes only know the old call shape. Cleared here, suite runs offline.
for _name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY",
              "GOOGLE_AI_STUDIO_KEY", "OPENROUTER_API_KEY", "GROQ_API_KEY",
              "MISTRAL_API_KEY", "DEEPSEEK_API_KEY", "AZURE_OPENAI_KEY",
              "ELLA_LLM_PROVIDER", "ELLA_LLM_CHAIN", "ELLA_LLM_URL",
              "ELLA_CUSTOM_LLM_URL", "ELLA_CUSTOM_LLM_KEY"):
    os.environ.pop(_name, None)
