"""
The scoring robot. GitHub Actions runs this every 10 minutes (see
.github/workflows/score.yml). Each run it:

  1. accepts collaborator invites to repos named <bot_repo_name> (default quant-bot),
  2. finds every member's latest commit in that repo,
  3. runs each NEW commit on the hidden days of the live week, inside a sandbox
     (user `nobody`, no network, private /tmp, time limit),
  4. re-simulates the bot's orders with the official engine to get its PnL,
  5. saves all scores in league/state.json.enc (encrypted, holds the private
     scores) and the public leaderboard in docs/leaderboard.json.

Secrets (repo Settings -> Secrets and variables -> Actions):
  LEAGUE_KEY   password the hidden data and state are encrypted with
  LEAGUE_PAT   classic GitHub token (scope: repo) of the account members add as collaborator

Local test without GitHub:
  LEAGUE_KEY=... python league/score_all.py --local-bots some_dir --now "2026-11-29 12:00"
  (some_dir/<member>/trader.py ...). Add --no-sandbox if you are not root/sudo.
"""
import argparse
import datetime as dt
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.parse
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEAGUE = os.path.join(REPO, "league")
STARTER = os.path.join(REPO, "starter")
sys.path.insert(0, STARTER)

import engine  # noqa: E402  (official copy)

CONFIG = os.path.join(LEAGUE, "config.json")
STATE = os.path.join(LEAGUE, "state.json.enc")
PUBLIC = os.path.join(REPO, "docs", "leaderboard.json")
OFFICIAL_NAMES = {"engine.py", "datamodel.py", "run_bot.py"}
MAX_FILE = 500_000
MAX_TOTAL = 2_000_000
MAX_FILES = 50
NOBODY = 65534
WORKDIR = "/opt/league-run"


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------
def log(*a):
    print(*a, flush=True)


def ist_now(override=None):
    if override:
        return dt.datetime.strptime(override, "%Y-%m-%d %H:%M")
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=330)).replace(tzinfo=None)


def parse_ist(s):
    return dt.datetime.strptime(s, "%Y-%m-%d %H:%M")


def openssl(mode, src, dst):
    args = ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-salt",
            "-pass", "env:LEAGUE_KEY", "-in", src, "-out", dst]
    if mode == "d":
        args.insert(2, "-d")
    r = subprocess.run(args, capture_output=True)
    if r.returncode != 0:
        raise SystemExit(f"openssl {'decrypt' if mode == 'd' else 'encrypt'} failed "
                         f"(is LEAGUE_KEY right?)")


def load_state(tmp):
    if not os.path.exists(STATE):
        return {"weeks": {}}
    plain = os.path.join(tmp, "state.json")
    openssl("d", STATE, plain)
    with open(plain) as f:
        return json.load(f)


def save_state(state, tmp):
    plain = os.path.join(tmp, "state_out.json")
    with open(plain, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)
    openssl("e", plain, STATE)


def decrypt_hidden(week, tmp):
    enc = os.path.join(LEAGUE, "hidden", f"week{week}.tar.gz.enc")
    out_tgz = os.path.join(tmp, f"week{week}.tar.gz")
    openssl("d", enc, out_tgz)
    out = os.path.join(tmp, f"hidden_week{week}")
    os.makedirs(out, exist_ok=True)
    with tarfile.open(out_tgz) as t:
        for m in t.getmembers():
            if m.isfile() and "/" not in m.name.strip("./"):
                with open(os.path.join(out, os.path.basename(m.name)), "wb") as f:
                    f.write(t.extractfile(m).read())
    return out


# --------------------------------------------------------------------------
# GitHub
# --------------------------------------------------------------------------
class GitHub:
    def __init__(self, token):
        self.token = token

    def call(self, path, method="GET", raw=False):
        url = path if path.startswith("http") else "https://api.github.com" + path
        req = urllib.request.Request(url, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
        if raw:
            return data
        return json.loads(data) if data else None

    def paged(self, path):
        out, page = [], 1
        sep = "&" if "?" in path else "?"
        while True:
            batch = self.call(f"{path}{sep}per_page=100&page={page}")
            out.extend(batch)
            if len(batch) < 100:
                return out
            page += 1

    def accept_invites(self, repo_name):
        n = 0
        for inv in self.paged("/user/repository_invitations"):
            if inv["repository"]["name"].lower() == repo_name.lower():
                self.call(f"/user/repository_invitations/{inv['id']}", method="PATCH")
                n += 1
        return n

    def latest_commits(self, repo_name):
        me = self.call("/user")["login"].lower()
        found = []
        for r in self.paged("/user/repos?affiliation=collaborator"):
            if r["name"].lower() != repo_name.lower() or r["owner"]["login"].lower() == me:
                continue
            try:
                c = self.call(f"/repos/{r['full_name']}/commits?per_page=1&sha="
                              f"{urllib.parse.quote(r['default_branch'])}")
            except Exception:
                continue           # empty repo
            if c:
                found.append({"member": r["owner"]["login"], "repo": r["full_name"], "sha": c[0]["sha"]})
        return found

    def fetch_py_files(self, full_name, sha, dest):
        data = self.call(f"/repos/{full_name}/tarball/{sha}", raw=True)
        return extract_py(io.BytesIO(data), dest)


def extract_py(fileobj, dest):
    """Copies the top-level .py files of a repo tarball into dest. Returns list of names."""
    os.makedirs(dest, exist_ok=True)
    names, total = [], 0
    with tarfile.open(fileobj=fileobj, mode="r:gz") as t:
        for m in t.getmembers():
            parts = m.name.split("/")
            if not m.isfile() or len(parts) != 2:          # "<repo>-<sha>/<file>.py" only
                continue
            name = parts[1]
            if not name.endswith(".py") or name in OFFICIAL_NAMES or m.size > MAX_FILE:
                continue
            total += m.size
            if total > MAX_TOTAL or len(names) >= MAX_FILES:
                break
            with open(os.path.join(dest, name), "wb") as f:
                f.write(t.extractfile(m).read())
            names.append(name)
    return names


# --------------------------------------------------------------------------
# running one bot
# --------------------------------------------------------------------------
def run_bot(bot_dir, hidden_dir, time_limit, sandbox=True):
    """Runs the official runner on one bot. Returns (orders_csv_path_or_None, status dict, cleanup fn)."""
    sudo = [] if os.geteuid() == 0 else ["sudo", "-n"]
    if sandbox:
        work = WORKDIR
        subprocess.run(sudo + ["rm", "-rf", work], check=True)
        subprocess.run(sudo + ["mkdir", "-p", work], check=True)
        stage = tempfile.mkdtemp()
    else:
        work = tempfile.mkdtemp()
        stage = work
    os.makedirs(os.path.join(stage, "bot"), exist_ok=True)
    os.makedirs(os.path.join(stage, "out"), exist_ok=True)
    for f in os.listdir(bot_dir):
        shutil.copy(os.path.join(bot_dir, f), os.path.join(stage, "bot", f))
    shutil.copy(os.path.join(LEAGUE, "run_bot.py"), stage)
    for f in ("engine.py", "datamodel.py"):
        shutil.copy(os.path.join(STARTER, f), stage)
    shutil.copytree(hidden_dir, os.path.join(stage, "data"))

    py = sys.executable
    runner_args = [os.path.join(work, "run_bot.py"), os.path.join(work, "data"),
                   os.path.join(work, "out", "orders.csv"), os.path.join(work, "out", "status.json")]
    if sandbox:
        subprocess.run(sudo + ["cp", "-a", stage + "/.", work], check=True)
        shutil.rmtree(stage, ignore_errors=True)
        subprocess.run(sudo + ["chown", "-R", f"{NOBODY}:{NOBODY}", work], check=True)
        inner = ("mount -t tmpfs tmpfs /tmp && mount -t tmpfs tmpfs /var/tmp && "
                 "mount -t tmpfs tmpfs /dev/shm && cd " + work + " && exec timeout -k 10 " +
                 str(time_limit) + f" setpriv --reuid={NOBODY} --regid={NOBODY} --clear-groups "
                 "env -i PATH=/usr/bin:/bin HOME=" + work + " PYTHONDONTWRITEBYTECODE=1 " +
                 " ".join([py, "-s"] + runner_args))
        cmd = sudo + ["unshare", "--net", "--mount", "--fork", "--pid", "--mount-proc", "sh", "-c", inner]
    else:
        cmd = ["timeout", "-k", "10", str(time_limit), py, "-s"] + runner_args

    r = subprocess.run(cmd, capture_output=True, text=True)
    if sandbox:
        subprocess.run(sudo + ["pkill", "-9", "-u", str(NOBODY)], capture_output=True)

    def cleanup():
        if sandbox:
            subprocess.run(sudo + ["rm", "-rf", work], capture_output=True)
        else:
            shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(results, ignore_errors=True)

    # Copy the results out as root (-P: never follow a link), then own them.
    results = tempfile.mkdtemp()
    for name in ("orders.csv", "status.json"):
        src = os.path.join(work, "out", name)
        if sandbox:
            subprocess.run(sudo + ["cp", "-P", src, results], capture_output=True)
            subprocess.run(sudo + ["chown", "-h", f"{os.getuid()}:{os.getgid()}",
                                   os.path.join(results, name)], capture_output=True)
        elif os.path.exists(src):
            shutil.copy(src, results)
    orders = os.path.join(results, "orders.csv")
    status_path = os.path.join(results, "status.json")
    status = {"ok": False, "error": "crashed"}
    if r.returncode in (124, 137):
        status = {"ok": False, "error": f"time limit ({time_limit}s)"}
    elif os.path.isfile(status_path) and not os.path.islink(status_path):
        try:
            with open(status_path) as f:
                raw = json.load(f)
            status = {"ok": bool(raw.get("ok")), "error": str(raw.get("error", ""))[:60],
                      "exceptions": int(raw.get("exceptions", 0)), "seconds": float(raw.get("seconds", 0)),
                      "orders": int(raw.get("orders", 0))}
        except Exception:
            status = {"ok": False, "error": "bad status file"}
    if not os.path.isfile(orders) or os.path.islink(orders):
        orders = None
    return orders, status, cleanup


def score_orders(orders_csv, meta, days):
    try:
        orders = engine.read_orders_csv(orders_csv)
    except Exception:
        return None
    out = {"public": {}, "private": {}}
    for split in out:
        out[split] = {"pnl": 0.0, "products": {p: 0.0 for p in sorted(meta["limits"])}}
    for day in days:
        split = "public" if day.day in meta["public_days"] else "private"
        res = engine.run_day(day, meta["limits"], engine.replay_decider(orders.get(day.day, {})))
        for p, v in res["pnl"].items():
            out[split]["products"][p] += v
            out[split]["pnl"] += v
    for split in out:
        out[split]["pnl"] = round(out[split]["pnl"], 1)
        out[split]["products"] = {p: round(v, 1) for p, v in out[split]["products"].items()}
    return out


# --------------------------------------------------------------------------
# leaderboard
# --------------------------------------------------------------------------
def week_status(w, now):
    if now < parse_ist(w["start"]):
        return "upcoming"
    if now <= parse_ist(w["end"]):
        return "live"
    return "final"


def build_public(cfg, state, now):
    weeks = []
    for w in cfg["weeks"]:
        status = week_status(w, now)
        ws = state["weeks"].get(str(w["week"]), {})
        rows = []
        for member, m in ws.get("members", {}).items():
            subs = m.get("submissions", [])
            ok = [s for s in subs if s.get("status", {}).get("ok") and s.get("score")]
            row = {"member": member, "submissions": len(subs),
                   "errors": subs[-1].get("status", {}).get("exceptions", 0) if subs else 0,
                   "last_submission": subs[-1]["time"] if subs else None,
                   "last_status": "ok" if subs and subs[-1] in ok else
                                  (subs[-1].get("status", {}).get("error") or "failed") if subs else None}
            if ok:
                best = ok[-1]                     # latest successful submission counts
                row["pnl"] = best["score"]["public"]["pnl"]
                row["products"] = best["score"]["public"]["products"]
                row["commit"] = best["sha"][:7]
                if status == "final":
                    row["final_pnl"] = best["score"]["private"]["pnl"]
                    row["final_products"] = best["score"]["private"]["products"]
            rows.append(row)
        bench = ws.get("benchmark", {}).get("score")
        if bench:
            row = {"member": cfg.get("benchmark_name", "Organizer benchmark"), "benchmark": True,
                   "pnl": bench["public"]["pnl"], "products": bench["public"]["products"]}
            if status == "final":
                row["final_pnl"] = bench["private"]["pnl"]
                row["final_products"] = bench["private"]["products"]
            rows.append(row)
        key = "final_pnl" if status == "final" else "pnl"
        rows.sort(key=lambda r: r.get(key, float("-inf")), reverse=True)
        weeks.append({"week": w["week"], "title": w.get("title", f"Week {w['week']}"),
                      "start": w["start"], "end": w["end"], "status": status,
                      "products": sorted(w.get("products", [])), "rows": rows})
    return {"updated": now.strftime("%Y-%m-%d %H:%M"), "repo_name": cfg["bot_repo_name"],
            "submissions_per_day": cfg["submissions_per_day"], "weeks": weeks}


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--local-bots", help="test mode: folder with one sub-folder of .py files per member")
    ap.add_argument("--now", help='pretend time in IST, "YYYY-MM-DD HH:MM"')
    ap.add_argument("--no-sandbox", action="store_true")
    args = ap.parse_args()

    if not os.environ.get("LEAGUE_KEY"):
        raise SystemExit("LEAGUE_KEY is not set")
    with open(CONFIG) as f:
        cfg = json.load(f)
    now = ist_now(args.now)
    today = now.strftime("%Y-%m-%d")
    tmp = tempfile.mkdtemp(prefix="league_")
    os.chmod(tmp, 0o700)
    state = load_state(tmp)

    live = [w for w in cfg["weeks"] if week_status(w, now) == "live"]
    changed = False

    if live:
        w = live[-1]
        wkey = str(w["week"])
        ws = state["weeks"].setdefault(wkey, {"members": {}})

        # 1. find submissions
        if args.local_bots:
            subs = []
            for member in sorted(os.listdir(args.local_bots)):
                d = os.path.join(args.local_bots, member)
                h = hashlib.sha1()
                for fn in sorted(os.listdir(d)):
                    with open(os.path.join(d, fn), "rb") as f:
                        h.update(fn.encode() + f.read())
                subs.append({"member": member, "repo": None, "sha": h.hexdigest(), "dir": d})
            gh = None
        else:
            token = os.environ.get("LEAGUE_PAT")
            if not token:
                raise SystemExit("LEAGUE_PAT is not set")
            gh = GitHub(token)
            accepted = gh.accept_invites(cfg["bot_repo_name"])
            if accepted:
                log(f"accepted {accepted} new invite(s)")
            subs = gh.latest_commits(cfg["bot_repo_name"])
        log(f"week {wkey}: {len(subs)} member repo(s) found")

        # benchmark (organizer's encrypted reference bot), scored once per version
        bench_enc = os.path.join(LEAGUE, "benchmark.py.enc")
        if os.path.exists(bench_enc):
            with open(bench_enc, "rb") as f:
                bench_sha = hashlib.sha1(f.read()).hexdigest()
            if ws.get("benchmark", {}).get("sha") != bench_sha:
                bdir = os.path.join(tmp, "bench_src")
                os.makedirs(bdir, exist_ok=True)
                openssl("d", bench_enc, os.path.join(bdir, "trader.py"))
                bhidden = decrypt_hidden(w["week"], tmp)
                bmeta, bdays = engine.load_round(bhidden)
                orders, status, cleanup = run_bot(bdir, bhidden, cfg["time_limit_seconds"],
                                                  sandbox=not args.no_sandbox)
                score = score_orders(orders, bmeta, bdays) if orders and status.get("ok") else None
                cleanup()
                ws["benchmark"] = {"sha": bench_sha, "score": score, "status": status}
                changed = True
                log(f"  scored benchmark: {'ok' if score else 'failed'}")

        # 2. pick new commits within the daily limit
        todo = []
        for s in subs:
            m = ws["members"].setdefault(s["member"], {"submissions": [], "per_day": {}})
            seen = {x["sha"] for x in m["submissions"]}
            if s["sha"] in seen:
                continue
            if m["per_day"].get(today, 0) >= cfg["submissions_per_day"]:
                continue
            todo.append(s)
        log(f"{len(todo)} new submission(s) to score")

        if todo:
            hidden = decrypt_hidden(w["week"], tmp)
            meta, days = engine.load_round(hidden)
            for s in todo:
                m = ws["members"][s["member"]]
                bot_dir = os.path.join(tmp, "bot_src")
                shutil.rmtree(bot_dir, ignore_errors=True)
                try:
                    if s.get("dir"):
                        os.makedirs(bot_dir)
                        for fn in os.listdir(s["dir"]):
                            if fn.endswith(".py") and fn not in OFFICIAL_NAMES:
                                shutil.copy(os.path.join(s["dir"], fn), bot_dir)
                        names = os.listdir(bot_dir)
                    else:
                        names = gh.fetch_py_files(s["repo"], s["sha"], bot_dir)
                except Exception as e:
                    names, status = [], {"ok": False, "error": f"download failed ({type(e).__name__})"}
                entry = {"sha": s["sha"], "time": now.strftime("%Y-%m-%d %H:%M")}
                if "trader.py" not in names:
                    entry["status"] = {"ok": False, "error": "no trader.py in repo root"}
                else:
                    orders, status, cleanup = run_bot(bot_dir, hidden, cfg["time_limit_seconds"],
                                                      sandbox=not args.no_sandbox)
                    score = score_orders(orders, meta, days) if orders and status.get("ok") else None
                    cleanup()
                    if status.get("ok") and score is None:
                        status = {"ok": False, "error": "unreadable orders"}
                    entry["status"] = status
                    entry["score"] = score
                m["submissions"].append(entry)
                m["per_day"][today] = m["per_day"].get(today, 0) + 1
                changed = True
                # Public log: never print scores here, the repo is public.
                log(f"  scored {s['member']} @ {s['sha'][:7]}: {'ok' if entry['status'].get('ok') else 'failed'}")

    public = build_public(cfg, state, now)
    old = None
    if os.path.exists(PUBLIC):
        with open(PUBLIC) as f:
            old = json.load(f)
    # Only touch the files when something visible changed (fewer commits).
    strip = lambda d: {k: v for k, v in (d or {}).items() if k != "updated"}  # noqa: E731
    if changed or strip(old) != strip(public):
        os.makedirs(os.path.dirname(PUBLIC), exist_ok=True)
        with open(PUBLIC, "w") as f:
            json.dump(public, f, indent=1)
        if changed:
            save_state(state, tmp)
        log("leaderboard updated")
    else:
        log("nothing new")
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
