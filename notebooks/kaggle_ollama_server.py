# %% [markdown]
# Ollama on 2x T4, reachable from the Lightning Studio through a Cloudflare quick tunnel.
# Settings needed: Accelerator = GPU T4 x2, Internet = On (both need a phone-verified Kaggle account).
# Use synthetic data only while this tunnel is in use: prompts leave the Studio.
# %%
import os, re, subprocess, time, urllib.request
MODELS = ["qwen2.5:14b", "qwen2.5-coder:14b", "qwen2.5vl:7b", "nomic-embed-text"]
print(subprocess.run("nvidia-smi -L; df -h /tmp | tail -1", shell=True, capture_output=True, text=True).stdout)
subprocess.run("(command -v zstd || (apt-get update -qq && apt-get install -y -qq zstd)) >/dev/null; curl -fsSL https://ollama.com/install.sh | sh", shell=True, check=True)
subprocess.run("curl -fsSL -o /tmp/cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 && chmod +x /tmp/cloudflared", shell=True, check=True)
env = {**os.environ, "OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_MODELS": "/tmp/ollama-models", "OLLAMA_CONTEXT_LENGTH": "16384",
       "OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0", "OLLAMA_KEEP_ALIVE": "3h",
       "OLLAMA_MAX_LOADED_MODELS": "3",  # both 14B models plus vision do not fit in 32 GB; the idle one is evicted
       "OLLAMA_NUM_PARALLEL": "1"}
server = subprocess.Popen(["ollama", "serve"], env=env, stdout=open("/tmp/ollama.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
for _ in range(60):
    try:
        print(urllib.request.urlopen("http://127.0.0.1:11434/api/version", timeout=2).read().decode()); break
    except OSError:
        time.sleep(1)
# %%
for m in MODELS:
    t = time.time(); r = subprocess.run(["ollama", "pull", m], env=env, capture_output=True, text=True)
    print(m, "ok" if r.returncode == 0 else r.stderr[-300:], f"{time.time()-t:.0f}s")
for m in ["qwen2.5:14b", "nomic-embed-text", "qwen2.5vl:7b"]:  # load now, so the first request does not wait on the tunnel's 100 s limit
    subprocess.run(["ollama", "run", m, "Say ok"], env=env, capture_output=True, text=True)
print(subprocess.run(["ollama", "ps"], env=env, capture_output=True, text=True).stdout)
# %%
tunnel = subprocess.Popen(["/tmp/cloudflared", "tunnel", "--no-autoupdate", "--url", "http://127.0.0.1:11434",
                           "--http-host-header", "localhost:11434"], stdout=open("/tmp/cf.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
url = None
while not url:
    time.sleep(2); m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", open("/tmp/cf.log").read()); url = m and m[0]
print(f"\nOLLAMA_BASE_URL={url}/v1\n")
# %%
while True:  # keeps the session alive; interrupt to stop
    time.sleep(300); print(time.strftime("%H:%M"), "ollama", server.poll() is None, "tunnel", tunnel.poll() is None, flush=True)
