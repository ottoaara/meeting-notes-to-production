import re
import argparse
from pathlib import Path

import anthropic
from dotenv import load_dotenv

load_dotenv()

from .prd_agent import run_session, setup


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m context_work",
        description="AI agent tools: PRD updater and LinkedIn article generator.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # ── PRD agent ──────────────────────────────────────────────────────────
    sub.add_parser("setup", help="Create the persistent PRD agent and environment (run once).")
    sub.add_parser("serve", help="Start the web UI at http://localhost:8000")

    run_p = sub.add_parser("run", help="Update a PRD from meeting notes.")
    run_p.add_argument("--prd", required=True, type=Path, metavar="FILE",
                       help="Path to the PRD markdown file to update.")
    run_p.add_argument("--notes", required=True, nargs="+", type=Path, metavar="FILE",
                       help="One or more .txt meeting notes or .msg email files.")

    # ── LinkedIn article pipeline ──────────────────────────────────────────
    li_p = sub.add_parser("linkedin", help="Generate a LinkedIn article from a topic.")
    li_p.add_argument("--topic", required=True,
                      help="Article topic or working title.")
    li_p.add_argument("--audience", default="",
                      help="Target audience (optional).")
    li_p.add_argument("--tone", default="",
                      help="Writing tone/voice, e.g. 'executive thought leadership' (optional).")
    li_p.add_argument("--message", default="",
                      help="Core message or opinion to express (optional).")
    li_p.add_argument("--domain", default="",
                      help="Industry or domain context (optional).")
    li_p.add_argument("--type", dest="article_type", default="thought leadership",
                      help="Article type: thought leadership, educational, persuasive, story (optional).")
    li_p.add_argument("--prd", type=Path, default=None, metavar="FILE",
                      help="Path to PRD file — pipeline will follow it as its governing spec (optional).")
    li_p.add_argument("--output", type=Path, default=None,
                      help="Output directory (defaults to data/articles/<topic-slug>/).")

    # ── update: PRD update + article generation in one shot ───────────────
    up_p = sub.add_parser("update", help="Update PRD from notes, then generate a LinkedIn article.")
    up_p.add_argument("--notes", required=True, nargs="+", type=Path, metavar="FILE",
                      help="Meeting notes or .msg email files to merge into the PRD.")
    up_p.add_argument("--prd", required=True, type=Path, metavar="FILE",
                      help="Path to the PRD file to update.")
    up_p.add_argument("--topic", required=True,
                      help="Article topic to generate after the PRD is updated.")
    up_p.add_argument("--audience", default="", help="Target audience (optional).")
    up_p.add_argument("--tone", default="", help="Writing tone/voice (optional).")
    up_p.add_argument("--output", type=Path, default=None,
                      help="Article output directory (optional).")

    args = parser.parse_args()
    client = anthropic.Anthropic()

    if args.command == "serve":
        import uvicorn
        print("Starting web UI at http://localhost:8000")
        uvicorn.run("context_work.web:app", host="127.0.0.1", port=8000, reload=False)
        return

    if args.command == "setup":
        setup(client)

    elif args.command == "run":
        missing = [p for p in [args.prd, *args.notes] if not p.exists()]
        if missing:
            parser.error(f"File(s) not found: {', '.join(str(p) for p in missing)}")
        run_session(client, args.prd, args.notes)

    elif args.command == "linkedin":
        from .linkedin_agent import ArticleInputs, run_pipeline, save_outputs

        prd_context = ""
        if args.prd:
            if not args.prd.exists():
                parser.error(f"PRD file not found: {args.prd}")
            prd_context = args.prd.read_text()
            print(f"PRD loaded: {args.prd} ({len(prd_context):,} chars)\n")

        inputs = ArticleInputs(
            topic=args.topic,
            audience=args.audience,
            tone=args.tone,
            message=args.message,
            domain=args.domain,
            article_type=args.article_type,
            prd_context=prd_context,
        )

        if args.output:
            out_dir = args.output
        else:
            slug = re.sub(r"[^a-z0-9]+", "_", args.topic.lower().strip()).strip("_")[:40]
            out_dir = Path("data/articles") / slug

        state = run_pipeline(client, inputs)
        save_outputs(state, out_dir)

    elif args.command == "update":
        from .linkedin_agent import ArticleInputs, run_pipeline, save_outputs

        # Step 1: update the PRD
        missing = [p for p in [args.prd, *args.notes] if not p.exists()]
        if missing:
            parser.error(f"File(s) not found: {', '.join(str(p) for p in missing)}")

        print("=" * 60)
        print("  Step 1/2 — Updating PRD from notes")
        print("=" * 60 + "\n")
        run_session(client, args.prd, args.notes)

        # Step 2: run linkedin pipeline with updated PRD
        print("\n" + "=" * 60)
        print("  Step 2/2 — Generating LinkedIn article")
        print("=" * 60 + "\n")
        prd_context = args.prd.read_text()
        print(f"PRD loaded: {args.prd} ({len(prd_context):,} chars)\n")

        inputs = ArticleInputs(
            topic=args.topic,
            audience=args.audience,
            tone=getattr(args, "tone", ""),
            prd_context=prd_context,
        )

        if args.output:
            out_dir = args.output
        else:
            slug = re.sub(r"[^a-z0-9]+", "_", args.topic.lower().strip()).strip("_")[:40]
            out_dir = Path("data/articles") / slug

        state = run_pipeline(client, inputs)
        save_outputs(state, out_dir)


if __name__ == "__main__":
    main()
