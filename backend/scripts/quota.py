"""Print the remaining HUIT budget. The key is read from .env and never printed."""

import re
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tg.llm import read_key  # noqa: E402
from tg.pipeline import load_env  # noqa: E402

ENDPOINTS = {
    "openai-direct": "https://apis.huit.harvard.edu/ais-openai-direct/v2/apigee/quota",
    "bedrock": "https://apis.huit.harvard.edu/ais-bedrock-llm/apigee/quota",
}

load_env(Path(__file__).resolve().parents[2] / "cases")
key = read_key("HUIT_API_KEY")
for name, url in ENDPOINTS.items():
    try:
        r = httpx.get(url, headers={"x-api-key": key}, timeout=30)
    except httpx.HTTPError as e:
        print(f"{name}: request failed ({type(e).__name__})")
        continue
    m = re.search(r'"remaining_limit"\s*:\s*"([^"]+)"', r.text)
    limit = re.search(r'"limit"\s*:\s*"([^"]+)"', r.text)
    if r.status_code == 200 and m:
        print(f"{name}: remaining {m.group(1)} of {limit.group(1) if limit else '?'} USD")
    else:
        print(f"{name}: status {r.status_code}")
