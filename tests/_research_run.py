"""One research pipeline run with controlled pages and a fixed synthesis.

No network, model or provider: the plan, the search, every page and the
synthesis are stubs, the settings store and the workspace are the test's own.
"""
from __future__ import annotations

import json
from pathlib import Path

from kazma_core import config_store
from kazma_core.tools import read_url, research_pipeline as pipeline
from kazma_core.web_acquire import research_pipeline_job as stages
from kazma_core.web_acquire.result import FetchResult


def page(url: str, text: str, *, final: str | None = None, status: int | None = 200,
         quality: str = "usable") -> FetchResult:
    """A fetched page: *final* is where its redirects ended (the request
    itself when None), *status* the HTTP answer."""
    return FetchResult(ok=True, url=url, text=text, final_url=final or url, http_status=status,
                       quality=quality, links_complete=True, backend="httpx")


def install(monkeypatch, tmp_path: Path, pages: dict[str, FetchResult], synthesis: str, *,
            docx=None) -> config_store.ConfigStore:
    from kazma_core.tools import research_planner, research_synthesize
    import kazma_core.web_acquire as acquisition
    from kazma_core.web_acquire.serp import SearchResult

    store = config_store.ConfigStore(str(tmp_path / "settings.db"))
    root = tmp_path / "workspace"
    monkeypatch.setattr(config_store, "get_config_store", lambda: store)
    monkeypatch.setattr(pipeline, "_get_ws_root", lambda: root)
    monkeypatch.setattr(read_url, "_workspace_root", lambda: root)
    monkeypatch.setattr("kazma_core.tools.research_synthesize._workspace_root", lambda: root)
    monkeypatch.setattr("kazma_core.tools.research_readiness.research_readiness", lambda **kw: {"ready": True})
    monkeypatch.setattr(stages, "_scope_signature", lambda: "fixed-fixture-scope")
    monkeypatch.setenv("KAZMA_RESEARCH_GAP_LOOP", "0")
    monkeypatch.setenv("KAZMA_BROWSER_NETWORK_MODE", "compatibility")

    async def plan(*args, **kwargs):
        return research_planner.ResearchPlan(search_queries=["initial"])

    async def search(query, **kwargs):
        return SearchResult(ok=True, query=query, urls=list(pages))

    async def fetch(url, **kwargs):
        return pages[url]

    async def synthesize(paths, *, question, **kwargs):
        return synthesis

    monkeypatch.setattr(research_planner, "plan_research_queries", plan)
    monkeypatch.setattr(acquisition, "search", search)
    monkeypatch.setattr(read_url, "fetch_result", fetch)
    monkeypatch.setattr(research_synthesize, "synthesize_from_digests", synthesize)
    if docx is not None:
        monkeypatch.setattr("kazma_skills.native.document_generator.tools.generate_docx", docx)
    return store


async def run(topic: str, **options) -> tuple[str, Path | None]:
    """The run's summary and its output folder (None when it made none)."""
    from kazma_core.web_acquire import crawl_jobs

    import re

    options = dict(dict(depth="deep", max_sources=2, parallel_acquire=False), **options)
    result = await pipeline.run_research_pipeline(topic, **options)
    job = re.search(r"\*\*Durable job:\*\* `([0-9a-f]{32})`", result)
    row = crawl_jobs.inspect_jobs(job.group(1)) if job else None
    if not row:
        return result, None
    return result, Path(row["policy"]["workspace"]) / row["policy"]["output"]


def receipts(out: Path) -> list[dict]:
    return json.loads((out / "sources.json").read_text(encoding="utf-8"))


def counted(out: Path) -> list[dict]:
    return [r for r in receipts(out) if r.get("ok")]
