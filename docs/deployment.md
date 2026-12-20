# Deployment guide (free)

This guide puts the AI Voice Interviewer on the internet so other people can open it with a
link, for example the people watching your demo video. Everything here costs nothing.

There are two ways. Pick one:

| | **Way A: your laptop + a tunnel** | **Way B: a free cloud server** |
|---|---|---|
| Time | About 20 minutes | About 1–1.5 hours |
| Cost | Free, no card | Free, but Oracle asks for a card to check you're a real person (it isn't charged) |
| Stays online | Only while your laptop is on and the commands are running | All the time |
| Link | A random `https://….trycloudflare.com` address that changes each time you start the tunnel | A fixed `https://….sslip.io` address |
| Best for | Recording the demo, or a live demo today | Sharing a link that keeps working |

Both ways use **LiveKit Cloud's free plan** for the live audio. You don't run your own LiveKit
server on the internet. Reaching your own LiveKit server from outside needs extra network
setup (UDP ports and a TURN server), and the cloud plan avoids all of it.

---

## Part 0: Things to know first

**What has to run.** The project has four programs, plus the database:

| Program | Command on your machine today | What it does |
|---|---|---|
| API | `make dev-api` | The back end: rules, database, scoring, permissions |
| Website | `make dev-web` | The pages people click. It passes requests on to the API |
| LiveKit | `make voice-server` | The live audio room. **Replaced by LiveKit Cloud here** |
| Voice worker | `make dev-agent` | The AI interviewer. It joins the room, listens, speaks and records |
| PostgreSQL | (already running) | The database |

**Only the website faces the internet.** Visitors talk to the website. The website talks to
the API on the same machine (`http://127.0.0.1:8000`), so the API never needs to be public.

**HTTPS is required.** Browsers only allow the microphone, camera and screen sharing on
`https://` pages (or `localhost`). Both ways below give you HTTPS for free.

**We keep `ENVIRONMENT=dev`.** In `prod` mode the demo sign-in buttons are turned off, and
sign-in works only by emailed link. No email provider is connected yet, so in `prod` nobody
could sign in. In `dev` mode:
- the **demo sign-in buttons** work (Admin, Recruiter, Hiring Manager, Viewer);
- "sent" emails, such as candidate invites, appear on the page `/dev/outbox` instead of being sent.

⚠️ This also means **anyone with your link can sign in to the demo company**. That's fine for
a demo, with no real candidate data. Turn it off when the demo is over (Part 4).

**Your Gnani key** stays in `.env` on the machine. Never paste it into a chat, email or
document.

---

## Part 1: LiveKit Cloud (both ways need this, 5 minutes)

1. Go to **https://cloud.livekit.io** and sign up (free; Google or GitHub sign-in works).
2. Create a project. Any name, for example `interviewer-demo`.
3. Open **Settings → Keys** (sometimes shown as "API Keys"). Create a key. You get three values:
   - **URL**, like `wss://interviewer-demo-abc123.livekit.cloud`;
   - **API Key**, like `APIxxxxxxxx`;
   - **API Secret**, a long string. It's shown only once, so copy it now.
4. Keep these three for the next part. Treat the secret like a password.

The free plan has enough minutes for demos. If LiveKit changes its plan limits, the website
tells you.

---

## Way A: Your laptop + a Cloudflare tunnel (fastest)

A *tunnel* is a small program that gives your laptop's website a public `https://` address.
Cloudflare's "quick tunnel" needs no account.

### A1. Install the tunnel program (once)

On Ubuntu:

```bash
curl -L -o cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
sudo dpkg -i cloudflared.deb
cloudflared --version
```

### A2. Stop what's running now

Stop your four terminals (`make dev-api`, `make dev-web`, `make voice-server`,
`make dev-agent`) with **Ctrl+C**. We start them again in a slightly different way.

### A3. Start the tunnel first, to get your address

In a new terminal:

```bash
cloudflared tunnel --url http://localhost:3000
```

After a few seconds it prints a box with an address like:

```
https://bright-river-1234.trycloudflare.com
```

Copy it. **Leave this terminal running.** Closing it takes the site offline, and the next
start gives a new address.

### A4. Point the settings at the new address and at LiveKit Cloud

Open the `.env` file in the project folder in your editor (not in a chat) and change these
lines. Use your tunnel address and your LiveKit values:

```ini
ENVIRONMENT=dev
WEB_BASE_URL=https://bright-river-1234.trycloudflare.com
CORS_ORIGINS=["https://bright-river-1234.trycloudflare.com"]

LIVEKIT_URL=wss://interviewer-demo-abc123.livekit.cloud
LIVEKIT_PUBLIC_URL=wss://interviewer-demo-abc123.livekit.cloud
LIVEKIT_API_KEY=APIxxxxxxxx
LIVEKIT_API_SECRET=the-long-secret
```

Leave everything else as it is. `GNANI_API_KEY`, `AGENT_API_TOKEN` and the database lines
stay the same.

Why: the API only accepts changes from the address in `WEB_BASE_URL`, and links in invites
point there. The LiveKit lines move the audio room from your laptop to the cloud.

### A5. Build the website for real use (once per code change)

`make dev-web` is the development mode. It's slower and shows the red error overlay. For
visitors, build once and run the finished version:

```bash
corepack pnpm --filter web build
```

This takes 1–2 minutes.

### A6. Start everything (three terminals)

```bash
# Terminal 1: API
make migrate
uv run uvicorn interviewer_api.main:app --port 8000

# Terminal 2: website (1 = one proxy, the tunnel, sits in front of it)
TRUSTED_PROXY_HOPS=1 corepack pnpm --filter web start

# Terminal 3: voice worker
uv run python -m interviewer_agent.worker start
```

You don't need `make voice-server` any more, because LiveKit Cloud replaces it.

### A7. Add the demo data (once)

```bash
make demo-seed
```

### A8. Try it

1. On your phone (mobile data, to be sure it works from outside), open the tunnel address.
   You should see the home page.
2. On a computer, open the address in **Chrome or Edge** → **Sign in** → **Admin** demo button.
3. Open an interview → **Candidates** → add yourself → open the invite link in a private
   window → go through the device check → start the interview. You should hear the AI.

**Next time** (new tunnel address): repeat A3 and A4 (only `WEB_BASE_URL` and
`CORS_ORIGINS` change), restart the API (Terminal 1), then A6. No rebuild is needed unless
the code changed.

---

## Way B: A free cloud server (always online)

We use **Oracle Cloud's "Always Free"** server. It's a real Linux machine with 4 processor
cores and 24 GB of memory, enough for everything, and it stays free with no time limit.

### B1. Create the server

1. Sign up at **https://www.oracle.com/cloud/free/**. It asks for a card to check identity;
   Always Free resources are never charged. Pick a *home region* near you (for India, Mumbai
   or Hyderabad). It can't be changed later.
2. In the console: **Compute → Instances → Create instance**.
   - **Image:** Canonical **Ubuntu 24.04**.
   - **Shape:** *Ampere* → **VM.Standard.A1.Flex**, 4 OCPUs, 24 GB memory (marked "Always
     Free eligible").
   - **SSH keys:** "Generate a key pair" and **download the private key**. You need it to log
     in.
   - Create. Wait until it says *Running*, and copy its **Public IP address** (like
     `140.238.12.34`).

   If it says "Out of capacity" for Ampere, try again later or pick another availability
   domain. This is common and isn't a mistake on your part.

3. **Open the web ports.** Instance page → *Subnet* link → *Security List* → **Add Ingress
   Rules**: source `0.0.0.0/0`, TCP, destination port **80**; then one more for **443**.

### B2. Log in to the server

From your laptop (replace the file name and IP):

```bash
chmod 600 ~/Downloads/ssh-key-*.key
ssh -i ~/Downloads/ssh-key-*.key ubuntu@140.238.12.34
```

Every command from here on runs **on the server**.

Oracle's Ubuntu image also has its own firewall that blocks ports 80 and 443. Open them:

```bash
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo apt-get update && sudo apt-get install -y iptables-persistent
sudo netfilter-persistent save
```

### B3. Your free web address

You need a name, not just an IP, for HTTPS. **sslip.io** gives every IP a free name. Write
the IP with dashes:

```
140-238-12-34.sslip.io
```

Your site will be `https://140-238-12-34.sslip.io`. Nothing to sign up for. In the rest of
this guide, replace **`YOUR-NAME`** with yours.

### B4. Install the tools (about 10 minutes)

```bash
# Basics, Postgres 16, Python 3.12 (Ubuntu 24.04's defaults)
sudo apt-get install -y git make curl build-essential postgresql python3.12 python3.12-venv

# Node.js 22
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt-get install -y nodejs

# uv (the Python tool the project uses)
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.bashrc

# Caddy (the HTTPS front door; gets free certificates by itself)
sudo apt-get install -y debian-keyring debian-archive-keyring apt-transport-https
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt-get update && sudo apt-get install -y caddy
```

### B5. Get the code onto the server

**If your GitHub repository is private**, create a read-only *deploy key*:
1. On the server: `ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519 && cat ~/.ssh/id_ed25519.pub`
2. On GitHub: repository → *Settings → Deploy keys → Add deploy key*, paste the line, leave
   "write access" off.

Then clone and check out the branch you want to run:

```bash
cd ~
git clone git@github.com:YOUR-GITHUB-USER/YOUR-REPO.git gnani-interviewer
cd gnani-interviewer
git checkout phase-6-demo-proctoring-evaluation   # or main, once merged
```

(The demo-track branch has to be pushed to GitHub first. Ask me to push it when you're ready.)

### B6. Install the project and create the database

These are the same steps as the README Quickstart:

```bash
sudo -u postgres createuser --createdb --createrole ubuntu

make setup      # Python and Node packages, and the face model (a few minutes)
make env        # creates .env with fresh secret keys
make db-setup   # creates the database and its restricted app user
make migrate    # creates the tables
```

### B7. Fill in the settings

```bash
nano .env
```

Change these lines (Ctrl+O, Enter to save; Ctrl+X to exit):

```ini
ENVIRONMENT=dev
WEB_BASE_URL=https://YOUR-NAME
CORS_ORIGINS=["https://YOUR-NAME"]
API_BASE_URL=http://127.0.0.1:8000
TRUSTED_PROXY_HOPS=1

LIVEKIT_URL=wss://interviewer-demo-abc123.livekit.cloud
LIVEKIT_PUBLIC_URL=wss://interviewer-demo-abc123.livekit.cloud
LIVEKIT_API_KEY=APIxxxxxxxx
LIVEKIT_API_SECRET=the-long-secret

SPEECH_MODE=gnani
GNANI_API_KEY=your-gnani-key
```

Back up the `KEK_B64` line somewhere safe, such as a password manager. If it's lost, the
stored names and emails can't be read again.

### B8. Build the website

```bash
corepack pnpm --filter web build
```

### B9. Make the programs start by themselves

These three small files tell Linux to run the API, website and worker, and to restart them
if they stop or the server reboots.

```bash
sudo tee /etc/systemd/system/interviewer-api.service >/dev/null <<'EOF'
[Unit]
Description=Interviewer API
After=network.target postgresql.service

[Service]
User=ubuntu
WorkingDirectory=/home/ubuntu/gnani-interviewer
ExecStart=/home/ubuntu/.local/bin/uv run uvicorn interviewer_api.main:app --host 127.0.0.1 --port 8000
Restart=always

[Install]
WantedBy=multi-user.target
EOF

sudo tee /etc/systemd/system/interviewer-web.service >/dev/null <<'EOF'
[Unit]
Description=Interviewer website
After=network.target interviewer-api.service

[Service]
User=ubuntu
WorkingDirectory=/home/ubuntu/gnani-interviewer
Environment=TRUSTED_PROXY_HOPS=1
Environment=API_BASE_URL=http://127.0.0.1:8000
Environment=PORT=3000
Environment=HOSTNAME=127.0.0.1
ExecStart=/usr/bin/corepack pnpm --filter web start
Restart=always

[Install]
WantedBy=multi-user.target
EOF

sudo tee /etc/systemd/system/interviewer-worker.service >/dev/null <<'EOF'
[Unit]
Description=Interviewer voice worker
After=network.target interviewer-api.service

[Service]
User=ubuntu
WorkingDirectory=/home/ubuntu/gnani-interviewer
ExecStart=/home/ubuntu/.local/bin/uv run python -m interviewer_agent.worker start
Restart=always

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now interviewer-api interviewer-web interviewer-worker
```

Check they're running (each should say `active (running)`):

```bash
systemctl status interviewer-api interviewer-web interviewer-worker --no-pager
```

### B10. Turn on HTTPS

```bash
sudo tee /etc/caddy/Caddyfile >/dev/null <<'EOF'
YOUR-NAME {
    reverse_proxy 127.0.0.1:3000
}
EOF
sudo systemctl restart caddy
```

Replace `YOUR-NAME` first, for example `140-238-12-34.sslip.io`. Caddy fetches a free
certificate from Let's Encrypt within a minute.

### B11. Demo data and a test

```bash
make demo-seed
```

Open `https://YOUR-NAME` in Chrome. You should get a padlock and the home page. Sign in with
the **Admin** demo button and run one interview yourself, as in step A8.

### B12. Updating later

When you change the code:

```bash
cd ~/gnani-interviewer
git pull
make setup
make migrate
corepack pnpm --filter web build
sudo systemctl restart interviewer-api interviewer-web interviewer-worker
```

---

## Part 3: When something goes wrong

| What you see | Likely cause | Fix |
|---|---|---|
| Page doesn't load at all (Way B) | Ports 80/443 closed | Check both the Security List (B1 step 3) and the `iptables` lines (B2) |
| No padlock, or a certificate error (Way B) | Caddy couldn't get a certificate | `sudo journalctl -u caddy -n 50`. Usually it's the ports, or a typo in the name |
| Buttons fail with "origin not allowed" or nothing saves | `WEB_BASE_URL` / `CORS_ORIGINS` don't match the address in the browser exactly | Fix `.env`, restart the API |
| Microphone, camera or screen share never asks | The page isn't on `https://` | Use the https address |
| Candidate joins but never hears the AI | Worker isn't running or can't reach LiveKit | Way A: look at Terminal 3. Way B: `journalctl -u interviewer-worker -n 100`. Check the three `LIVEKIT_` lines |
| AI speaks in a robotic stand-in voice | Gnani key missing | Put `GNANI_API_KEY` in `.env`, restart the worker |
| Invite email never arrives | No email provider is connected yet | Open `/dev/outbox` on your site and copy the link from there |
| Website shows an old version | The website wasn't rebuilt | Run the build step again, then restart the website |

Logs (Way B): `journalctl -u interviewer-api -f` (Ctrl+C to stop watching). Same for
`interviewer-web` and `interviewer-worker`.

---

## Part 4: When the demo is over

- **Way A:** press Ctrl+C in the tunnel terminal. The link stops working immediately.
- **Way B:** `sudo systemctl stop caddy` takes the site offline but keeps everything. To delete
  it for good, terminate the instance in the Oracle console.
- Before real candidates use it, this setup is **not enough**. Real use needs:
  - `ENVIRONMENT=prod`;
  - a real email provider;
  - a Cloudflare Turnstile key;
  - the encryption key in a key manager;
  - backups of the database and `var/recordings/`;
  - the security, privacy and compliance work (Phase 12) we skipped for the demo.

  The README's "Production notes" list the settings.

## What this guide doesn't cover

- **Steps I haven't run.** I wrote this guide from the project's settings and the providers'
  usual setup. I haven't run either way myself, and screen names at Oracle and LiveKit
  sometimes change. If a step looks different, follow the closest match, or ask me with a
  screenshot.
- **Proctoring hasn't been tried in a browser yet.** Try one full interview before recording.
