"""
Job Search Engine Studio Backend (Standalone):
- Multi-source Job Scraper (Internshala, Naukri, Google Jobs)
- Freshness filters (24h, 3d, 7d, 30d)
- 2-layer HR Email & Phone extractor + Skill Match % scorer
- Styled Excel (.xlsx) export with Direct Apply links

Run locally:
    uvicorn app:app --host 127.0.0.1 --port 8092
"""

from __future__ import annotations

import os
import re
import threading
import time
from typing import Dict, List

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from excel_export import build_jobs_excel_bytes
from job_scraper import scrape_jobs

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")

app = FastAPI(title="Job Search Engine Studio", version="1.0.0")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class StartJobSearchRequest(BaseModel):
    source: str = Field(default="web", description="web")
    role: str = Field(..., min_length=1, max_length=200)
    locations: List[str] = Field(..., min_length=1)
    freshness: str = Field(default="7d", description="24h | 3d | 7d | 30d")
    work_mode: str = Field(default="all", description="all | remote | full-time | internship")
    skills: str = Field(default="", max_length=500)
    scroll_delay: float = Field(default=2.0, ge=1.0, le=15.0)
    max_per_location: int = Field(default=25, ge=1, le=150)
    fetch_contacts: bool = Field(default=True)
    headless: bool = Field(default=False)


class _JobSearchState:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.running = False
        self.paused = False
        self.status = "idle"
        self.source = "web"
        self.role = ""
        self.current_location = ""
        self.loc_index = 0
        self.loc_total = 0
        self.rows: List[Dict[str, str]] = []
        self.logs: List[str] = ["Ready. Enter a job role, cities, and freshness filter, then click START JOB SEARCH."]
        self.pause_event = threading.Event()
        self.stop_event = threading.Event()

    def append_log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        with self.lock:
            self.logs.append(f"[{ts}] {msg}")
            if len(self.logs) > 250:
                self.logs = self.logs[-250:]


STATE = _JobSearchState()


def _run_worker(req: StartJobSearchRequest) -> None:
    def _on_row(row: Dict[str, str]) -> None:
        with STATE.lock:
            STATE.rows.append(row)

    def _on_progress(loc: str, idx: int, total: int) -> None:
        with STATE.lock:
            STATE.current_location = loc
            STATE.loc_index = idx
            STATE.loc_total = total

    try:
        scrape_jobs(
            role=req.role,
            locations=req.locations,
            source=req.source,
            freshness=req.freshness,
            work_mode=req.work_mode,
            skills=req.skills,
            scroll_delay=req.scroll_delay,
            max_per_location=req.max_per_location,
            fetch_contacts=req.fetch_contacts,
            headless=req.headless,
            pause_event=STATE.pause_event,
            stop_event=STATE.stop_event,
            on_log=STATE.append_log,
            on_row=_on_row,
            on_progress=_on_progress,
        )
        with STATE.lock:
            STATE.running = False
            STATE.paused = False
            STATE.status = "stopped" if STATE.stop_event.is_set() else "completed"
    except Exception as exc:
        STATE.append_log(f"Error: {exc}")
        with STATE.lock:
            STATE.running = False
            STATE.paused = False
            STATE.status = "error"


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


@app.post("/api/jobs/start")
def start_job_search(req: StartJobSearchRequest):
    with STATE.lock:
        if STATE.running:
            raise HTTPException(status_code=409, detail="A job search is already running.")
        STATE.running = True
        STATE.paused = False
        STATE.status = "running"
        STATE.source = req.source
        STATE.role = req.role.strip()
        STATE.current_location = ""
        STATE.loc_index = 0
        STATE.loc_total = len([l for l in req.locations if l.strip()])
        STATE.pause_event.clear()
        STATE.stop_event.clear()
        STATE.append_log(
            f"Starting entire-web job search for '{req.role}' (freshness={req.freshness}) across {STATE.loc_total} location(s)..."
        )
        threading.Thread(target=_run_worker, args=(req,), daemon=True).start()
    return {"status": "started"}


@app.post("/api/jobs/pause")
def pause_job_search():
    with STATE.lock:
        if not STATE.running:
            return {"status": STATE.status}
        if STATE.paused:
            STATE.pause_event.clear()
            STATE.paused = False
            STATE.status = "running"
            STATE.append_log("Resumed job search.")
        else:
            STATE.pause_event.set()
            STATE.paused = True
            STATE.status = "paused"
            STATE.append_log("Paused job search.")
        return {"status": STATE.status, "paused": STATE.paused}


@app.post("/api/jobs/stop")
def stop_job_search():
    with STATE.lock:
        STATE.stop_event.set()
        STATE.pause_event.clear()
        STATE.paused = False
        if STATE.running:
            STATE.append_log("Stopping job search...")
        return {"status": "stopping"}


@app.post("/api/jobs/clear")
def clear_jobs():
    with STATE.lock:
        if STATE.running:
            raise HTTPException(status_code=409, detail="Stop the running search before clearing.")
        STATE.rows = []
        STATE.logs = ["Cleared results."]
        STATE.status = "idle"
        STATE.loc_index = 0
        STATE.loc_total = 0
        STATE.current_location = ""
    return {"status": "cleared"}


@app.get("/api/jobs/status")
def get_status():
    with STATE.lock:
        with_email = sum(1 for r in STATE.rows if r.get("email"))
        with_phone = sum(1 for r in STATE.rows if r.get("phone"))
        return {
            "status": STATE.status,
            "running": STATE.running,
            "paused": STATE.paused,
            "source": STATE.source,
            "role": STATE.role,
            "current_location": STATE.current_location,
            "loc_index": STATE.loc_index,
            "loc_total": STATE.loc_total,
            "total_results": len(STATE.rows),
            "with_email": with_email,
            "with_phone": with_phone,
            "rows": STATE.rows,
            "logs": STATE.logs,
        }


@app.get("/api/jobs/export")
def export_excel():
    with STATE.lock:
        if not STATE.rows:
            raise HTTPException(status_code=400, detail="No jobs to export.")
        rows_copy = list(STATE.rows)
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", STATE.role or "recent_jobs").strip("_").lower()
    xlsx_bytes = build_jobs_excel_bytes(rows_copy, sheet_name="Recent Jobs")
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{slug}_jobs.xlsx"'},
    )
