"""Keep import-time scrapbook initialization and provider state out of the real journal."""
from tempfile import TemporaryDirectory

import pytest


def pytest_configure(config):
    temp = TemporaryDirectory(prefix="mayakeeps-tests-")
    config.add_cleanup(temp.cleanup)
    env = pytest.MonkeyPatch()
    config.add_cleanup(env.undo)
    for name in ("DB_PATH", "MEMORY_DB_PATH", "CHATGPT_DIR", "OPENAI_DIR", "GEMINI_DIR"):
        env.delenv("MAYAKEEPS_" + name, raising=False)
    env.setenv("MAYAKEEPS_DATA_DIR", temp.name)
    env.setenv("MAYAKEEPS_STATE_DIR", temp.name)
