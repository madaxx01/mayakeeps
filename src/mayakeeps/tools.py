"""Tool registry plus workspace file tools, cross-platform terminal tool, search, weather, and news."""
from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Callable

from . import config

MAX_OUTPUT_CHARS = 20000
MAX_WRITE_CHARS = 500_000
MAX_SEARCH_HITS = 200
DEFAULT_COMMAND_TIMEOUT_S = 60
MAX_COMMAND_TIMEOUT_S = 300

_SENSITIVE_DIRS = {".ssh", ".aws", ".gnupg", ".azure", ".kube", ".git"}
_SENSITIVE_NAMES = [
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.pfx",
    "*.p12",
    "*.kdbx",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    "*token*.json",
    "client_secret*",
    "credentials*",
    "secrets.*",
    ".netrc",
    ".git-credentials",
    "auth.json",
]
_SECRET_ENV = re.compile(r"TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|_KEY$|CREDENTIAL", re.I)


class ToolError(Exception):
    """A tool refused or failed; the message goes back to the model verbatim."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict
    handler: Callable[[dict], str]
    needs_approval: bool = False


REGISTRY: dict[str, Tool] = {}


def register(tool: Tool) -> Tool:
    REGISTRY[tool.name] = tool
    return tool


def schemas() -> list[dict]:
    """Tool definitions in OpenAI Responses function-calling format."""
    return [
        {
            "type": "function",
            "name": t.name,
            "description": t.description,
            "parameters": t.parameters,
            "strict": False,
        }
        for t in REGISTRY.values()
    ]


_TYPES = {"string": str, "integer": int, "boolean": bool, "array": list, "object": dict}


def validate(name: str, raw_arguments: str) -> dict:
    tool = REGISTRY.get(name)
    if tool is None:
        raise ToolError(f"unknown tool {name!r}")
    try:
        args = json.loads(raw_arguments or "{}")
    except ValueError:
        raise ToolError("arguments are not valid JSON") from None
    if not isinstance(args, dict):
        raise ToolError("arguments must be a JSON object")
    args = {k: v for k, v in args.items() if v is not None}
    props = tool.parameters.get("properties", {})
    extra = sorted(set(args) - set(props))
    if extra:
        raise ToolError(f"unexpected argument(s): {', '.join(extra)}")
    missing = [k for k in tool.parameters.get("required", []) if k not in args]
    if missing:
        raise ToolError(f"missing argument(s): {', '.join(missing)}")
    for key, value in args.items():
        expected = _TYPES[props[key]["type"]]
        if not isinstance(value, expected) or (expected is int and isinstance(value, bool)):
            raise ToolError(f"{key} must be {props[key]['type']}")
    return args


def execute(name: str, args: dict) -> str:
    return _bounded(REGISTRY[name].handler(args))


def _bounded(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n...[truncated {len(text) - limit} more characters]"


def workspace_roots() -> list[Path]:
    config.TOOL_DEFAULT_WORKSPACE.mkdir(parents=True, exist_ok=True)
    return [p.resolve() for p in [config.TOOL_DEFAULT_WORKSPACE, *config.TOOL_EXTRA_ROOTS]]


def _is_sensitive(path: Path) -> bool:
    parts = [p.lower() for p in path.parts]
    if any(p in _SENSITIVE_DIRS for p in parts[:-1]) or parts[-1] in _SENSITIVE_DIRS:
        return True
    return any(fnmatch.fnmatch(parts[-1], pattern) for pattern in _SENSITIVE_NAMES)


def _within(path: Path, root: Path) -> bool:
    return os.path.normcase(str(path)).startswith(
        os.path.normcase(str(root)).rstrip("\\/") + os.sep
    ) or os.path.normcase(str(path)) == os.path.normcase(str(root))


def resolve_path(raw: str) -> Path:
    roots = workspace_roots()
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = roots[0] / candidate
    path = candidate.resolve()
    if not any(_within(path, root) for root in roots):
        raise ToolError(
            f"{raw} is outside the allowed workspace roots: " + ", ".join(str(r) for r in roots)
        )
    if _is_sensitive(path):
        raise ToolError(f"{raw} looks like a credential or sensitive file; file tools never touch it")
    return path


def _read_file(args):
    path = resolve_path(args["path"])
    if not path.is_file():
        raise ToolError(f"{args['path']} is not a file")
    with path.open("r", encoding="utf-8", errors="replace") as stream:
        text = stream.read(MAX_OUTPUT_CHARS + 1)
    return _bounded(text)


def _list_dir(args):
    path = resolve_path(args.get("path", "."))
    if not path.is_dir():
        raise ToolError(f"{args.get('path', '.')} is not a directory")
    rows = [
        f"{entry.name}/" if entry.is_dir() else f"{entry.name}  ({entry.stat().st_size} bytes)"
        for entry in sorted(path.iterdir(), key=lambda e: e.name.lower())
        if not _is_sensitive(entry)
    ]
    return f"{path}\n" + ("\n".join(rows) or "(empty)")


def _search_files(args):
    root = resolve_path(args.get("path", "."))
    try:
        pattern = re.compile(args["pattern"])
    except re.error as exc:
        raise ToolError(f"invalid regex: {exc}") from None
    hits = []
    for dirpath, dirnames, filenames in os.walk(root):
        safe_dirs = []
        for dirname in dirnames:
            if dirname.lower() in _SENSITIVE_DIRS or dirname in ("node_modules", "__pycache__", ".venv"):
                continue
            try:
                candidate = Path(dirpath) / dirname
                resolve_path(str(candidate))
                if candidate.is_symlink() or (
                    hasattr(candidate, "is_junction") and candidate.is_junction()
                ):
                    continue
                safe_dirs.append(dirname)
            except (ToolError, OSError, RuntimeError):
                continue
        dirnames[:] = safe_dirs
        for filename in filenames:
            try:
                file = resolve_path(str(Path(dirpath) / filename))
                if not file.is_file() or file.stat().st_size > 2_000_000:
                    continue
                lines = file.read_text(encoding="utf-8", errors="strict").splitlines()
            except (ToolError, UnicodeDecodeError, OSError, RuntimeError):
                continue
            for number, line in enumerate(lines, 1):
                if pattern.search(line):
                    hits.append(f"{file}:{number}: {line.strip()[:200]}")
                    if len(hits) >= MAX_SEARCH_HITS:
                        return "\n".join(hits) + f"\n...[stopped at {MAX_SEARCH_HITS} matches]"
    return "\n".join(hits) or "no matches"


def _write_file(args):
    path = resolve_path(args["path"])
    content = args["content"]
    if len(content) > MAX_WRITE_CHARS:
        raise ToolError(f"content exceeds {MAX_WRITE_CHARS} characters")
    if path.exists() and not args.get("overwrite", False):
        raise ToolError(f"{path} already exists; pass overwrite=true to replace it")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="")
    return f"wrote {len(content)} characters to {path}"


def _edit_file(args):
    path = resolve_path(args["path"])
    if not path.is_file():
        raise ToolError(f"{args['path']} is not a file")
    text = path.read_text(encoding="utf-8")
    count = text.count(args["old_text"]) if args["old_text"] else 0
    if count != 1:
        raise ToolError(f"old_text must match exactly once; it matched {count} times")
    path.write_text(text.replace(args["old_text"], args["new_text"], 1), encoding="utf-8", newline="")
    return f"edited {path}"


def _shell() -> list[str]:
    if os.name == "nt":
        exe = shutil.which("pwsh") or shutil.which("powershell")
        if exe:
            return [exe, "-NoProfile", "-NonInteractive", "-Command"]
        return [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c"]
    exe = shutil.which("bash") or "/bin/sh"
    return [exe, "-c"]


def _kill_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        os.killpg(proc.pid, 9)
    proc.wait(timeout=10)


def _run_command(args):
    cwd = resolve_path(args.get("cwd", "."))
    if not cwd.is_dir():
        raise ToolError(f"{cwd} is not a directory")
    timeout = min(max(args.get("timeout_s", DEFAULT_COMMAND_TIMEOUT_S), 1), MAX_COMMAND_TIMEOUT_S)
    env = {k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k)}
    with tempfile.TemporaryFile() as output:
        proc = subprocess.Popen(
            [*_shell(), args["command"]],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
            start_new_session=os.name != "nt",
        )
        try:
            status = f"exit code: {proc.wait(timeout=timeout)}"
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            status = f"timed out after {timeout}s; process tree killed"
        output.seek(0)
        raw = output.read(MAX_OUTPUT_CHARS * 4 + 1)
    text = raw.decode("utf-8", errors="replace")
    return f"{status}\ncwd: {cwd}\n{_bounded(text)}"


def _obj(properties: dict, required: list[str]) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


_S = {"type": "string"}

register(
    Tool(
        "read_file",
        "Read a UTF-8 text file inside MayaKeeps' workspace roots.",
        _obj({"path": _S}, ["path"]),
        _read_file,
    )
)
register(
    Tool(
        "list_dir",
        "List a directory inside MayaKeeps' workspace roots.",
        _obj({"path": _S}, []),
        _list_dir,
    )
)
register(
    Tool(
        "search_files",
        "Regex search of text files under a workspace directory.",
        _obj({"pattern": _S, "path": _S}, ["pattern"]),
        _search_files,
    )
)
register(
    Tool(
        "write_file",
        "Create a text file in the workspace (needs the user's approval). Refuses to replace an existing file unless overwrite is true.",
        _obj({"path": _S, "content": _S, "overwrite": {"type": "boolean"}}, ["path", "content"]),
        _write_file,
        needs_approval=True,
    )
)
register(
    Tool(
        "edit_file",
        "Replace one exact, unique snippet in a workspace file (needs the user's approval).",
        _obj({"path": _S, "old_text": _S, "new_text": _S}, ["path", "old_text", "new_text"]),
        _edit_file,
        needs_approval=True,
    )
)
register(
    Tool(
        "run_command",
        "Run a shell command on the host machine (needs the user's approval). Not sandboxed. cwd defaults to the workspace; timeout_s defaults to 60.",
        _obj({"command": _S, "cwd": _S, "timeout_s": {"type": "integer"}}, ["command"]),
        _run_command,
        needs_approval=True,
    )
)


def _web_search(args):
    from . import search

    try:
        filters = {k: args[k] for k in ("category", "time_range") if k in args}
        results = search.search_web(args["query"], **filters)
    except search.SearchUnavailable as exc:
        raise ToolError(f"web search is unavailable: {exc}") from None
    return search.build_injection(args["query"], results)


register(
    Tool(
        "web_search",
        "Search the web (uses DuckDuckGo by default, or SearXNG when MAYAKEEPS_SEARXNG_URL is set). Prefer weather_today and morning_news for a rundown.",
        _obj(
            {
                "query": _S,
                "category": {"type": "string", "enum": ["general", "news"]},
                "time_range": {"type": "string", "enum": ["day", "month", "year"]},
            },
            ["query"],
        ),
        _web_search,
    )
)


def _weather_today(args):
    from .weather import weather_today

    return json.dumps(weather_today(**args), ensure_ascii=False)


def _morning_news(args):
    from .news import morning_news

    result = morning_news(**args)
    output = json.dumps(result, ensure_ascii=False)
    while len(output) > MAX_OUTPUT_CHARS and result["stories"]:
        result["stories"].pop()
        result["omitted_for_size"] = result.get("omitted_for_size", 0) + 1
        output = json.dumps(result, ensure_ascii=False)
    return output


def _read_news_article(args):
    from .news import read_news_article

    return json.dumps(read_news_article(**args), ensure_ascii=False)


register(
    Tool(
        "weather_today",
        "Get current weather and forecast for a city. Uses MAYAKEEPS_HOME_LOCATION if set, or pass any city and state/country. Uses NWS in the US and Open-Meteo internationally.",
        _obj({"location": _S, "units": {"type": "string", "enum": ["fahrenheit", "celsius"]}}, []),
        _weather_today,
    )
)
register(
    Tool(
        "morning_news",
        "Get dated headlines and summaries from publisher feeds (US/world, AI, tech, cybersecurity, science). Includes source links and occasional photos.",
        _obj({"topic": {"type": "string", "enum": ["all", "us_world", "ai", "tech", "cybersecurity", "science"]}}, []),
        _morning_news,
    )
)
register(
    Tool(
        "read_news_article",
        "Read article text from a supported morning-news publisher for follow-up discussion.",
        _obj({"url": _S}, ["url"]),
        _read_news_article,
    )
)
