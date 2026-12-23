# Crop lane worker
import os, json, time, requests
ANTHROPIC_KEY = os.environ["ANTHROPIC_KEY"]
OPENAI_KEY = os.environ["OPENAI_KEY"]
REG = "register_485.json"
def load_register(): return json.load(open(REG))
def save_register(reg): json.dump(reg, open(REG, "w"), indent=2)
def next_queued(reg):
    for j in reg["jobs"]:
        if j["status"] == "queued" and j["lane"] == "crop": return j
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
    reg = load_register()
    total = sum(1 for j in reg["jobs"] if j["status"] == "queued" and j["lane"] == "crop")
    if not total: print("No queued jobs"); return
    attempted = set()
    cycle = 0
    while True:
        job = None
        for j in reg["jobs"]:
            if j["status"] == "queued" and j["lane"] == "crop" and j["id"] not in attempted:
                job = j
                break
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
            job["status"] = "done"
            job["packet"] = packet
            job["result"] = result
            job["author_seconds"] = round(t1 - t0, 1)
            job["exec_seconds"] = round(t2 - t1, 1)
            save_register(reg)
            print(f"Done {job['id']} author={job['author_seconds']}s exec={job['exec_seconds']}s")
        except Exception as e:
            print(f"Error {job['id']}: {type(e).__name__}: {e}")
if __name__ == "__main__": main()
