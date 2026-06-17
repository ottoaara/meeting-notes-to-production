import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import anthropic

MODEL = "claude-opus-4-8"
DIVIDER = "─" * 60
CHECKPOINT = "═" * 60


@dataclass
class ArticleInputs:
    topic: str
    audience: str = ""
    tone: str = ""
    message: str = ""
    domain: str = ""
    length: str = "medium (700–1000 words)"
    article_type: str = "thought leadership"
    prd_context: str = ""  # injected from PRD when --prd is passed


@dataclass
class PipelineState:
    inputs: ArticleInputs
    brief: str = ""
    research: str = ""
    positioning: str = ""
    outline: str = ""
    outline_notes: str = ""
    draft: str = ""
    edited_draft: str = ""
    voiced_draft: str = ""
    visual_plan: object = None  # VisualPlan | None
    title: str = ""
    article: str = ""
    caption: str = ""
    hashtags: list[str] = field(default_factory=list)
    alternate_titles: list[str] = field(default_factory=list)
    audience_summary: str = ""


def run_pipeline(client: anthropic.Anthropic, inputs: ArticleInputs) -> PipelineState:
    from .visual_agent import (
        detect_opportunities, generate_diagrams, search_photos,
        visual_checkpoint,
    )

    state = PipelineState(inputs=inputs)

    _step(client, state, "1/8  Topic Intake", _intake)
    _step(client, state, "2/8  Research & Context", _research)
    _step(client, state, "3/8  Audience & Positioning", _positioning)
    _step(client, state, "4/8  Outline", _outline)

    _outline_checkpoint(state)

    _step(client, state, "5/8  Drafting", _draft)
    _step(client, state, "6/8  Editorial Review", _editorial)
    _step(client, state, "7/8  Brand & Voice", _voice)

    # Visual layer
    state.visual_plan = detect_opportunities(client, state.voiced_draft)
    generate_diagrams(client, state.visual_plan, state.voiced_draft)
    search_photos(state.visual_plan)
    visual_checkpoint(state.visual_plan)

    _step(client, state, "8/8  Final Optimization", _optimize)

    return state


# ── helpers ──────────────────────────────────────────────────────────────────

def _step(client: anthropic.Anthropic, state: PipelineState, label: str, fn) -> None:
    print(f"\n{DIVIDER}\n  {label}\n{DIVIDER}\n")
    fn(client, state)


def _stream(client: anthropic.Anthropic, system: str, user: str = "", max_tokens: int = 4000,
            prd_context: str = "") -> str:
    if prd_context:
        system = (
            f"{system}\n\n"
            f"## Governing specification (from PRD)\n"
            f"The following product requirements define how this pipeline should behave. "
            f"Follow them when they are relevant to your current step.\n\n"
            f"{prd_context}"
        )
    text = ""
    with client.messages.stream(
        model=MODEL,
        max_tokens=max_tokens,
        thinking={"type": "adaptive"},
        system=system,
        messages=[{"role": "user", "content": user}],
    ) as stream:
        for chunk in stream.text_stream:
            print(chunk, end="", flush=True)
            text += chunk
    print()
    return text


def _prd(state: PipelineState) -> str:
    return state.inputs.prd_context


# ── agent steps ──────────────────────────────────────────────────────────────

def _intake(client: anthropic.Anthropic, state: PipelineState) -> None:
    inp = state.inputs
    state.brief = _stream(
        client,
        "You are a senior content strategist who creates precise creative briefs for LinkedIn articles.",
        prd_context=_prd(state),
        user=f"""The user wants to write a LinkedIn article. Analyze the inputs below, fill in sensible professional defaults for anything missing, and produce a clear creative brief that will guide the rest of the pipeline.

Raw inputs:
- Topic: {inp.topic}
- Target audience: {inp.audience or '(not specified — infer a specific professional audience)'}
- Desired tone: {inp.tone or '(not specified — default to confident professional)'}
- Core message/opinion: {inp.message or '(not specified — infer from the topic)'}
- Industry/domain: {inp.domain or '(not specified — infer from the topic)'}
- Article length: {inp.length}
- Article type: {inp.article_type}

Produce a brief with these sections:
1. **Refined Topic** — a sharp, specific angle (not generic)
2. **Target Audience** — who this is written for, specifically
3. **Core Message** — the single most important takeaway for the reader
4. **Tone** — the writing voice
5. **Article Type** — educational / persuasive / thought leadership / story-driven
6. **Length Target** — word count range
7. **Domain Context** — industry or professional background""",
        max_tokens=1500,
    )


def _research(client: anthropic.Anthropic, state: PipelineState) -> None:
    state.research = _stream(
        client,
        "You are a research analyst who prepares background notes for professional writers.",
        prd_context=_prd(state),
        user=f"""Based on the creative brief below, identify the background knowledge, trends, examples, and arguments that will make this LinkedIn article feel credible and grounded. Do NOT write the article — produce research notes only.

Creative Brief:
{state.brief}

Structure your notes as:
1. **Current trends** — what is happening in this space right now
2. **Common challenges or misconceptions** — what the audience struggles with or gets wrong
3. **Compelling examples** — real-world cases or analogies that illustrate the main point
4. **Supporting arguments** — 3–5 specific points that back the core message
5. **Counterpoints / risks** — honest objections or limitations worth acknowledging
6. **Surprising insight** — one angle that might genuinely reframe the reader's thinking""",
        max_tokens=2500,
    )


def _positioning(client: anthropic.Anthropic, state: PipelineState) -> None:
    state.positioning = _stream(
        client,
        "You are a LinkedIn positioning strategist who specializes in making content resonate with specific professional audiences.",
        prd_context=_prd(state),
        user=f"""Review the brief and research notes below. Determine exactly how this article should be positioned: the angle, the hook concept, the point of view, and why this specific audience will care enough to read and share it.

Creative Brief:
{state.brief}

Research Notes:
{state.research}

Produce a positioning plan with:
1. **Audience insight** — what this audience cares about most and what keeps them up at night
2. **Point of view** — the specific, opinionated stance this article will take (not wishy-washy)
3. **Hook concept** — the type of opening that will stop this reader mid-scroll
4. **Framing** — how to present the topic so it feels urgent and relevant to this audience
5. **Shareability factor** — what makes this worth forwarding to a colleague""",
        max_tokens=2000,
    )


def _outline(client: anthropic.Anthropic, state: PipelineState) -> None:
    state.outline = _stream(
        client,
        "You are an editorial planner who creates tight, logical article structures.",
        prd_context=_prd(state),
        user=f"""Create a numbered outline for a LinkedIn article based on the inputs below.

Creative Brief:
{state.brief}

Research Notes:
{state.research}

Positioning Plan:
{state.positioning}

The outline should include:
- A working title
- 5–7 sections, each with:
  - A section label and purpose
  - 2–3 bullet points of what goes in it
- Approximate word-count per section

Overall structure: strong hook → problem/opportunity framing → main argument → 2–3 supporting points → practical implications → memorable closing.""",
        max_tokens=2000,
    )


def _outline_checkpoint(state: PipelineState) -> None:
    print(f"\n{CHECKPOINT}")
    print("  CHECKPOINT — Outline Review")
    print(CHECKPOINT)
    if not sys.stdin.isatty():
        print("\n[Non-interactive mode — outline approved automatically]\n")
        return
    print("\nPress Enter to approve and start drafting.")
    print("Or type revision instructions and press Enter to apply them first.\n")
    response = input("> ").strip()
    if response:
        state.outline_notes = response
        print("\nRevisions noted — will be applied during drafting.\n")


def _draft(client: anthropic.Anthropic, state: PipelineState) -> None:
    revision_block = (
        f"\nUser revision instructions to apply:\n{state.outline_notes}\n"
        if state.outline_notes else ""
    )
    state.draft = _stream(
        client,
        "You are an expert LinkedIn ghostwriter who writes in a professional, human voice.",
        prd_context=_prd(state),
        user=f"""Write the full first draft of this LinkedIn article. Do not describe what you will write — write it.

Creative Brief:
{state.brief}

Research Notes:
{state.research}

Positioning Plan:
{state.positioning}

Approved Outline:
{state.outline}
{revision_block}
Writing guidelines:
- Sound professional and human — not AI-generated, not generic
- Short paragraphs (2–4 sentences max) for LinkedIn readability
- Lead with the hook immediately — no preamble or throat-clearing
- Avoid promotional language
- Use clear business language with practical, specific insights
- Confident but approachable tone throughout""",
        max_tokens=5000,
    )


def _editorial(client: anthropic.Anthropic, state: PipelineState) -> None:
    state.edited_draft = _stream(
        client,
        "You are a senior editor who improves articles — you rewrite, not just critique.",
        prd_context=_prd(state),
        user=f"""Review this LinkedIn article draft and return the full revised version. Fix what needs fixing; leave what works.

Check and improve:
- Opening: strong hook that stops a scrolling reader?
- Thesis: core argument clear within the first 3 sentences?
- Flow: do sections connect logically?
- Language: natural, jargon-free, reads like a real person?
- Paragraphs: short enough for LinkedIn (2–4 sentences)?
- Conclusion: memorable, leaves the reader with something?
- Overall: professional and human-sounding?

Return the complete revised article — not a list of suggestions.

Draft:
{state.draft}""",
        max_tokens=5000,
    )


def _voice(client: anthropic.Anthropic, state: PipelineState) -> None:
    tone = state.inputs.tone or "executive thought leadership"
    state.voiced_draft = _stream(
        client,
        "You are a brand voice specialist who makes articles sound like a specific, real human author.",
        prd_context=_prd(state),
        user=f"""Adjust the article below to match this voice: **{tone}**

Voice guide:
- Executive thought leadership: authoritative, strategic, big-picture, calm confidence
- Conversational professional: warm, direct, uses "you" and "we", feels like a smart colleague
- Analytical and data-driven: precise, evidence-grounded, structured, credible
- Inspirational leadership: vision-forward, motivating, values-driven
- Practical operator: action-oriented, no-fluff, how-to emphasis, execution-grounded
- Technical expert simplified for business: takes complexity, makes it accessible without dumbing down

Adjust word choice, sentence rhythm, and perspective — do not change the substance or structure. Return the complete revised article.

Article:
{state.edited_draft}""",
        max_tokens=5000,
    )


def _optimize(client: anthropic.Anthropic, state: PipelineState) -> None:
    inp = state.inputs
    raw = _stream(
        client,
        "You are a LinkedIn publishing specialist preparing articles for publication.",
        prd_context=_prd(state),
        user=f"""Prepare this article for publishing on LinkedIn. Produce all six deliverables below, each clearly labeled with the exact marker shown.

Final article draft:
{state.voiced_draft}

Original topic: {inp.topic}
Target audience: {inp.audience or 'professional audience'}

---TITLE---
One strong, specific, scroll-stopping LinkedIn article title.

---ARTICLE---
The final publication-ready article. Apply LinkedIn formatting: short paragraphs, blank lines between sections, clean structure. Make any final polish edits.

---CAPTION---
A 2–3 sentence LinkedIn post caption that introduces the article and creates curiosity. End with: "Read the full article below."

---HASHTAGS---
6–8 relevant hashtags, one per line, each starting with #.

---ALTERNATE_TITLES---
3 alternative title options, one per line.

---AUDIENCE_SUMMARY---
2–3 sentences describing the intended audience and how this article is positioned for them.""",
        max_tokens=6000,
    )
    _parse_output(state, raw)


def _parse_output(state: PipelineState, raw: str) -> None:
    markers = ["TITLE", "ARTICLE", "CAPTION", "HASHTAGS", "ALTERNATE_TITLES", "AUDIENCE_SUMMARY"]
    sections: dict[str, str] = {m: "" for m in markers}
    current: str | None = None

    for line in raw.splitlines():
        stripped = line.strip()
        matched = False
        for marker in markers:
            if stripped == f"---{marker}---":
                current = marker
                matched = True
                break
        if not matched and current is not None:
            sections[current] += line + "\n"

    state.title = sections["TITLE"].strip()
    state.article = sections["ARTICLE"].strip()
    state.caption = sections["CAPTION"].strip()
    state.hashtags = [t.strip() for t in sections["HASHTAGS"].splitlines() if t.strip()]
    state.alternate_titles = [t.strip() for t in sections["ALTERNATE_TITLES"].splitlines() if t.strip()]
    state.audience_summary = sections["AUDIENCE_SUMMARY"].strip()


# ── output ────────────────────────────────────────────────────────────────────

def _embed_visuals(article: str, plan) -> str:
    """Inject photo images and mermaid diagrams into article markdown by placement."""
    if plan is None:
        return article

    parts = article.split("\n---\n")
    n = len(parts)

    def photo_md(p) -> str:
        attr = getattr(p, "attribution", "")
        credit = f"\n<small>{attr}</small>" if attr else ""
        return f"\n![{p.caption}]({p.url}){credit}\n"

    def diagram_md(d) -> str:
        return f"\n```mermaid\n{d.mermaid_code}\n```\n*{d.caption}*\n"

    def _mid(parts):
        return min(max(1, len(parts) // 2), len(parts) - 1)

    # Photos
    for photo in plan.photos:
        if not photo.url:
            continue
        md = photo_md(photo)
        if photo.placement == "header":
            parts[0] = parts[0].rstrip() + "\n" + md
        elif photo.placement == "conclusion":
            parts[-1] = md + parts[-1].lstrip()
        elif photo.placement == "after-intro" and n >= 2:
            parts[1] = md + parts[1].lstrip()
        elif photo.placement == "middle":
            parts[_mid(parts)] = md + parts[_mid(parts)].lstrip()

    # Diagrams
    for diagram in plan.diagrams:
        if not diagram.mermaid_code:
            continue
        md = diagram_md(diagram)
        if diagram.placement == "after-intro" and n >= 2:
            parts[1] = parts[1].rstrip() + "\n" + md
        elif diagram.placement == "middle":
            parts[_mid(parts)] = parts[_mid(parts)].rstrip() + "\n" + md
        elif diagram.placement == "header":
            parts[0] = parts[0].rstrip() + "\n" + md
        elif diagram.placement == "conclusion":
            parts[-1] = parts[-1].rstrip() + "\n" + md

    return "\n---\n".join(parts)


def save_outputs(state: PipelineState, output_dir: Path) -> None:
    from .visual_agent import save_visuals

    output_dir.mkdir(parents=True, exist_ok=True)

    article_body = state.article
    if not article_body.startswith("#"):
        article_body = f"# {state.title}\n\n{article_body}"
    article_body = _embed_visuals(article_body, state.visual_plan)
    (output_dir / "article.md").write_text(article_body + "\n")
    (output_dir / "caption.txt").write_text(state.caption + "\n")
    (output_dir / "hashtags.txt").write_text("\n".join(state.hashtags) + "\n")
    (output_dir / "meta.md").write_text(
        f"## Audience & Positioning\n\n{state.audience_summary}\n\n"
        f"## Alternate Titles\n\n"
        + "\n".join(f"- {t}" for t in state.alternate_titles)
        + "\n"
    )

    print(f"\n{CHECKPOINT}")
    print(f"  Output saved to: {output_dir}/")
    print(CHECKPOINT)
    print(f"  article.md        — full article")
    print(f"  caption.txt       — LinkedIn post caption")
    print(f"  hashtags.txt      — suggested hashtags")
    print(f"  meta.md           — audience summary + alternate titles")

    if state.visual_plan is not None:
        save_visuals(state.visual_plan, output_dir)

    print()
    if state.title:
        print(f"Title: {state.title}\n")
    if state.alternate_titles:
        print("Alternate titles:")
        for t in state.alternate_titles:
            print(f"  • {t}")
        print()
    if state.hashtags:
        print("Hashtags: " + "  ".join(state.hashtags))
