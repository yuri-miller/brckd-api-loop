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
    git("fetch", "-q", "origin", f"+refs/heads/{BRANCH}:refs/remotes/origin/{BRANCH}")
    git("reset", "-q", "--hard", f"origin/{BRANCH}")
def commit_and_push(message):
    git("add", REG)
    if git("diff", "--cached", "--quiet", check=False).returncode == 0: return True
    git("commit", "-q", "-m", message)
    r = git("push", "-q", "origin", f"HEAD:{BRANCH}", check=False)
    if r.returncode == 0: return True
    print(f"Push rejected or failed, reloading origin/{BRANCH}: {r.stderr.strip()}")
    return False
def eligible(j, attempted):
    return j["status"] == "queued" and j.get("lane") == LANE and j["id"] not in attempted
def claim_next(reg, attempted):
    # Claim in memory only. The register is committed once, at the end of the run.
    job = next((j for j in reg["jobs"] if eligible(j, attempted)), None)
    if not job: return None
    job["status"] = "claimed"
    job["claimed_lane"] = LANE
    job["lease_timestamp"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    print(f"Claimed {job['id']} lane={LANE} lease={job['lease_timestamp']}")
    return job
def mark_done(job, fields):
    job["status"] = "done"
    job.update(fields)
    for k in CLAIM_FIELDS: job.pop(k, None)
def release_claim(job):
    job["status"] = "queued"
    for k in CLAIM_FIELDS: job.pop(k, None)
def commit_final(results):
    # One commit at the end. Merge only this lane's finished jobs onto the latest register.
    if not results:
        print("No register changes to commit")
        return
    setup_git()
    for _ in range(MAX_PUSH_TRIES):
        sync_main()
        reg = load_register()
        for job in reg["jobs"]:
            if job["id"] in results and job.get("lane") == LANE:
                src = results[job["id"]]
                job.clear()
                job.update(src)
        save_register(reg)
        if commit_and_push(f"Save {LANE} register after run"):
            print(f"Committed register_485.json once for {LANE}")
            return
        time.sleep(0.5)
    raise RuntimeError(f"Could not push final register for {LANE} after {MAX_PUSH_TRIES} tries")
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
    reg = load_register()
    total = sum(1 for j in reg["jobs"] if j["status"] == "queued" and j.get("lane") == LANE)
    if not total: print("No queued jobs"); return
    attempted = set()
    results = {}
    cycle = 0
    run_t0 = time.time()
    try:
        while True:
            job = claim_next(reg, attempted)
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
                mark_done(job, fields)
                results[job["id"]] = dict(job)
                print(f"Done {job['id']} author={fields['author_seconds']}s exec={fields['exec_seconds']}s cycle={round(t2 - t0, 1)}s")
            except Exception as e:
                print(f"Error {job['id']}: {type(e).__name__}: {e}")
                release_claim(job)
                results[job["id"]] = dict(job)
                print(f"Released {job['id']} back to queued")
    finally:
        print(f"Run seconds {round(time.time() - run_t0, 1)}")
        commit_final(results)
if __name__ == "__main__": main()
