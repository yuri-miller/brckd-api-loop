# Crop lane worker
import os, json, time, subprocess, requests
from datetime import datetime, timezone
ANTHROPIC_KEY = os.environ["ANTHROPIC_KEY"]
OPENAI_KEY = os.environ["OPENAI_KEY"]
REG = "register_485.json"
LANE = "crop"
BRANCH = "main"
MAX_PUSH_TRIES = 10
CLAIM_FIELDS = ("claimed_lane", "lease_timestamp")
def load_register(): return json.load(open(REG))
def save_register(reg): json.dump(reg, open(REG, "w"), indent=2)
def git(*args, check=True):
    return subprocess.run(["git", *args], check=check, capture_output=True, text=True)
def setup_git():
    if git("config", "user.name", check=False).returncode != 0:
        git("config", "user.name", os.environ.get("GITHUB_ACTOR") or "github-actions[bot]")
    if git("config", "user.email", check=False).returncode != 0:
        git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
def sync_main():
    # Discard any local unpushed state and load the latest register from origin.
    git("fetch", "-q", "origin", f"+refs/heads/{BRANCH}:refs/remotes/origin/{BRANCH}")
    git("reset", "-q", "--hard", f"origin/{BRANCH}")
def commit_and_push(message):
    # Returns True if pushed, False if origin/{BRANCH} moved first (caller reloads and retries).
    git("add", REG)
    if git("diff", "--cached", "--quiet", check=False).returncode == 0: return True
    git("commit", "-q", "-m", message)
    r = git("push", "-q", "origin", f"HEAD:{BRANCH}", check=False)
    if r.returncode == 0: return True
    print(f"Push rejected or failed, reloading origin/{BRANCH}: {r.stderr.strip()}")
    return False
def eligible(j, attempted):
    return j["status"] == "queued" and j.get("lane") == LANE and j["id"] not in attempted
def claim_next(attempted):
    # Atomically claim the next queued job of this lane by pushing the claim to origin/{BRANCH}.
    # A rejected push means another worker pushed first: reload and pick again.
    for _ in range(MAX_PUSH_TRIES):
        sync_main()
        reg = load_register()
        job = next((j for j in reg["jobs"] if eligible(j, attempted)), None)
        if not job: return None
        job["status"] = "claimed"
        job["claimed_lane"] = LANE
        job["lease_timestamp"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        save_register(reg)
        if commit_and_push(f"Claim {job['id']} for {LANE}"):
            print(f"Claimed {job['id']} lane={LANE} lease={job['lease_timestamp']}")
            return dict(job)
        time.sleep(0.5)
    raise RuntimeError(f"Could not push a claim after {MAX_PUSH_TRIES} tries")
def update_claimed(job_id, mutate, message):
    # Apply mutate to our claimed job on top of the latest register, so other lanes' updates are kept.
    for _ in range(MAX_PUSH_TRIES):
        sync_main()
        reg = load_register()
        job = next((j for j in reg["jobs"] if j["id"] == job_id), None)
        if job is None or job["status"] != "claimed" or job.get("claimed_lane") != LANE:
            print(f"Not updating {job_id}: it is no longer claimed by {LANE}")
            return False
        mutate(job)
        save_register(reg)
        if commit_and_push(message): return True
        time.sleep(0.5)
    raise RuntimeError(f"Could not push update for {job_id} after {MAX_PUSH_TRIES} tries")
def mark_done(job_id, fields):
    def mutate(job):
        job["status"] = "done"
        job.update(fields)
        for k in CLAIM_FIELDS: job.pop(k, None)
    return update_claimed(job_id, mutate, f"Done {job_id} ({LANE})")
def release_claim(job_id):
    # A failed job goes back to queued with its claim fields cleared, so a later run can retry it.
    def mutate(job):
        job["status"] = "queued"
        for k in CLAIM_FIELDS: job.pop(k, None)
    return update_claimed(job_id, mutate, f"Release {job_id} back to queued ({LANE})")
def next_queued(reg):
    for j in reg["jobs"]:
        if j["status"] == "queued" and j.get("lane") == LANE: return j
    return None
def author_packet(job):
    r = requests.post("https://api.openai.com/v1/chat/completions", headers={"Authorization": f"Bearer {OPENAI_KEY}"}, json={"model": "gpt-4o-mini", "messages": [{"role": "system", "content": "Author a concise job packet for a coding task. Return JSON with keys: instructions, files_touched, acceptance_criteria, test_cmd."}, {"role": "user", "content": json.dumps(job)}]}, timeout=120)
    print(r.status_code)
    print(r.text)
    return r.json()["choices"][0]["message"]["content"]
def execute_claude(packet):
    r = requests.post("https://api.anthropic.com/v1/messages", headers={"x-api-key": ANTHROPIC_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"}, json={"model": "claude-sonnet-5-5", "max_tokens": 8000, "messages": [{"role": "user", "content": packet}]}, timeout=300)
    print(r.status_code)
    print(r.text)
    blocks = r.json()["content"]
    return next(b["text"] for b in blocks if b.get("type") == "text")
def main():
    setup_git()
    sync_main()
    reg = load_register()
    total = sum(1 for j in reg["jobs"] if j["status"] == "queued" and j.get("lane") == LANE)
    if not total: print("No queued jobs"); return
    attempted = set()
    cycle = 0
    while True:
        job = claim_next(attempted)
        if not job: break
        cycle += 1
        print(f"Cycle {cycle} of {total}")
        attempted.add(job["id"])
        try:
            t0 = time.time()
            packet = author_packet(job)
            t1 = time.time()
            result = execute_claude(packet)
            t2 = time.time()
            fields = {"packet": packet, "result": result, "author_seconds": round(t1 - t0, 1), "exec_seconds": round(t2 - t1, 1)}
            if mark_done(job["id"], fields):
                print(f"Done {job['id']} author={fields['author_seconds']}s exec={fields['exec_seconds']}s")
        except Exception as e:
            print(f"Error {job['id']}: {type(e).__name__}: {e}")
            try:
                if release_claim(job["id"]): print(f"Released {job['id']} back to queued")
            except Exception as e2:
                print(f"Error releasing {job['id']}: {type(e2).__name__}: {e2}")
if __name__ == "__main__": main()
