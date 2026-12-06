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
