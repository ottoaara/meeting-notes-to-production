import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import HTMLResponse, StreamingResponse

load_dotenv()

PROJECT_ROOT = Path(__file__).parent.parent.parent.parent
PROJECTS_FILE = PROJECT_ROOT / "data" / "projects.json"

app = FastAPI()


# ── project registry ──────────────────────────────────────────────────────────

def load_projects() -> list[dict]:
    """Load projects from data/projects.json. Returns [] if file missing."""
    if not PROJECTS_FILE.exists():
        return []
    return json.loads(PROJECTS_FILE.read_text())


# ── routes ────────────────────────────────────────────────────────────────────

@app.get("/")
async def index():
    return HTMLResponse(HTML)


@app.get("/api/projects")
async def list_projects():
    return load_projects()


@app.get("/api/articles")
async def list_articles():
    art_dir = PROJECT_ROOT / "data" / "articles"
    art_dir.mkdir(parents=True, exist_ok=True)
    articles = []
    for folder in sorted(art_dir.iterdir(), reverse=True):
        article_file = folder / "article.md"
        if not article_file.exists():
            continue
        first_line = article_file.read_text().splitlines()[0].lstrip("# ").strip()
        articles.append({
            "slug": folder.name,
            "title": first_line,
            "has_visuals": (folder / "visuals" / "visual_plan.md").exists(),
        })
    return articles


@app.get("/api/articles/{slug}")
async def get_article(slug: str):
    import re
    # sanitize slug to prevent path traversal
    safe_slug = re.sub(r"[^a-z0-9_\-]", "", slug)
    article_file = PROJECT_ROOT / "data" / "articles" / safe_slug / "article.md"
    if not article_file.exists():
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Article not found")
    content = article_file.read_text()
    title = content.splitlines()[0].lstrip("# ").strip()
    caption_file = article_file.parent / "caption.txt"
    hashtags_file = article_file.parent / "hashtags.txt"
    return {
        "slug": safe_slug,
        "title": title,
        "content": content,
        "caption": caption_file.read_text().strip() if caption_file.exists() else "",
        "hashtags": hashtags_file.read_text().strip() if hashtags_file.exists() else "",
    }


@app.post("/api/run")
async def run_pipeline(
    project_id: str = Form(...),
    action: str = Form(...),           # "update-prd" | pipeline id
    notes_text: str = Form(""),
    notes_file: UploadFile = File(None),
    pipeline_inputs: str = Form("{}"), # JSON blob of pipeline input values
):
    projects = load_projects()
    project = next((p for p in projects if p["id"] == project_id), None)
    if not project:
        async def err():
            yield f"data: {json.dumps({'error': f'Project {project_id!r} not found.'})}\n\n"
        return StreamingResponse(err(), media_type="text/event-stream")

    prd_path = PROJECT_ROOT / project["prd"]
    inputs = json.loads(pipeline_inputs)
    python = sys.executable

    async def stream():
        tmpfiles = []
        try:
            # Persist notes to a temp file
            notes_path = None
            if notes_file and notes_file.filename:
                suffix = Path(notes_file.filename).suffix or ".txt"
                tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
                tmp.write(await notes_file.read())
                tmp.close()
                notes_path = tmp.name
                tmpfiles.append(notes_path)
            elif notes_text.strip():
                tmp = tempfile.NamedTemporaryFile(
                    delete=False, suffix=".txt", mode="w", encoding="utf-8"
                )
                tmp.write(notes_text)
                tmp.close()
                notes_path = tmp.name
                tmpfiles.append(notes_path)

            # Build CLI command
            if action == "update-prd":
                if not notes_path:
                    yield f"data: {json.dumps({'error': 'No notes provided.'})}\n\n"
                    return
                cmd = [python, "-m", "context_work", "run",
                       "--prd", str(prd_path), "--notes", notes_path]

            else:
                # Find the pipeline definition
                pipeline = next(
                    (p for p in project.get("pipelines", []) if p["id"] == action),
                    None,
                )
                if not pipeline:
                    yield f"data: {json.dumps({'error': f'Pipeline {action!r} not found.'})}\n\n"
                    return

                cmd = [python, "-m", "context_work"] + pipeline["command"]

                # Add pipeline-specific inputs
                for inp in pipeline.get("inputs", []):
                    value = inputs.get(inp["id"], "").strip()
                    if not value and inp.get("required"):
                        label = inp["label"]
                        yield f"data: {json.dumps({'error': f'{label} is required.'})}\n\n"
                        return
                    if value:
                        cmd += [inp["flag"], value]

                # Attach PRD if the pipeline declares a prd_flag
                if pipeline.get("prd_flag"):
                    cmd += [pipeline["prd_flag"], str(prd_path)]

                # If notes were provided, the pipeline should also update the PRD first
                # (only when notes_path exists and pipeline has no built-in notes handling)
                if notes_path and "--notes" not in cmd:
                    # Run PRD update first, then pipeline
                    update_cmd = [python, "-m", "context_work", "run",
                                  "--prd", str(prd_path), "--notes", notes_path]
                    sep1 = json.dumps({"text": "── Updating PRD from notes first ──\n"})
                    yield f"data: {sep1}\n\n"
                    proc = await asyncio.create_subprocess_exec(
                        *update_cmd,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.STDOUT,
                        cwd=str(PROJECT_ROOT),
                        env={**os.environ},
                    )
                    async for line in proc.stdout:
                        yield f"data: {json.dumps({'text': line.decode('utf-8', errors='replace')})}\n\n"
                    await proc.wait()
                    sep2 = json.dumps({"text": "\n── Running pipeline ──\n"})
                    yield f"data: {sep2}\n\n"

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                cwd=str(PROJECT_ROOT),
                env={**os.environ},
            )
            async for line in proc.stdout:
                yield f"data: {json.dumps({'text': line.decode('utf-8', errors='replace')})}\n\n"
            await proc.wait()

            # Emit article slug so the UI can load the preview
            if action != "update-prd" and pipeline:
                topic = inputs.get("topic", "").strip()
                if topic:
                    import re as _re
                    slug = _re.sub(r"[^a-z0-9]+", "_", topic.lower()).strip("_")[:40]
                    article_path = PROJECT_ROOT / "data" / "articles" / slug / "article.md"
                    if article_path.exists():
                        yield f"data: {json.dumps({'article_slug': slug})}\n\n"

            yield f"data: {json.dumps({'done': True})}\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"
        finally:
            for f in tmpfiles:
                try:
                    os.unlink(f)
                except Exception:
                    pass

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ── html ──────────────────────────────────────────────────────────────────────

HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Meeting Notes to Production</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
  <script src="https://cdn.jsdelivr.net/npm/mermaid/dist/mermaid.min.js"></script>
  <style>
    body { background: #09090b; }
    .console { font-family: ui-monospace, 'Cascadia Code', 'Source Code Pro', monospace; }
    ::-webkit-scrollbar { width: 6px; }
    ::-webkit-scrollbar-track { background: transparent; }
    ::-webkit-scrollbar-thumb { background: #3f3f46; border-radius: 3px; }
    .article-body h1 { font-size: 1.5rem; font-weight: 700; margin: 1.25rem 0 0.5rem; color: #f4f4f5; }
    .article-body h2 { font-size: 1.15rem; font-weight: 600; margin: 1.1rem 0 0.4rem; color: #e4e4e7; }
    .article-body h3 { font-size: 1rem; font-weight: 600; margin: 0.9rem 0 0.3rem; color: #d4d4d8; }
    .article-body p { margin: 0.6rem 0; color: #a1a1aa; line-height: 1.7; }
    .article-body strong { color: #e4e4e7; }
    .article-body em { color: #c4c4c8; }
    .article-body ul, .article-body ol { margin: 0.5rem 0 0.5rem 1.25rem; color: #a1a1aa; }
    .article-body li { margin: 0.2rem 0; }
    .article-body hr { border-color: #3f3f46; margin: 1rem 0; }
    .article-body blockquote { border-left: 3px solid #3f3f46; padding-left: 1rem; color: #71717a; margin: 0.75rem 0; }
    .article-body img { max-width: 100%; border-radius: 0.5rem; margin: 1rem 0; }
    .article-body small { display: block; color: #52525b; font-size: 0.7rem; margin-top: -0.75rem; margin-bottom: 0.75rem; }
    .article-body .mermaid { background: #18181b; border-radius: 0.5rem; padding: 1rem; margin: 1rem 0; overflow-x: auto; }
    .article-body em { font-style: italic; color: #71717a; font-size: 0.8rem; display: block; text-align: center; margin-top: -0.5rem; margin-bottom: 1rem; }
  </style>
</head>
<body class="h-screen flex flex-col text-zinc-100 overflow-hidden">

  <!-- Header -->
  <header class="flex-none border-b border-zinc-800 px-6 h-14 flex items-center justify-between">
    <div class="flex items-center gap-3">
      <div class="w-2 h-2 rounded-full bg-emerald-400"></div>
      <span class="font-semibold tracking-tight">Meeting Notes to Production</span>
    </div>
    <span id="status" class="text-sm text-zinc-500">Ready</span>
  </header>

  <div class="flex flex-1 overflow-hidden">

    <!-- Left: controls -->
    <div class="w-80 flex-none border-r border-zinc-800 flex flex-col overflow-y-auto">
      <div class="p-5 flex flex-col gap-5">

        <!-- Project -->
        <div>
          <label class="block text-[11px] font-semibold text-zinc-400 uppercase tracking-widest mb-2">Project</label>
          <select id="project-select"
            onchange="onProjectChange()"
            class="w-full bg-zinc-900 border border-zinc-700 rounded-lg px-3 py-2 text-sm focus:outline-none focus:border-blue-500 text-zinc-100">
            <option value="">Loading projects…</option>
          </select>
          <p id="project-desc" class="mt-1.5 text-xs text-zinc-500 hidden"></p>
        </div>

        <!-- Action -->
        <div>
          <label class="block text-[11px] font-semibold text-zinc-400 uppercase tracking-widest mb-2">Action</label>
          <div id="action-list" class="flex flex-col gap-2.5">
            <!-- populated by onProjectChange() -->
          </div>
        </div>

        <!-- Notes -->
        <div id="notes-section" class="hidden">
          <label class="block text-[11px] font-semibold text-zinc-400 uppercase tracking-widest mb-2">
            Meeting Notes
          </label>
          <textarea id="notes-text" rows="7"
            placeholder="Paste notes here…"
            class="w-full bg-zinc-900 border border-zinc-700 rounded-lg px-3 py-2 text-sm resize-none focus:outline-none focus:border-blue-500 placeholder-zinc-600 text-zinc-200 leading-relaxed"></textarea>
          <label class="mt-2 flex items-center gap-2 cursor-pointer text-sm text-blue-400 hover:text-blue-300 transition-colors">
            <svg class="w-3.5 h-3.5 flex-none" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2"
                d="M15.172 7l-6.586 6.586a2 2 0 102.828 2.828l6.414-6.586a4 4 0 00-5.656-5.656l-6.415 6.585a6 6 0 108.486 8.486L20.5 13"/>
            </svg>
            Upload .txt or .msg
            <input type="file" id="notes-file" accept=".txt,.msg" class="hidden" onchange="onFileChange(this)">
          </label>
          <div id="file-badge" class="hidden mt-2 flex items-center gap-2 bg-zinc-800 rounded-md px-2.5 py-1.5 text-xs text-zinc-300">
            <span id="file-name"></span>
            <button onclick="clearFile()" class="ml-auto text-zinc-500 hover:text-zinc-300">✕</button>
          </div>
        </div>

        <!-- Dynamic pipeline inputs -->
        <div id="pipeline-inputs" class="flex flex-col gap-4"></div>

        <!-- Run -->
        <button id="run-btn" onclick="runPipeline()"
          class="w-full bg-blue-600 hover:bg-blue-500 active:bg-blue-700 disabled:bg-zinc-800 disabled:text-zinc-500 disabled:cursor-not-allowed text-white rounded-lg px-4 py-2.5 text-sm font-medium transition-colors flex items-center justify-center gap-2">
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2"
              d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z"/>
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/>
          </svg>
          Run
        </button>

      </div>
    </div>

    <!-- Right: output + articles -->
    <div class="flex-1 flex flex-col overflow-hidden">

      <!-- Tabs -->
      <div class="flex-none flex border-b border-zinc-800 px-4 pt-2 gap-1">
        <button onclick="setTab('output')" id="tab-output"
          class="px-4 py-2 text-sm font-medium rounded-t-md transition-colors text-zinc-100 border-b-2 border-blue-500">
          Output
        </button>
        <button onclick="setTab('articles')" id="tab-articles"
          class="px-4 py-2 text-sm font-medium rounded-t-md transition-colors text-zinc-400 hover:text-zinc-200 border-b-2 border-transparent">
          Articles
        </button>
      </div>

      <!-- Output panel -->
      <div id="panel-output" class="flex-1 p-4 overflow-y-auto flex flex-col gap-4">
        <div class="flex flex-col gap-2">
          <div class="flex items-center justify-between">
            <span class="text-[11px] text-zinc-500 font-semibold uppercase tracking-widest">Live output</span>
            <button onclick="clearOutput()" class="text-xs text-zinc-600 hover:text-zinc-400 transition-colors">Clear</button>
          </div>
          <div id="output"
            class="console h-64 bg-zinc-900 border border-zinc-800 rounded-xl p-4 overflow-y-auto text-sm text-zinc-300 leading-relaxed whitespace-pre-wrap">
            <span class="text-zinc-600">Select a project and action, then click Run…</span>
          </div>
        </div>
        <!-- Article preview — shown after pipeline completes -->
        <div id="article-preview" class="hidden flex flex-col gap-3">
          <div class="flex items-center justify-between">
            <span class="text-[11px] text-zinc-500 font-semibold uppercase tracking-widest">Article Preview</span>
            <button onclick="document.getElementById('article-preview').classList.add('hidden')"
              class="text-xs text-zinc-600 hover:text-zinc-400 transition-colors">Dismiss</button>
          </div>
          <div class="bg-zinc-900 border border-zinc-800 rounded-xl p-6">
            <div id="article-preview-caption" class="hidden mb-4 p-3 bg-blue-950 border border-blue-800 rounded-lg">
              <p class="text-xs text-blue-300 font-semibold uppercase tracking-widest mb-1">LinkedIn Caption</p>
              <p id="article-caption-text" class="text-sm text-blue-100 leading-relaxed"></p>
              <p id="article-hashtags-text" class="text-xs text-blue-400 mt-2"></p>
            </div>
            <div id="article-preview-body" class="article-body text-sm leading-relaxed"></div>
          </div>
        </div>
      </div>

      <!-- Articles panel -->
      <div id="panel-articles" class="hidden flex-1 p-4 overflow-y-auto">
        <div class="flex items-center justify-between mb-4">
          <span class="text-[11px] text-zinc-500 font-semibold uppercase tracking-widest">Generated articles</span>
          <button onclick="loadArticles()" class="text-xs text-zinc-500 hover:text-zinc-300 transition-colors">Refresh</button>
        </div>
        <div id="articles-list" class="flex flex-col gap-3"></div>
      </div>

    </div>
  </div>

<script>
// ── mermaid + marked setup ─────────────────────────────────────────────────────
mermaid.initialize({ startOnLoad: false, theme: 'dark' });

marked.use({
  renderer: {
    code(token) {
      if (token.lang === 'mermaid') {
        return `<div class="mermaid">${token.text}</div>`;
      }
      return false;
    }
  }
});

function renderMarkdown(md) {
  const html = marked.parse(md);
  return html;
}

async function mountMarkdown(container, md) {
  container.innerHTML = renderMarkdown(md);
  await mermaid.run({ nodes: container.querySelectorAll('.mermaid') });
}

// ── state ──────────────────────────────────────────────────────────────────────
let PROJECTS = [];

// ── init ──────────────────────────────────────────────────────────────────────
async function init() {
  const res = await fetch('/api/projects');
  PROJECTS = await res.json();
  const sel = document.getElementById('project-select');
  sel.innerHTML = PROJECTS.map(p =>
    `<option value="${p.id}">${p.name}</option>`
  ).join('');
  if (PROJECTS.length) onProjectChange();
}

// ── project change ─────────────────────────────────────────────────────────────
function onProjectChange() {
  const id = document.getElementById('project-select').value;
  const project = PROJECTS.find(p => p.id === id);
  if (!project) return;

  // Description
  const desc = document.getElementById('project-desc');
  if (project.description) {
    desc.textContent = project.description;
    desc.classList.remove('hidden');
  } else {
    desc.classList.add('hidden');
  }

  // Build action list
  const actions = [
    { id: 'update-prd', label: 'Update PRD from notes', needsNotes: true, needsPipeline: false }
  ];
  (project.pipelines || []).forEach(p => {
    actions.push({ id: p.id, label: p.name, needsNotes: false, needsPipeline: true, pipeline: p });
  });

  const list = document.getElementById('action-list');
  list.innerHTML = actions.map((a, i) => `
    <label class="flex items-center gap-2.5 cursor-pointer group">
      <input type="radio" name="action" value="${a.id}" ${i === 0 ? 'checked' : ''}
        class="accent-blue-500" onchange="onActionChange()">
      <span class="text-sm text-zinc-300 group-hover:text-zinc-100">${a.label}</span>
    </label>
  `).join('');

  onActionChange();
}

// ── action change ──────────────────────────────────────────────────────────────
function onActionChange() {
  const actionId = document.querySelector('input[name="action"]:checked')?.value;
  const projectId = document.getElementById('project-select').value;
  const project = PROJECTS.find(p => p.id === projectId);
  if (!project) return;

  const isUpdatePrd = actionId === 'update-prd';
  const pipeline = (project.pipelines || []).find(p => p.id === actionId);

  // Notes section: always show for update-prd; also show for pipeline runs
  // (so user can optionally update PRD first)
  document.getElementById('notes-section').classList.toggle('hidden', false);

  // Update notes label based on context
  const notesLabel = document.querySelector('#notes-section label');
  if (notesLabel) {
    notesLabel.innerHTML = isUpdatePrd
      ? `<span class="text-[11px] font-semibold text-zinc-400 uppercase tracking-widest">Meeting Notes <span class="text-red-400">*</span></span>`
      : `<span class="text-[11px] font-semibold text-zinc-400 uppercase tracking-widest">Meeting Notes <span class="text-zinc-600 normal-case font-normal text-xs">optional — updates PRD first if provided</span></span>`;
  }

  // Pipeline inputs
  const inputsEl = document.getElementById('pipeline-inputs');
  if (pipeline && pipeline.inputs && pipeline.inputs.length) {
    inputsEl.innerHTML = pipeline.inputs.map(inp => `
      <div>
        <label class="block text-[11px] font-semibold text-zinc-400 uppercase tracking-widest mb-2">
          ${inp.label}
          ${inp.required ? '<span class="text-red-400">*</span>' : '<span class="text-zinc-600 normal-case font-normal text-xs">optional</span>'}
        </label>
        <input type="text" id="input-${inp.id}"
          placeholder="${inp.placeholder || ''}"
          class="w-full bg-zinc-900 border border-zinc-700 rounded-lg px-3 py-2 text-sm focus:outline-none focus:border-blue-500 placeholder-zinc-600 text-zinc-200">
      </div>
    `).join('');
  } else {
    inputsEl.innerHTML = '';
  }
}

// ── file upload ────────────────────────────────────────────────────────────────
function onFileChange(input) {
  const file = input.files[0];
  if (!file) return;
  document.getElementById('file-name').textContent = file.name;
  document.getElementById('file-badge').classList.remove('hidden');
  document.getElementById('notes-text').value = '';
  document.getElementById('notes-text').disabled = true;
}
function clearFile() {
  document.getElementById('notes-file').value = '';
  document.getElementById('file-badge').classList.add('hidden');
  document.getElementById('notes-text').disabled = false;
}

// ── tabs ───────────────────────────────────────────────────────────────────────
function setTab(name) {
  ['output', 'articles'].forEach(t => {
    document.getElementById(`panel-${t}`).classList.toggle('hidden', t !== name);
    const btn = document.getElementById(`tab-${t}`);
    btn.classList.toggle('text-zinc-100', t === name);
    btn.classList.toggle('border-blue-500', t === name);
    btn.classList.toggle('text-zinc-400', t !== name);
    btn.classList.toggle('border-transparent', t !== name);
  });
  if (name === 'articles') loadArticles();
}

async function loadArticles() {
  const res = await fetch('/api/articles');
  const articles = await res.json();
  const el = document.getElementById('articles-list');
  if (!articles.length) {
    el.innerHTML = '<p class="text-sm text-zinc-600">No articles yet.</p>';
    return;
  }
  el.innerHTML = articles.map(a => `
    <div class="bg-zinc-900 border border-zinc-800 rounded-xl overflow-hidden">
      <button onclick="toggleArticle('${a.slug}')"
        class="w-full text-left p-4 hover:bg-zinc-800 transition-colors flex items-center justify-between gap-3">
        <div>
          <p class="text-sm font-medium text-zinc-100 leading-snug">${a.title}</p>
          <div class="mt-1.5 flex items-center gap-3">
            <span class="text-xs text-zinc-600">${a.slug}</span>
            ${a.has_visuals ? '<span class="text-xs bg-blue-950 text-blue-300 rounded-full px-2 py-0.5">Visuals</span>' : ''}
          </div>
        </div>
        <svg id="chevron-${a.slug}" class="w-4 h-4 text-zinc-500 flex-none transition-transform" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7"/>
        </svg>
      </button>
      <div id="article-expand-${a.slug}" class="hidden border-t border-zinc-800 p-6">
        <div class="article-body text-sm leading-relaxed">Loading…</div>
      </div>
    </div>
  `).join('');
}

async function toggleArticle(slug) {
  const panel = document.getElementById(`article-expand-${slug}`);
  const chevron = document.getElementById(`chevron-${slug}`);
  const isOpen = !panel.classList.contains('hidden');
  if (isOpen) {
    panel.classList.add('hidden');
    chevron.style.transform = '';
    return;
  }
  panel.classList.remove('hidden');
  chevron.style.transform = 'rotate(180deg)';
  // Load content if not already loaded
  if (panel.querySelector('.article-body') && panel.querySelector('.article-body').textContent === 'Loading…') {
    try {
      const res = await fetch(`/api/articles/${slug}`);
      const data = await res.json();
      let captionHtml = '';
      if (data.caption) {
        captionHtml = `<div class="mb-4 p-3 bg-blue-950 border border-blue-800 rounded-lg">
          <p class="text-xs text-blue-300 font-semibold uppercase tracking-widest mb-1">LinkedIn Caption</p>
          <p class="text-sm text-blue-100 leading-relaxed">${data.caption}</p>
          ${data.hashtags ? `<p class="text-xs text-blue-400 mt-2">${data.hashtags}</p>` : ''}
        </div>`;
      }
      const bodyDiv = document.createElement('div');
      bodyDiv.className = 'article-body';
      panel.innerHTML = captionHtml;
      panel.appendChild(bodyDiv);
      await mountMarkdown(bodyDiv, data.content);
    } catch(e) {
      panel.innerHTML = '<p class="text-sm text-zinc-500">Failed to load article.</p>';
    }
  }
}

async function showArticlePreview(slug) {
  try {
    const res = await fetch(`/api/articles/${slug}`);
    const data = await res.json();
    const preview = document.getElementById('article-preview');
    const body = document.getElementById('article-preview-body');
    const captionEl = document.getElementById('article-preview-caption');
    const captionText = document.getElementById('article-caption-text');
    const hashtagsText = document.getElementById('article-hashtags-text');

    await mountMarkdown(body, data.content);

    if (data.caption) {
      captionText.textContent = data.caption;
      hashtagsText.textContent = data.hashtags || '';
      captionEl.classList.remove('hidden');
    } else {
      captionEl.classList.add('hidden');
    }

    preview.classList.remove('hidden');
    preview.scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch(e) {
    console.error('Failed to load article preview', e);
  }
}

// ── status / output ────────────────────────────────────────────────────────────
function setStatus(text, cls = 'text-zinc-500') {
  const el = document.getElementById('status');
  el.textContent = text;
  el.className = `text-sm ${cls}`;
}
function clearOutput() {
  document.getElementById('output').innerHTML =
    '<span class="text-zinc-600">Select a project and action, then click Run…</span>';
}
function appendOutput(text) {
  const el = document.getElementById('output');
  if (el.querySelector('.text-zinc-600')) el.innerHTML = '';
  el.textContent += text;
  el.scrollTop = el.scrollHeight;
}

// ── run ────────────────────────────────────────────────────────────────────────
async function runPipeline() {
  const projectId = document.getElementById('project-select').value;
  const actionId = document.querySelector('input[name="action"]:checked')?.value;
  const notesText = document.getElementById('notes-text').value;
  const notesFile = document.getElementById('notes-file').files[0];
  const project = PROJECTS.find(p => p.id === projectId);
  const pipeline = (project?.pipelines || []).find(p => p.id === actionId);

  // Collect pipeline inputs
  const pipelineInputs = {};
  if (pipeline) {
    for (const inp of (pipeline.inputs || [])) {
      const el = document.getElementById(`input-${inp.id}`);
      if (el) pipelineInputs[inp.id] = el.value.trim();
    }
  }

  // Validate
  if (actionId === 'update-prd' && !notesText.trim() && !notesFile) {
    alert('Please enter notes or upload a file.'); return;
  }
  if (pipeline) {
    for (const inp of (pipeline.inputs || [])) {
      if (inp.required && !pipelineInputs[inp.id]) {
        alert(`"${inp.label}" is required.`); return;
      }
    }
  }

  const btn = document.getElementById('run-btn');
  btn.disabled = true;
  btn.textContent = 'Running…';
  setStatus('Running…', 'text-blue-400');
  clearOutput();
  setTab('output');

  const fd = new FormData();
  fd.append('project_id', projectId);
  fd.append('action', actionId);
  fd.append('notes_text', notesText);
  fd.append('pipeline_inputs', JSON.stringify(pipelineInputs));
  if (notesFile) fd.append('notes_file', notesFile);

  try {
    const res = await fetch('/api/run', { method: 'POST', body: fd });
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split('\n');
      buf = lines.pop();
      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        try {
          const data = JSON.parse(line.slice(6));
          if (data.text) appendOutput(data.text);
          if (data.article_slug) showArticlePreview(data.article_slug);
          if (data.done) setStatus('Done', 'text-emerald-400');
          if (data.error) { appendOutput('\nERROR: ' + data.error); setStatus('Error', 'text-red-400'); }
        } catch {}
      }
    }
  } catch (err) {
    appendOutput('\nConnection error: ' + err.message);
    setStatus('Error', 'text-red-400');
  }

  btn.disabled = false;
  btn.innerHTML = `<svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2"
      d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z"/>
    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/>
  </svg> Run`;
}

init();
</script>
</body>
</html>"""
