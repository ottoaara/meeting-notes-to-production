import io
import time
import anthropic
from pathlib import Path

from .config import load_agent_config, save_agent_config
from .msg_parser import parse_msg

SYSTEM_PROMPT = """You are a PRD (Product Requirements Document) maintenance agent.

Each session you will:
1. Read the current PRD at /workspace/prd.md
2. Read all meeting notes in /workspace/notes/ (plain text files; .msg emails are pre-converted to .txt)
3. Identify new requirements, changes, clarifications, or decisions that are not yet reflected in the PRD
4. Update the PRD to incorporate those findings
5. Write the final updated PRD to /mnt/session/outputs/prd_updated.md
6. Report a concise summary of every change you made

Update guidelines:
- Add new requirements into the appropriate existing section, or create a new section when nothing fits
- Update existing requirements when meetings clarify or change them; keep the original intent visible
- Append to a "## Change Log" section at the bottom of the document (create it if absent) noting what changed and which meeting file it came from
- Preserve all existing structure, formatting, and content that was not affected
- Never silently drop requirements; if a meeting explicitly deprecated something, mark it deprecated with a note rather than deleting it

You must write the updated file before finishing — /mnt/session/outputs/prd_updated.md is required output."""

MA_BETA = "managed-agents-2026-04-01"
FILES_BETA = "files-api-2025-04-14"


def setup(client: anthropic.Anthropic) -> None:
    """One-time: create environment + agent and persist their IDs."""
    print("Creating cloud environment...")
    env = client.beta.environments.create(
        name="prd-updater-env",
        config={"type": "cloud", "networking": {"type": "unrestricted"}},
    )
    print(f"  env_id: {env.id}")

    print("Creating agent...")
    agent = client.beta.agents.create(
        name="PRD Updater",
        model="claude-opus-4-8",
        system=SYSTEM_PROMPT,
        tools=[{"type": "agent_toolset_20260401", "default_config": {"enabled": True}}],
    )
    print(f"  agent_id: {agent.id}  version: {agent.version}")

    save_agent_config(agent.id, env.id)
    print("Setup complete — ready to run sessions.")


def run_session(
    client: anthropic.Anthropic,
    prd_path: Path,
    note_paths: list[Path],
) -> Path:
    """Run one PRD update session. Returns path to the (now-updated) PRD."""
    config = load_agent_config()

    resources = _upload_files(client, prd_path, note_paths)

    print("Creating session...")
    session = client.beta.sessions.create(
        agent={"type": "agent", "id": config["agent_id"]},
        environment_id=config["env_id"],
        resources=resources,
    )
    print(f"  session_id: {session.id}")

    print("\nAgent running...\n" + "-" * 60)
    with client.beta.sessions.events.stream(session_id=session.id) as stream:
        client.beta.sessions.events.send(
            session_id=session.id,
            events=[{
                "type": "user.message",
                "content": [{"type": "text", "text": "Process the meeting notes and update the PRD."}],
            }],
        )
        for event in stream:
            if event.type == "agent.message":
                for block in event.content:
                    if block.type == "text":
                        print(block.text, end="", flush=True)
            elif event.type == "session.status_idle":
                print("\n" + "-" * 60)
                break
            elif event.type == "session.status_terminated":
                print("\n" + "-" * 60)
                break

    return _download_updated_prd(client, session.id, prd_path)


def _upload_files(
    client: anthropic.Anthropic,
    prd_path: Path,
    note_paths: list[Path],
) -> list[dict]:
    resources: list[dict] = []

    print(f"Uploading PRD: {prd_path.name}")
    with prd_path.open("rb") as f:
        prd_file = client.beta.files.upload(file=(prd_path.name, f, "text/markdown"))
    resources.append({
        "type": "file",
        "file_id": prd_file.id,
        "mount_path": "/workspace/prd.md",
    })

    for path in note_paths:
        if path.suffix.lower() == ".msg":
            print(f"Parsing email: {path.name}")
            text = parse_msg(path)
            filename = path.stem + ".txt"
            buf = io.BytesIO(text.encode("utf-8"))
            uploaded = client.beta.files.upload(file=(filename, buf, "text/plain"))
        else:
            print(f"Uploading note: {path.name}")
            with path.open("rb") as f:
                uploaded = client.beta.files.upload(file=(path.name, f, "text/plain"))

        resources.append({
            "type": "file",
            "file_id": uploaded.id,
            "mount_path": f"/workspace/notes/{filename if path.suffix.lower() == '.msg' else path.name}",
        })

    return resources


def _download_updated_prd(
    client: anthropic.Anthropic,
    session_id: str,
    original_prd: Path,
) -> Path:
    time.sleep(2)  # brief indexing lag after session idle

    files = client.beta.files.list(
        scope_id=session_id,
        betas=[MA_BETA],
    )

    for f in files.data:
        if "prd_updated" in (f.filename or ""):
            backup = original_prd.with_suffix(".bak.md")
            original_prd.rename(backup)
            print(f"Backup saved: {backup}")

            content = client.beta.files.download(f.id)
            content.write_to_file(str(original_prd))
            print(f"PRD updated: {original_prd}")
            return original_prd

    raise RuntimeError(
        "Agent did not produce /mnt/session/outputs/prd_updated.md — check the session output above."
    )
