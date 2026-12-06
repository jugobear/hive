#!/usr/bin/env python3
# First boot of a Hive Server VM made by the Oracle stack (main.tf): cloud-init runs this once, as root.
# It installs Hive Server the way `sudo ./hive-server` would (own `hive` user, systemd, Claude Code + Codex ready to sign
# in from the dashboard), and meanwhile serves one private setup page on port 80 at /<claim token>: the stack's
# "Finish setup" button. That page hands the owner Tailscale's sign-in for this server, so the server joins the same
# Tailscale account as their phone, then closes itself. No keys to copy: the owner signs in to Oracle and Tailscale only.
import hashlib, hmac, html, http.server, json, os, platform, subprocess, tarfile, tempfile, threading, time
import urllib.request

STATE = "/var/lib/hive"
BIN = f"{STATE}/bin"
RELEASES = "https://github.com/agenticaiuw/hive/releases/download/latest"
CLAUDE = "https://downloads.claude.ai/claude-code-releases"
ARCH = "aarch64" if platform.machine() in ("aarch64", "arm64") else "x86_64"
LOG = "/var/log/hive-bootstrap.log"

status = {"step": "Installing Hive Server…", "error": ""}


def log(m):
    with open(LOG, "a") as f:
        f.write(f"{time.strftime('%H:%M:%S')} {m}\n")


def metadata(key, default=""):
    try:
        r = urllib.request.Request(f"http://169.254.169.254/opc/v2/instance/metadata/{key}", headers={"Authorization": "Bearer Oracle"})
        return urllib.request.urlopen(r, timeout=10).read().decode().strip() or default
    except Exception:
        return default


def get(url, dest=None, sha256=None, tries=5):
    for n in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                data = r.read()
            if sha256 and hashlib.sha256(data).hexdigest() != sha256:
                raise ValueError("checksum mismatch")
            if dest is None:
                return data
            tmp = dest + ".part"
            with open(tmp, "wb") as f:
                f.write(data)
            os.chmod(tmp, 0o755)
            os.replace(tmp, dest)
            return dest
        except Exception as e:
            log(f"{url}: {e} (try {n + 1})")
            time.sleep(5 * (n + 1))
    raise RuntimeError(f"Couldn't download {url}")


def sh(*a):
    subprocess.run(a, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def claude():
    ver = get(f"{CLAUDE}/latest").decode().strip()
    plat = f"linux-{'arm64' if ARCH == 'aarch64' else 'x64'}"
    p = json.loads(get(f"{CLAUDE}/{ver}/manifest.json"))["platforms"][plat]
    get(f"{CLAUDE}/{ver}/{plat}/{p.get('binary', 'claude')}", f"{BIN}/claude", p["checksum"])


def codex():
    tgz = get(f"https://github.com/openai/codex/releases/latest/download/codex-{ARCH}-unknown-linux-musl.tar.gz")
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "codex.tgz")
        open(f, "wb").write(tgz)
        with tarfile.open(f) as t:
            member = next(m for m in t.getmembers() if m.isfile())
            src = t.extractfile(member).read()
    open(f"{BIN}/codex.part", "wb").write(src)
    os.chmod(f"{BIN}/codex.part", 0o755)
    os.replace(f"{BIN}/codex.part", f"{BIN}/codex")


def swap():
    # The 1 GB AMD micro needs room for Hive Server plus a Claude Code or Codex run.
    mem = int(open("/proc/meminfo").read().split()[1])
    if mem > 3 << 20 or os.path.exists("/swapfile"):
        return
    for c in (["fallocate", "-l", "4G", "/swapfile"], ["chmod", "600", "/swapfile"], ["mkswap", "/swapfile"], ["swapon", "/swapfile"]):
        subprocess.run(c, capture_output=True)
    with open("/etc/fstab", "a") as f:
        f.write("/swapfile none swap sw 0 0\n")


def install(engine):
    swap()
    os.makedirs(BIN, exist_ok=True)
    status["step"] = "Downloading Hive Server…"
    get(f"{RELEASES}/hive-server-linux-{ARCH}", f"{BIN}/hive-server")
    # Both AIs are installed, so the owner can sign in to either from the dashboard; `engine` is the one Hive starts with.
    # One AI failing to download doesn't stop setup: the dashboard offers whichever is installed.
    got = []
    for name, fetch in (("claude", claude), ("codex", codex)):
        status["step"] = f"Downloading {'Claude Code' if name == 'claude' else 'Codex'}…"
        try:
            fetch()
            got.append(name)
        except Exception as e:
            log(f"{name}: {e}")
    if not got:
        raise RuntimeError("Couldn't download Claude Code or Codex.")
    open(f"{STATE}/engine", "w").write(engine if engine in got else got[0])
    status["step"] = "Starting Hive Server…"
    if subprocess.run(["id", "-u", "hive"], capture_output=True).returncode:
        sh("useradd", "--system", "--home-dir", STATE, "--shell", "/usr/sbin/nologin", "hive")
    sh("chown", "-R", "hive:hive", STATE)
    sh("chmod", "700", STATE)
    # The same service hive-server's own installer writes (cloud/server/main.rs).
    open("/etc/systemd/system/hive-server.service", "w").write(
        "[Unit]\nDescription=Hive's server\nAfter=network-online.target\n\n[Service]\nUser=hive\n"
        f"Environment=HIVE_STATE={STATE} HOME={STATE}\nExecStart={BIN}/hive-server run\nRestart=always\nRestartSec=3\n"
        "NoNewPrivileges=yes\nProtectHome=yes\nPrivateTmp=yes\n\n[Install]\nWantedBy=multi-user.target\n")
    sh("systemctl", "daemon-reload")
    sh("systemctl", "enable", "--now", "hive-server")


def tailnet():
    try:
        return json.load(open(f"{STATE}/tailnet.json"))
    except Exception:
        return {}


PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Hive Server setup</title>{refresh}<style>:root{{color-scheme:dark}}body{{margin:0;min-height:100vh;display:grid;place-items:center;
background:#14110f;color:#f6f1e6;font:16px/1.55 system-ui,-apple-system,sans-serif}}main{{max-width:440px;padding:28px}}
h1{{font-size:22px;margin:0 0 10px}}p{{color:#b5ada2}}a.b{{display:inline-block;margin-top:8px;padding:12px 20px;border-radius:999px;
background:#f0b43a;color:#1d1404;font-weight:650;text-decoration:none}}.e{{color:#f08a6c}}</style><main>{body}</main>"""


def page():
    t, err = tailnet(), status["error"]
    if err:
        return PAGE.format(refresh="", body=f"<h1>Setup hit a problem</h1><p class=e>{html.escape(err)}</p>"
                           "<p>Restart the VM from Oracle Cloud's console to try again.</p>")
    if t.get("address"):
        return PAGE.format(refresh="", body="<h1>Your Hive Server is ready</h1><p>It's on your Tailscale account now. "
                           "Open Hive on your iPhone (signed in to the same Tailscale account): it finds this server by "
                           "itself. Then sign in to Claude or ChatGPT on the dashboard, and you're done.</p>"
                           "<p>You can close this page; it turns itself off.</p>")
    if t.get("login"):
        return PAGE.format(refresh="<meta http-equiv=refresh content=6>", body="<h1>Last step: Tailscale</h1><p>Sign in with "
                           "<b>the same Tailscale account as your phone</b>, so your phone can reach this server privately.</p>"
                           f"<a class=b href=\"{html.escape(t['login'])}\" target=_blank rel=noopener>Sign in to Tailscale</a>"
                           "<p>This page updates once you've signed in.</p>")
    return PAGE.format(refresh="<meta http-equiv=refresh content=4>",
                       body=f"<h1>Setting up your Hive Server</h1><p>{html.escape(status['step'])}</p><p>This takes a few minutes.</p>")


def serve(token):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            ok = hmac.compare_digest(self.path.strip("/").split("?")[0].encode(), token.encode())
            body = (page() if ok else "Not found").encode()
            self.send_response(200 if ok else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    s = http.server.ThreadingHTTPServer(("0.0.0.0", 80), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def firewall(on):
    # Oracle's Ubuntu images only let SSH through their own iptables rules: open port 80 just while setup runs.
    rule = ["INPUT", "-p", "tcp", "--dport", "80", "-j", "ACCEPT"]
    subprocess.run(["iptables", "-I" if on else "-D", *rule], capture_output=True)


def main():
    token, engine = metadata("hive_claim"), metadata("hive_ai", "claude")
    engine = engine if engine in ("claude", "codex") else "claude"
    server = None
    if len(token) >= 16:
        firewall(True)
        server = serve(token)
    try:
        install(engine)
        status["step"] = "Connecting to Tailscale…"
    except Exception as e:
        log(f"install failed: {e}")
        status["error"] = str(e)
    if not server:
        return
    # Keep the page up until the server is on the owner's Tailscale account (or a day passes), then a while longer.
    end = time.time() + 86400
    while time.time() < end and not tailnet().get("address") and not status["error"]:
        time.sleep(3)
    time.sleep(1800)
    server.shutdown()
    firewall(False)


if __name__ == "__main__":
    os.umask(0o022)
    main()
