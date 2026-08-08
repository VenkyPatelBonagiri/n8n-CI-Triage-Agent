import json
import os
from mcp.server.fastmcp import FastMCP
import httpx
import zipfile
import io


mcp = FastMCP("ci-triage-server", host="0.0.0.0", port=8000)

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
INCIDENTS_FILE = "data/incidents.json"

def _load_incidents():
    if not os.path.exists(INCIDENTS_FILE):
        return []
    with open(INCIDENTS_FILE, "r") as f:
        return json.load(f)

def _save_incident(error_text: str, resolution: str):
    incidents = _load_incidents()
    incidents.append({"error": error_text, "resolution": resolution})
    with open(INCIDENTS_FILE, "w") as f:
        json.dump(incidents, f, indent=2)

@mcp.tool()
async def get_failed_run_logs(owner: str, repo: str, run_id: str) -> str:
    """Fetch and extract the failure details from a GitHub Actions run's logs."""
    url = f"https://api.github.com/repos/{owner}/{repo}/actions/runs/{run_id}/logs"
    headers = {"Authorization": f"Bearer {GITHUB_TOKEN}"} if GITHUB_TOKEN else {}
    async with httpx.AsyncClient() as client:
        resp = await client.get(url, headers=headers, follow_redirects=False)
        if resp.status_code in (302, 303):
            redirect_url = resp.headers.get("location")
            if not redirect_url:
                return "Got a redirect but no location header was provided."
            log_resp = await client.get(redirect_url)
            if log_resp.status_code != 200:
                return f"Could not download logs from redirect (status {log_resp.status_code})"
            zip_bytes = log_resp.content
        elif resp.status_code == 200:
            zip_bytes = resp.content
        else:
            return f"Could not fetch logs (status {resp.status_code})"

    # Extract and scan for error lines across all log files in the zip
    try:
        error_lines = []
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
            for name in z.namelist():
                if name.endswith(".txt"):
                    with z.open(name) as f:
                        text = f.read().decode("utf-8", errors="ignore")
                        for line in text.splitlines():
                            lower = line.lower()
                            if any(kw in lower for kw in ["error", "failed", "exception", "assert"]):
                                error_lines.append(f"[{name}] {line.strip()}")
        if not error_lines:
            return "Logs downloaded but no obvious error lines were found. The failure may need manual review."
        # Limit output size to keep it manageable for the LLM
        summary = "\n".join(error_lines[:40])
        return f"Extracted error lines from run {run_id}:\n{summary}"
    except zipfile.BadZipFile:
        return "Downloaded content was not a valid zip file."

@mcp.tool()
async def search_past_incidents(error_text: str) -> str:
    """Search stored past incidents for similar error text."""
    incidents = _load_incidents()
    matches = [i for i in incidents if any(
        word in i["error"].lower() for word in error_text.lower().split() if len(word) > 4
    )]
    if not matches:
        return "No similar past incidents found."
    return json.dumps(matches[:3], indent=2)

@mcp.tool()
async def log_incident(error_text: str, resolution: str) -> str:
    """Save a resolved incident so future failures can match against it."""
    _save_incident(error_text, resolution)
    return "Incident logged."

if __name__ == "__main__":
    mcp.run(transport="sse")
