# clipboard: Bellhaven ownership sync

Keeps CRM parent-company links in step with Bellhaven Senior Living's website. It scrapes the locations, matches them to CRM accounts, proposes fixes with evidence, writes approved fixes back through the CRM API, and runs daily.

Work in progress.

## Setup
```bash
python3 -m venv .venv && .venv/bin/pip install requests pandas beautifulsoup4 rapidfuzz python-dotenv flask
cp .env.example .env   # then add your CRM token
.venv/bin/python src/pull.py   # read-only snapshot of the website and the CRM into data/raw/
```
