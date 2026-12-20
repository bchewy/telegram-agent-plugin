# /// script
# requires-python = ">=3.11"
# dependencies = ["jsonschema>=4.23", "pillow>=11", "pyyaml>=6"]
# ///
"""Build a local desktop review draft from one Git commit, without uploading."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import stat
import subprocess
import tomllib
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import jsonschema
from PIL import Image
import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILLS = "aggregate login manage-groups media-inspect search send summarize triage-unread".split()
MODULES = (
    "__init__ __main__ auth backend cache client helpers legacy_serve models proxy "
    "runtime_paths safety server session_store stdio_proxy"
).split()
TOOLS = "__init__ account cache contacts dialogs extras groups media messages".split()
SCRIPTS = "extract_video_frames inspect_bubble make_contact_sheet transcribe_media".split()
# Keep this list explicit. A checkout can also contain credentials, build products,
# screenshots, compatibility files, tests and cached private content.
FILES = {
    "plugin.json", "mcp.json", "mcp_server/pyproject.toml", "mcp_server/uv.lock",
    "docs/privacy.md", "docs/terms.md", "assets/chat-search.png",
    "skills/telegram-media-inspect/agents/openai.yaml",
    *(f"skills/telegram-{name}/SKILL.md" for name in SKILLS),
    *(f"skills/telegram-media-inspect/scripts/{name}.sh" for name in SCRIPTS),
    *(f"mcp_server/src/codex_telegram/{name}.py" for name in MODULES),
    *(f"mcp_server/src/codex_telegram/tools/{name}.py" for name in TOOLS),
}


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def verify(path, files, revision):
    """Check the bytes actually stored, including the generated manifest."""
    with ZipFile(path) as archive:
        check(path.stat().st_size <= 100_000_000 and archive.testzip() is None, "ZIP size or CRC")
        check(sorted(archive.namelist()) == sorted(files), "duplicate or unexpected member")
        for entry in archive.infolist():
            name = entry.filename
            check(stat.S_ISREG(entry.external_attr >> 16), name)
            check(entry.file_size <= 5 * 1024**2 and archive.read(name) == files[name], name)
            if name.endswith("/SKILL.md"):
                raw = archive.read(name).decode()
                check(raw.startswith("---\n") and entry.file_size <= 1024**2, name)
                data = yaml.safe_load(raw.split("---\n", 2)[1])
                check(data["name"] == Path(name).parent.name and data["description"].strip(), name)
            elif name.endswith(".yaml"):
                policy = yaml.safe_load(archive.read(name))["policy"]
                check(policy == {"allow_implicit_invocation": False}, name)
        plugin = json.loads(archive.read("plugin.json"))
        mcp = json.loads(archive.read("mcp.json"))
        for kind, obj in (("plugin", plugin), ("mcp", mcp)):
            schema = f"tests/telegram_mcp/schemas/agent-plugins-1.0.0-{kind}.schema.json"
            jsonschema.validate(obj, json.loads(git("show", f"{revision}:{schema}")))
        project = tomllib.loads(archive.read("mcp_server/pyproject.toml").decode())["project"]
        check(re.fullmatch(r"\d+\.\d+\.\d+", plugin["version"]), "version")
        check(project["version"] == plugin["version"] and plugin["name"] == "telegram", "identity")
        check(set(mcp["mcpServers"]) == {"telegram_personal"}, "server count")
        server = mcp["mcpServers"]["telegram_personal"]
        check(server["type"] == "stdio" and server["command"] == "uv", "local MCP only")
        check(server["args"] == ["run", "--locked", "--project", "${PLUGIN_ROOT}/mcp_server",
                                 "codex-telegram", "serve"], "launch command")
        check(server["env"] == {"UV_PROJECT_ENVIRONMENT": "${PLUGIN_DATA}/uv-env"}, "environment")
        ext = plugin["extensions"]["com.openai"]
        check("apps" not in plugin and "apps" not in ext, "private binding")
        ui = ext["interface"]
        for key, limit in (("shortDescription", 30), ("displayName", 30), ("longDescription", 4000)):
            check(0 < len(ui[key].strip()) <= limit and "\n" not in ui[key], key)
        check(ui["category"] == "Communication", "category")
        starters = ui["defaultPrompt"]
        check(0 < len(starters) <= 3 and len({" ".join(v.split()) for v in starters}) == len(starters),
              "starter count or duplicate")
        for prompt in starters:
            check(0 < len(prompt.strip()) <= 128 and "@" not in prompt and "\n" not in prompt, prompt)
        for key in ("websiteURL", "supportURL", "privacyPolicyURL", "termsOfServiceURL"):
            url = urlsplit(ui[key])
            check(url.scheme == "https" and url.netloc == "github.com" and len(ui[key]) <= 1024, key)
        for key in ("logo", "composerIcon"):
            check(ui[key] == "./assets/chat-search.png", key)
            with Image.open(io.BytesIO(archive.read(ui[key][2:]))) as image:
                image.load()
                check(image.format == "PNG" and 256 <= image.width == image.height <= 4096, key)
        review = ext["review"]
        check(set(review) == {"prompts", "test_cases"}, "unexpected review material")
        check(0 < len(review["prompts"]) <= 20 and all(0 < len(p.strip()) <= 4000
              for p in review["prompts"]), "review prompts")
        check(ext["publication"]["release_notes"].strip(), "release notes")
        for kind, count in (("positive", 5), ("negative", 3)):
            cases = review["test_cases"][kind]
            check(len(cases) == count, kind)
            keys = {"description", "prompt"}
            if kind == "positive":
                keys |= {"tools_triggered", "expected_behavior"}
            for case in cases:
                check(set(case) == keys and all(isinstance(v, str) and v.strip()
                      for v in case.values()), kind)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    path = args.output.resolve()
    check(path.suffix == ".zip" and not path.is_relative_to(ROOT / "telegram"), "output path")
    revision = git("rev-parse", "HEAD").decode().strip()
    files = {name: git("show", f"{revision}:telegram/{name}") for name in FILES}
    files["LICENSE"] = git("show", f"{revision}:LICENSE")
    manifest = json.loads(files["plugin.json"])
    metadata = json.loads(git("show", f"{revision}:review/openai.json"))
    manifest["extensions"] = {"com.openai": metadata}
    files["plugin.json"] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
    with ZipFile(path, "x") as archive:
        for name, data in sorted(files.items()):
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | (0o755 if name.endswith(".sh") else 0o644)) << 16
            archive.writestr(info, data, compress_type=ZIP_DEFLATED)
    verify(path, files, revision)
    print(f"Local draft only. {revision} / {len(files)} files / {path.stat().st_size} bytes")
    print(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}")


if __name__ == "__main__":
    main()
