# Job Search Engine Studio

![Job Search Engine Studio](assets/banner.jpg)

A fast, open-web **Job Search Engine & Lead Extractor** built with **Python, FastAPI, Playwright, and BeautifulSoup**. Search for fresh job openings across multiple cities and remote roles, extract HR emails and phone numbers, score skill match percentages, and export results to a styled Excel (`.xlsx`) spreadsheet with clickable **Direct Apply** links.

---

## Key Features

- **Entire-Web Job Discovery**
  - Aggregates individual job postings from **Google Jobs (`udm=8`)**, real-time open feeds (**Remotive**, **Arbeitnow**), and **ATS / company career pages** (`schema.org/JobPosting` JSON-LD).
- **True Freshness Filtering**
  - Filter jobs posted in the **Past 24 Hours**, **Past 3 Days**, **Past 7 Days**, or **Past 30 Days**.
- **2-Layer HR Contact Crawler**
  - Scans job descriptions for recruiter emails/phones and crawls hiring companies' official `/careers` and `/contact` pages (automatically skipping job-board support emails).
- **Skill Match % Scoring**
  - Enter your skills (e.g. `python, django, fastapi, sql`) to score every job posting automatically.
- **Responsive Light & Dark Theme UI**
  - Built with Google Material Symbols and `Inter` / `Plus Jakarta Sans`, live table filtering, Pause/Resume/Stop controls, and one-click `.xlsx` export.

---

## Tech Stack

| Layer | Technology |
|---|---|
| **Backend** | Python 3.12, FastAPI, Uvicorn |
| **Browser & Scraping** | Playwright (Chrome), Requests, BeautifulSoup4 |
| **Export** | OpenPyXL (`.xlsx` with hyperlinks & auto-sized columns) |
| **Frontend** | HTML5, CSS3 (Light/Dark theme), Vanilla JS, Material Symbols |

---

## Quick Start

1. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   playwright install chromium
   ```

2. **Run the server**
   ```bash
   uvicorn app:app --host 127.0.0.1 --port 8092
   ```

3. **Open in browser**
   Visit [http://127.0.0.1:8092](http://127.0.0.1:8092), enter your target job role, cities, freshness filter, and skills, then click **START JOB SEARCH**.

---

## Exported Excel Columns

`Job Title` · `Company Name` · `Location` · `Posted / Freshness` · `Work Mode` · `Salary` · `Match %` · `HR Email` · `Phone` · `Direct Apply URL` · `Company Website` · `Source`
