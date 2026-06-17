import os
import sys
from dataclasses import dataclass, field

import httpx

MODEL = "claude-opus-4-8"
DIVIDER = "─" * 60


@dataclass
class DiagramSpec:
    title: str
    mermaid_code: str
    caption: str
    placement: str  # header | after-intro | middle | conclusion


@dataclass
class PhotoSpec:
    caption: str
    placement: str
    query: str
    url: str = ""
    thumbnail_url: str = ""
    source_page: str = ""


@dataclass
class VisualPlan:
    summary: str = ""
    diagrams: list[DiagramSpec] = field(default_factory=list)
    photos: list[PhotoSpec] = field(default_factory=list)


# ── detection ─────────────────────────────────────────────────────────────────

_DETECT_SYSTEM = """You are a visual content strategist for LinkedIn articles.
Analyze the article and identify where diagrams or photos would genuinely improve
clarity, credibility, or engagement — not for decoration."""

_DETECT_FORMAT = """
Respond with ONLY the following structured format — no prose, no extra lines:

---SUMMARY---
One or two sentences on what visuals this article needs and why.

---DIAGRAMS---
(List 0–2 diagrams. Each entry is exactly 3 lines: title, placement, description.)
title: <concise diagram title>
placement: <header | after-intro | middle | conclusion>
description: <one sentence describing what the diagram shows>

---PHOTOS---
(List 0–2 photos. Each entry is exactly 3 lines: caption, placement, query.)
caption: <caption the reader will see>
placement: <header | after-intro | middle | conclusion>
query: <5–8 word search query to find a high-quality free image>
"""


def detect_opportunities(client, voiced_draft: str) -> VisualPlan:
    print(f"\n{DIVIDER}\n  V1/3  Visual Opportunity Detection\n{DIVIDER}\n")
    response = client.messages.create(
        model=MODEL,
        max_tokens=1000,
        system=_DETECT_SYSTEM,
        messages=[{
            "role": "user",
            "content": (
                f"Article to analyze:\n\n{voiced_draft}"
                f"\n\n{_DETECT_FORMAT}"
            ),
        }],
    )
    raw = response.content[0].text
    print(raw)
    return _parse_detection(raw)


def _parse_detection(raw: str) -> VisualPlan:
    plan = VisualPlan()
    sections = _split_sections(raw, ["SUMMARY", "DIAGRAMS", "PHOTOS"])

    plan.summary = sections.get("SUMMARY", "").strip()

    for block in _parse_blocks(sections.get("DIAGRAMS", ""),
                                ["title", "placement", "description"]):
        plan.diagrams.append(DiagramSpec(
            title=block.get("title", ""),
            mermaid_code="",
            caption="",
            placement=block.get("placement", "middle"),
        ))

    for block in _parse_blocks(sections.get("PHOTOS", ""),
                                ["caption", "placement", "query"]):
        plan.photos.append(PhotoSpec(
            caption=block.get("caption", ""),
            placement=block.get("placement", "header"),
            query=block.get("query", ""),
        ))

    return plan


# ── diagram generation ────────────────────────────────────────────────────────

_DIAGRAM_SYSTEM = """You are an expert at creating Mermaid.js diagram code.
Produce clean, simple diagrams that render well as LinkedIn visuals.
Use flowchart LR or TD for process flows, graph for networks.
Keep node labels short (2–5 words). No more than 8 nodes."""


def generate_diagrams(client, plan: VisualPlan, article: str) -> None:
    if not plan.diagrams:
        return
    print(f"\n{DIVIDER}\n  V2a/3  Diagram Generation\n{DIVIDER}\n")
    for diagram in plan.diagrams:
        print(f"  Generating: {diagram.title}")
        response = client.messages.create(
            model=MODEL,
            max_tokens=600,
            system=_DIAGRAM_SYSTEM,
            messages=[{
                "role": "user",
                "content": (
                    f"Create a Mermaid.js diagram titled '{diagram.title}'.\n"
                    f"It will appear at: {diagram.placement}\n\n"
                    f"Article context (first 400 words):\n{article[:1500]}\n\n"
                    "Respond with ONLY the raw Mermaid code block — no prose, "
                    "no ``` fences, no explanation. Start directly with the diagram type keyword."
                ),
            }],
        )
        diagram.mermaid_code = response.content[0].text.strip()

        # Generate caption
        cap_resp = client.messages.create(
            model=MODEL,
            max_tokens=80,
            messages=[{
                "role": "user",
                "content": (
                    f"Write a one-sentence LinkedIn image caption for a diagram titled "
                    f"'{diagram.title}'. Be specific and professional. No quotes."
                ),
            }],
        )
        diagram.caption = cap_resp.content[0].text.strip()
        print(f"  Caption: {diagram.caption}\n")


# ── photo search ──────────────────────────────────────────────────────────────

def search_photos(plan: VisualPlan) -> None:
    if not plan.photos:
        return

    unsplash_key = os.environ.get("UNSPLASH_ACCESS_KEY", "")
    brave_key = os.environ.get("BRAVE_API_KEY", "")

    if unsplash_key:
        print(f"\n{DIVIDER}\n  V2b/3  Photo Search (Unsplash)\n{DIVIDER}\n")
        for photo in plan.photos:
            _search_unsplash(photo, unsplash_key)
    elif brave_key:
        print(f"\n{DIVIDER}\n  V2b/3  Photo Search (Brave Images)\n{DIVIDER}\n")
        for photo in plan.photos:
            _search_brave(photo, brave_key)
    else:
        print(f"\n{DIVIDER}\n  V2b/3  Photo Search\n{DIVIDER}")
        print("  No image API key found. Add UNSPLASH_ACCESS_KEY to .env for automatic photo search.")
        print("  Free key at: https://unsplash.com/developers  (takes ~2 minutes)")
        print("  Search queries saved to visual_plan.md so you can find photos manually.\n")


def _search_unsplash(photo: PhotoSpec, access_key: str) -> None:
    print(f"  Searching Unsplash: {photo.query}")
    try:
        resp = httpx.get(
            "https://api.unsplash.com/search/photos",
            headers={"Authorization": f"Client-ID {access_key}"},
            params={
                "query": photo.query,
                "per_page": 5,
                "orientation": "landscape",
                "content_filter": "high",
            },
            timeout=10,
        )
        resp.raise_for_status()
        results = resp.json().get("results", [])
        if results:
            best = results[0]
            photo.url = best["urls"]["regular"]
            photo.thumbnail_url = best["urls"]["small"]
            photo.source_page = best["links"]["html"]
            photographer = best.get("user", {}).get("name", "Unsplash")
            photo.attribution = f"Photo by {photographer} on Unsplash"
            print(f"  Found: {photo.url[:80]}...")
        else:
            print("  No results found.")
    except Exception as e:
        print(f"  Search failed: {e}")


def _search_brave(photo: PhotoSpec, api_key: str) -> None:
    print(f"  Searching Brave: {photo.query}")
    try:
        resp = httpx.get(
            "https://api.search.brave.com/res/v1/images/search",
            headers={
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
                "X-Subscription-Token": api_key,
            },
            params={"q": photo.query + " professional", "count": 5, "safesearch": "strict"},
            timeout=10,
        )
        resp.raise_for_status()
        results = resp.json().get("results", [])
        if results:
            best = results[0]
            photo.url = best.get("properties", {}).get("url", "") or best.get("url", "")
            photo.thumbnail_url = best.get("thumbnail", {}).get("src", "")
            photo.source_page = best.get("url", "")
            print(f"  Found: {photo.url[:80]}...")
        else:
            print("  No results found.")
    except Exception as e:
        print(f"  Search failed: {e}")


# ── checkpoint ────────────────────────────────────────────────────────────────

def visual_checkpoint(plan: VisualPlan) -> None:
    print(f"\n{'═' * 60}")
    print("  CHECKPOINT — Visual Plan Review")
    print(f"{'═' * 60}")
    print(f"\n  Diagrams planned: {len(plan.diagrams)}")
    for d in plan.diagrams:
        print(f"    • [{d.placement}] {d.title}")
    print(f"  Photos planned: {len(plan.photos)}")
    for p in plan.photos:
        print(f"    • [{p.placement}] {p.caption[:60]}")

    if not sys.stdin.isatty():
        print("\n[Non-interactive — visual plan approved automatically]\n")
        return

    print("\nPress Enter to approve, or describe any changes:\n")
    response = input("> ").strip()
    if response:
        print(f"\nNote recorded: {response}")
        print("(Apply revisions manually to the saved visual plan if needed.)\n")


# ── save ──────────────────────────────────────────────────────────────────────

def save_visuals(plan: VisualPlan, output_dir) -> None:
    from pathlib import Path
    vis_dir = Path(output_dir) / "visuals"
    diag_dir = vis_dir / "diagrams"
    photo_dir = vis_dir / "photos"
    diag_dir.mkdir(parents=True, exist_ok=True)
    photo_dir.mkdir(parents=True, exist_ok=True)

    # Visual plan overview
    lines = [f"# Visual Plan\n", f"{plan.summary}\n"]

    if plan.diagrams:
        lines.append("\n## Diagrams\n")
        for i, d in enumerate(plan.diagrams, 1):
            slug = f"diagram_{i}"
            mmd_path = diag_dir / f"{slug}.mmd"
            mmd_path.write_text(d.mermaid_code + "\n")
            lines.append(f"### {i}. {d.title}\n")
            lines.append(f"- **Placement:** {d.placement}\n")
            lines.append(f"- **Caption:** {d.caption}\n")
            lines.append(f"- **File:** `visuals/diagrams/{slug}.mmd`\n")
            lines.append(f"- **Render:** paste into [mermaid.live](https://mermaid.live)\n\n")
            lines.append(f"```mermaid\n{d.mermaid_code}\n```\n\n")

    if plan.photos:
        lines.append("\n## Photos\n")
        for i, p in enumerate(plan.photos, 1):
            lines.append(f"### {i}. {p.caption}\n")
            lines.append(f"- **Placement:** {p.placement}\n")
            lines.append(f"- **Search query used:** {p.query}\n")
            if p.url:
                lines.append(f"- **Image URL:** {p.url}\n")
            if p.source_page:
                lines.append(f"- **Source page:** {p.source_page}\n")
            if p.thumbnail_url:
                lines.append(f"- **Thumbnail:** {p.thumbnail_url}\n")
            lines.append("\n")

    (vis_dir / "visual_plan.md").write_text("".join(lines))
    print(f"  visuals/visual_plan.md  — full visual plan")
    if plan.diagrams:
        print(f"  visuals/diagrams/       — {len(plan.diagrams)} Mermaid diagram(s)")
    if plan.photos:
        print(f"  visuals/photos/         — {len(plan.photos)} photo URL(s)")


# ── helpers ───────────────────────────────────────────────────────────────────

def _split_sections(text: str, markers: list[str]) -> dict[str, str]:
    sections: dict[str, str] = {}
    current: str | None = None
    for line in text.splitlines():
        stripped = line.strip()
        matched = False
        for m in markers:
            if stripped == f"---{m}---":
                current = m
                matched = True
                break
        if not matched and current is not None:
            sections[current] = sections.get(current, "") + line + "\n"
    return sections


def _parse_blocks(text: str, keys: list[str]) -> list[dict[str, str]]:
    blocks: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            if current:
                blocks.append(current)
                current = {}
            continue
        for key in keys:
            if line.startswith(f"{key}:"):
                current[key] = line[len(key) + 1:].strip()
                break
    if current:
        blocks.append(current)
    return blocks
