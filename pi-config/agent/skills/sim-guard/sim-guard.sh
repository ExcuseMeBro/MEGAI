#!/bin/bash
# sim-guard: keep AI coding agents from overloading the Mac with iOS simulators.
# Adapted for MEGAI from https://github.com/annayal-consumerxai/sim-guard @5d706a4 (MIT, An Nayal).
# Changes: init creates dedicated sims and records their UDIDs (never adopts a sim by name); a kernel
# lock (flock, released when the holder dies) makes the cap and pool pick atomic across agents; each
# acquisition gets a lease token that release must present; unreadable telemetry blocks instead of
# allowing a boot; cleanup failures keep the lease; release refuses sims outside the pool.
#
#   sim-guard init [N]               create N dedicated pool sims on the newest iOS runtime and slim them (default: SIM_CAP)
#   sim-guard audit                  booted sims: RAM, CPU, slim or not, pool lease or orphan
#   sim-guard preflight              audit, then exit 1 if at the cap, memory is low, or state can't be read
#   sim-guard acquire                boot a free pool sim and print "ACQUIRED <udid> <lease-token>"
#   sim-guard release <udid> <lease-token> [--keep-apps]
#                                    remove user apps, reset keychain, shut down, drop the lease
#   sim-guard release <udid> --recover
#                                    clear a stale lease (holder gone); still cleans the sim
#   sim-guard run [--project DIR] [--keep-apps] -- CMD [ARGS]
#                                    acquire, run CMD ({udid} in ARGS and $SIM_UDID name the sim), always release
#   sim-guard slim <udid>|booted [--project DIR]...
#                                    slim a sim of your own in place: no reboot, apps keep running, nothing is wiped
#   sim-guard unslim <udid>          turn every service back on
#   sim-guard profile [DIR...]       print the simslim profile chosen for a project (several: the union)
#
# Profile: <project>/.simslim.json if present, else the services the project's packages, entitlements and
# Info.plist need. Outside an app project (or with SIMSLIM_EXCEPT set): --except "store,web".
# acquire also takes --project DIR; the default is the app project around the current folder.
#
# Settings (env vars):
#   SIM_CAP           max booted sims machine-wide (default 2)
#   MIN_FREE_PCT      refuse to boot below this % of free memory (default 25)
#   MAX_SWAP_PCT      refuse to boot above this % of used swap (default 80)
#   SIMSLIM_EXCEPT    simslim categories to keep on (default "store,web": StoreKit, push, universal links)
#   SIM_GUARD_HOME    state folder (default ~/.config/sim-guard): pool file, leases, lock file
#   SIM_GUARD_OWNER   label written to the lease (default: parent command + PID)
#   SIM_GUARD_LOCK_WAIT  seconds to wait for the lock (default 900: a slim boot can take minutes)

set -u
set -o pipefail
CAP="${SIM_CAP:-2}"
MIN_FREE="${MIN_FREE_PCT:-25}"
MAX_SWAP="${MAX_SWAP_PCT:-80}"
EXCEPT="${SIMSLIM_EXCEPT:-store,web}"
HOME_DIR="${SIM_GUARD_HOME:-$HOME/.config/sim-guard}"
CONFIG="$HOME_DIR/pool"
LEASES="$HOME_DIR/leases"
LOCKFILE="$HOME_DIR/lock"
LOCK_WAIT="${SIM_GUARD_LOCK_WAIT:-900}"
PREFIX="sim-guard-"
UDID_RE='^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$'
TOKEN_RE='^[0-9a-f]{32}$'

need() { command -v "$1" >/dev/null || { echo "missing: $1 ($2)"; exit 2; }; }
need xcrun "install Xcode"
need simslim "brew install mobai-app/tap/simslim"
need python3 "xcode-select --install"
case "$CAP" in ''|*[!0-9]*) echo "SIM_CAP must be a number"; exit 2 ;; esac
case "$MIN_FREE" in ''|*[!0-9]*) echo "MIN_FREE_PCT must be a number"; exit 2 ;; esac
case "$MAX_SWAP" in ''|*[!0-9]*) echo "MAX_SWAP_PCT must be a number"; exit 2 ;; esac
case "$LOCK_WAIT" in ''|*[!0-9]*) echo "SIM_GUARD_LOCK_WAIT must be a number"; exit 2 ;; esac
mkdir -p "$HOME_DIR" "$LEASES" && chmod 700 "$HOME_DIR" 2>/dev/null

# --- lock: re-exec under an exclusive flock on a file that is never deleted. The kernel drops it when
# this process dies, so there is no stale-lock cleanup to race on. fd 9 holds it; child tools get 9 closed.
CMD="${1:-audit}"
case "$CMD" in init|acquire|release|slim|unslim)
  if [ -z "${SIM_GUARD_LOCKED:-}" ]; then
    exec python3 -c '
import fcntl, os, sys, time
path, wait = sys.argv[1], int(sys.argv[2])
fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
start = time.time()
while True:
    try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB); break
    except BlockingIOError:
        if time.time() - start >= wait:
            print(f"BLOCKED: another sim-guard operation has held the lock for {wait}s."); sys.exit(1)
        time.sleep(0.5)
os.dup2(fd, 9); os.set_inheritable(9, True)
os.environ["SIM_GUARD_LOCKED"] = "1"
os.execv("/bin/bash", ["/bin/bash"] + sys.argv[3:])' "$LOCKFILE" "$LOCK_WAIT" "$0" "$@"
  fi ;;
esac
xcrun() { command xcrun "$@" 9>&-; }
simslim() { command simslim "$@" 9>&-; }

# Pool: "UDID # name runtime" per line, written only by init for sims it created.
pool_udids() { [ -f "$CONFIG" ] && sed -e 's/#.*//' -e 's/[[:space:]]//g' "$CONFIG" | grep -E "$UDID_RE" || true; }
in_pool() { pool_udids | grep -qx "$1"; }
valid_udid() { [[ "$1" =~ $UDID_RE ]]; }

# Free memory % or empty on failure; callers treat empty as "unknown".
free_pct() { memory_pressure 2>/dev/null | awk -F': ' '/free percentage/{gsub("%","",$2); print $2}' | grep -E '^[0-9]+$' || true; }

# Used swap %, 0 when the Mac has no swap, empty on failure (callers treat empty as "unknown").
swap_pct() {
  sysctl -n vm.swapusage 2>/dev/null | python3 -c '
import re,sys
m=dict(re.findall(r"(total|used) = ([0-9.]+)M", sys.stdin.read()))
if len(m)==2:
    t,u=float(m["total"]),float(m["used"]); print(int(u*100/t) if t else 0)' 2>/dev/null || true
}

# Every usable UDID simctl knows; exit status 1 when it can't be read.
all_udids() {
  local json; json="$(xcrun simctl list devices --json)" || return 1
  JSON="$json" python3 -c '
import json,os,sys
try: devs = json.loads(os.environ["JSON"])["devices"]
except Exception: sys.exit(1)
for v in devs.values():
    for d in v:
        if d.get("isAvailable"): print(d["udid"])'
}

# Print the simslim profile file for the given project folders (default: current folder), keeping what any
# of them needs. Prints nothing when there is no app project or SIMSLIM_EXCEPT is set: the caller then uses
# --except "$EXCEPT".
project_profile() {
  [ -n "${SIMSLIM_EXCEPT:-}" ] && return 0
  local features managed
  features="$(simslim doctor --list --json)" && managed="$(simslim profiles --json)" || { echo "Can't read simslim services." >&2; return 1; }
  [ $# -gt 0 ] || set -- "$PWD"
  FEATURES="$features" MANAGED="$managed" OUT_DIR="$HOME_DIR/profiles" python3 - "$@" <<'PY'
import hashlib, json, os, plistlib, re, sys
for a in sys.argv[1:]:
    if not os.path.isdir(a): sys.exit(f"Not a folder: {a}")
starts = [os.path.realpath(a) for a in sys.argv[1:]]

def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f: return f.read(1_000_000)
    except OSError: return ""

def pubspec(path):
    out, on = set(), False
    for line in read(path).splitlines():
        m = re.match(r"  ([A-Za-z0-9_]+):", line)
        if re.match(r"\S", line): on = line.split("#")[0].strip() in ("dependencies:", "dependency_overrides:")
        elif on and m: out.add(m[1])
    return out

def npm(path):
    try: d = json.loads(read(path))
    except ValueError: return set()
    deps = d.get("dependencies") if isinstance(d, dict) else None
    return set(deps) if isinstance(deps, dict) else set()

def app_root(d):
    while True:
        names = set(os.listdir(d))
        if names & {".simslim.json", "pubspec.yaml", "Podfile"} or any(n.endswith((".xcodeproj", ".xcworkspace")) for n in names): return d
        if "package.json" in names and npm(os.path.join(d, "package.json")) & {"expo", "react-native"}: return d
        up = os.path.dirname(d)
        if ".git" in names or up == d or d == os.path.realpath(os.path.expanduser("~")): return None
        d = up

def project_root(start):
    root = app_root(start)
    if root and os.path.basename(root) == "ios" and any(os.path.exists(os.path.join(root, "..", n)) for n in ("pubspec.yaml", "package.json")):
        root = os.path.dirname(root)
    return root

roots = []
for start in starts:
    root = project_root(start)
    if root is None and len(starts) > 1: sys.exit(f"No app project in {start}")
    if root and root not in roots: roots.append(root)
if not roots: sys.exit(0)
own = [p for p in (os.path.join(r, ".simslim.json") for r in roots) if os.path.isfile(p)]
if own and len(roots) == 1: print(own[0]); sys.exit(0)
fixed_except, fixed_keep = set(), set()
for p in own:
    try: d = json.loads(read(p)); fixed_except |= set(d.get("except") or []); fixed_keep |= set(d.get("keep") or [])
    except (ValueError, AttributeError, TypeError): sys.exit(f"Invalid simslim profile: {p}")

pkgs, keys = set(), set()
skip = {"Pods", "build", "node_modules", "macos", "android", "web", "windows", "linux", "DerivedData", "vendor"}
def collect(v):
    if isinstance(v, dict):
        for k, x in v.items(): keys.add(str(k)); collect(x)
for root in roots:
    if os.path.join(root, ".simslim.json") in own: continue
    pkgs |= pubspec(os.path.join(root, "pubspec.yaml")) | npm(os.path.join(root, "package.json"))
    for d, dirs, files in os.walk(root):
        depth = 0 if d == root else os.path.relpath(d, root).count(os.sep) + 1
        dirs[:] = [] if depth >= 4 else [x for x in dirs if x not in skip and not x.startswith(".") and not x.endswith((".xcassets", ".framework"))]
        for f in files:
            path = os.path.join(d, f)
            if f.endswith(".entitlements") or f.endswith("Info.plist"):
                try:
                    with open(path, "rb") as fh: collect(plistlib.load(fh))
                except Exception: print(f"warning: can't parse {path}; its needs are not detected", file=sys.stderr)
            elif f == "app.json":
                try: collect(json.loads(read(path)))
                except ValueError: pass
            elif f == "Podfile": pkgs |= set(re.findall(r"""^\s*pod\s+['"]([^'"]+)""", read(path), re.M))
            elif f.endswith(".swift"):
                pkgs |= {"import " + m for m in re.findall(r"^\s*import\s+([A-Za-z]+)\s*$", read(path), re.M)}

# need -> (package pattern, entitlement / Info.plist key pattern)
NEEDS = {
  "push": (r"firebase_messaging|.*/messaging|Firebase/?Messaging|.*onesignal.*|expo-notifications|.*push[-_]notification.*|import UserNotifications", r"aps-environment"),
  "universal-links": (r"app_links|uni_links|firebase_dynamic_links", r"com\.apple\.developer\.associated-domains|associatedDomains"),
  "storekit": (r"in_app_purchase.*|purchases.flutter|.*react-native-(iap|purchases).*|expo-iap|import StoreKit|RevenueCat", r"com\.apple\.developer\.in-app-payments"),
  "wallet": (r"pay|.*add_to_wallet.*|import PassKit", r"com\.apple\.developer\.(pass-type-identifiers|in-app-payments)"),
  "contacts": (r".*contacts.*|import Contacts(UI)?", r"NSContactsUsageDescription"),
  "calendar": (r"device_calendar|add_2_calendar|expo-calendar|import EventKit(UI)?", r"NSCalendars.*UsageDescription"),
  "reminders": (r"(?!)", r"NSReminders.*UsageDescription"),
  "health": (r"health|.*healthkit.*|.*react-native-health.*|import HealthKit", r"com\.apple\.developer\.healthkit.*|NSHealth.*UsageDescription"),
  "homekit": (r"import HomeKit", r"com\.apple\.developer\.homekit|NSHomeKitUsageDescription"),
  "siri": (r"speech_to_text|.*speech-recognition.*|@react-native-voice/voice|import (Speech|Intents|AppIntents)", r"NSSpeechRecognitionUsageDescription|NSSiriUsageDescription|com\.apple\.developer\.siri"),
  "icloud": (r"icloud_.*|cloud_kit|import CloudKit", r"com\.apple\.developer\.(icloud-.*|ubiquity-.*)|NSUbiquitousContainers"),
  "keychain-sync": (r"sign_in_with_apple|expo-apple-authentication", r"com\.apple\.developer\.(icloud-.*|applesignin)|usesAppleSignIn"),
  "files-recents": (r"file_picker|file_selector|expo-document-picker|.*react-native-document-picker.*", r"UISupportsDocumentBrowser"),
  "spotlight": (r".*core_?spotlight.*|import CoreSpotlight", r"(?!)"),
  "widgets": (r"home_widget|live_activities|import (WidgetKit|ActivityKit)", r"NSSupportsLiveActivities"),
  "maps": (r"apple_maps_flutter|react-native-maps|expo-maps|import MapKit", r"com\.apple\.developer\.maps"),
  "weather": (r"import WeatherKit", r"com\.apple\.developer\.weatherkit"),
  "game-center": (r"games_services|import GameKit", r"com\.apple\.developer\.game-center"),
  "app-clips": (r"(?!)", r"com\.apple\.developer\.(parent-application-identifiers|on-demand-install-capable)"),
  "screen-time": (r"import FamilyControls", r"com\.apple\.developer\.family-controls"),
}
# Pickers and speech output break without their whole category, not one daemon.
CATEGORIES = {
  "photos": (r"image_picker|photo_manager|.*image-picker|expo-media-library|.*camera-roll|.*assets_picker|import Photos(UI)?", r"NSPhotoLibrary.*UsageDescription"),
  "siri": (r"flutter_tts|expo-speech", r"(?!)"),
}
def hit(rule): return any(re.fullmatch(rule[0], p) for p in pkgs) or any(re.fullmatch(rule[1], k) for k in keys)
labels = {f["id"]: f["labels"] for f in json.loads(os.environ["FEATURES"])}
cats = {c["id"]: set(c["labels"]) for c in json.loads(os.environ["MANAGED"])}
managed = set().union(*cats.values())
found = sorted(n for n in NEEDS if hit(NEEDS[n]))
exc = sorted({c for c in CATEGORIES if c in cats and hit(CATEGORIES[c])} | fixed_except)
if set(exc) - set(cats): sys.exit("Unknown simslim category: " + ", ".join(sorted(set(exc) - set(cats))))
keep = fixed_keep | {l for n in found for l in labels.get(n, [])} & managed
if "maps" in found: keep |= {"com.apple.MapKit.SnapshotService"} & managed
keep -= set().union(*(cats[c] for c in exc))
text = json.dumps({"name": "sim-guard-auto", "description": ", ".join(roots) + ": " + (", ".join(found + exc) or "no extra services"),
                   "except": exc, "keep": sorted(keep)}, indent=2) + "\n"
os.makedirs(os.environ["OUT_DIR"], mode=0o700, exist_ok=True)
out = os.path.join(os.environ["OUT_DIR"], hashlib.sha256("\n".join(roots).encode()).hexdigest()[:16] + ".json")
tmp = f"{out}.{os.getpid()}"
with open(tmp, "w") as f: f.write(text)
os.replace(tmp, out)
print(out)
PY
}

# Set PROFILE to the simslim profile arguments for the given project folders.
PROFILE=(--except "$EXCEPT")
load_profile() {
  local file; file="$(project_profile "$@")" || return 1
  PROFILE=(--except "$EXCEPT")
  [ -n "$file" ] && PROFILE=(--profile "$file")
  return 0
}

# Booted UDIDs; exit status 1 when simctl or its JSON can't be read.
booted_udids() {
  local json; json="$(xcrun simctl list devices booted --json)" || return 1
  JSON="$json" python3 -c '
import json,os,sys
try: devs = json.loads(os.environ["JSON"])["devices"]
except Exception: sys.exit(1)
for v in devs.values():
    for d in v:
        if d.get("state")=="Booted": print(d["udid"])'
}

owner_label() { echo "${SIM_GUARD_OWNER:-$(basename "$(ps -o comm= -p "$PPID" 2>/dev/null)" 2>/dev/null || echo agent)[$PPID]}"; }
lease_token() { sed -n 's/^token=//p' "$LEASES/$1" 2>/dev/null; }

init_pool() {
  local n="${1:-$CAP}"
  case "$n" in ''|*[!0-9]*|0) echo "usage: sim-guard init [N>0]"; return 2 ;; esac
  local plan
  plan="$(xcrun simctl list runtimes --json | python3 -c '
import json,re,sys
rts=[r for r in json.load(sys.stdin)["runtimes"] if r.get("platform")=="iOS" and r.get("isAvailable")]
if not rts: sys.exit("no iOS runtime installed")
def ver(r): return tuple(int(x) for x in re.findall(r"\d+", r.get("version","0")))
rt=max(rts,key=ver)
phones=[d["identifier"] for d in rt.get("supportedDeviceTypes",[]) if d.get("productFamily")=="iPhone"]
if not phones: sys.exit("no iPhone device type for " + rt["identifier"])
def rank(t):
    m=re.search(r"iPhone-(\d+)",t); base=t.rsplit(".",1)[-1]
    return (int(m.group(1)) if m else 0, base.endswith("-Pro"), not base.endswith("-Max"))
print(rt["identifier"], max(phones,key=rank))')" || return 1
  local runtime devtype; runtime="${plan%% *}"; devtype="${plan#* }"
  # Reuse only UDIDs this guard recorded earlier that still exist on this runtime. A leased sim is in use:
  # it always stays in the pool and is never re-slimmed, because that reboots it.
  local alive known; known="$(all_udids)" || return 1
  alive="$(xcrun simctl list devices --json | RT="$runtime" python3 -c '
import json,os,sys
for d in json.load(sys.stdin)["devices"].get(os.environ["RT"],[]):
    if d.get("isAvailable"): print(d["udid"])')" || return 1
  local tmp="$CONFIG.tmp.$$" i=1 u failed=0 kept=""
  echo "# sim-guard pool: sims created by sim-guard init. Never add a sim you use by hand." > "$tmp"
  for u in $(pool_udids); do
    if [ -f "${LEASES:?}/${u:?}" ] && printf '%s\n' "$known" | grep -qx "$u"; then :
    elif [ "$i" -gt "$n" ] || ! printf '%s\n' "$alive" | grep -qx "$u"; then continue; fi
    kept="$kept $u"; echo "$u # ${PREFIX}${i} ${runtime##*.}" >> "$tmp"; echo "Reusing pool sim $u"; i=$((i + 1))
  done
  while [ "$i" -le "$n" ]; do
    u="$(xcrun simctl create "${PREFIX}${i}" "$devtype" "$runtime")" && valid_udid "$u" || { echo "Could not create ${PREFIX}${i}"; rm -f "$tmp"; return 1; }
    echo "Created ${PREFIX}${i} $u (${devtype##*.}, ${runtime##*.})"
    echo "$u # ${PREFIX}${i} ${runtime##*.}" >> "$tmp"; i=$((i + 1))
  done
  mv "$tmp" "$CONFIG"
  local lease; known="$(all_udids)" || return 1
  for lease in "${LEASES:?}"/*; do
    [ -f "$lease" ] || continue
    printf '%s\n' "$known" | grep -qx "$(basename "$lease")" || { echo "Dropping the lease of deleted sim $(basename "$lease")"; rm -f "${lease:?}"; }
  done
  echo "Pool written to $CONFIG"
  for u in $(pool_udids); do
    [ -f "${LEASES:?}/${u:?}" ] && { echo "In use, left as it is: $u"; continue; }
    echo "Slimming $u (keeps: $EXCEPT)..."
    simslim on "$u" --except "$EXCEPT" --preserve-boot-state >/dev/null || { echo "FAILED to slim $u: it stays in the pool and acquire re-applies the profile."; failed=1; }
  done
  [ "$failed" -eq 0 ] || return 1
}

audit() {
  local snap; snap="$(simslim top --json 2>/dev/null)"
  SNAP="$snap" POOL_LIST="$(pool_udids)" LEASES="$LEASES" CAP="$CAP" python3 - <<'PY'
import json, os, subprocess
pool = set(os.environ["POOL_LIST"].split())
cap = int(os.environ["CAP"])
def lease(u):
    try:
        lines = open(os.path.join(os.environ["LEASES"], u)).read().split("\n")
        return " ".join(l for l in lines if l and not l.startswith("token="))
    except OSError: return ""
try: sims = json.loads(os.environ["SNAP"] or "{}").get("sims") or []  # simslim prints null when none are booted
except Exception: sims = []
sims = [s for s in sims if s.get("state") == "Booted"]
total = sum(s.get("memory", {}).get("bytes", 0) for s in sims)
print(f"Booted simulators: {len(sims)} (cap {cap}), total RAM {total/1e9:.2f} GB")
if not pool: print("No pool yet. Run: sim-guard init")
orphans, heavy = [], False
for s in sims:
    mem = s.get("memory", {})
    dis, tot = s.get("managedDisabled", 0), s.get("managedTotal", 0) or 1
    slim = f"slim {dis}/{tot}" if dis / tot > 0.5 else f"NOT slim {dis}/{tot}"
    heavy = heavy or (dis / tot > 0.5 and mem.get("bytes", 0) > 1.5e9)
    if s["udid"] in pool: owner = "pool, lease: " + (lease(s["udid"]) or "none")
    else: owner = "orphan"; orphans.append(s)
    print(f"  {s['udid']}  {s['name']:<20} {s.get('platform','')} {s.get('osVersion',''):<5} "
          f"{mem.get('bytes',0)/1e9:5.2f} GB  {mem.get('processes',0):>3} procs  cpu {mem.get('cpu',0):.1f}%  {slim}  [{owner}]")
for u in sorted(pool):
    l = lease(u)
    if l and u not in {s["udid"] for s in sims}: print(f"  {u}  leased but not booted: {l}")
ps = subprocess.run(["ps","-axo","comm="], capture_output=True, text=True).stdout.lower()
hints = [n for n in ("xcodebuild","simulator","codex","claude","pi-bolt") if n in ps]
print("Agent/sim tooling running:", ", ".join(hints) or "none")
if orphans:
    print("Orphans (not in the pool; may be a sim the user or another tool is using). Ask before shutting down:")
    for s in orphans:
        print(f"  simslim shutdown {s['udid']}")
        if s.get("managedDisabled", 0) * 2 < (s.get("managedTotal", 0) or 1): print(f"  sim-guard slim {s['udid']}   # keeps it open")
if heavy: print("Note: a slim sim over 1.5 GB is expected on macOS 27.2.x (simslim issue #73): each process holds its own copy of the shared cache.")
if len(sims) > cap: print(f"OVER CAP by {len(sims)-cap}.")
PY
  echo "Mac memory free: $(free_pct)% (floor ${MIN_FREE}%), swap used: $(swap_pct)% (limit ${MAX_SWAP}%)"
}

# Capacity from one validated snapshot; unknown state blocks.
check_capacity() {
  local booted n free swap
  booted="$(booted_udids)" || { echo "BLOCKED: can't read booted simulators (simctl failed)."; return 1; }
  n=$(printf '%s\n' "$booted" | grep -c . | tr -d ' ')
  free=$(free_pct)
  [ -z "$free" ] && { echo "BLOCKED: can't read free memory (memory_pressure)."; return 1; }
  swap=$(swap_pct)
  [ -z "$swap" ] && { echo "BLOCKED: can't read swap usage (sysctl)."; return 1; }
  if [ "$n" -ge "$CAP" ]; then
    echo "BLOCKED: $n sims booted, cap is $CAP. Reuse a pool sim you hold, wait, or ask about an orphan."
    return 1
  fi
  if [ "$free" -lt "$MIN_FREE" ]; then
    echo "BLOCKED: only ${free}% memory free. Close something before booting a sim."
    return 1
  fi
  if [ "$swap" -gt "$MAX_SWAP" ]; then
    echo "BLOCKED: ${swap}% of swap is used (limit ${MAX_SWAP}%). Close or slim something before booting a sim."
    return 1
  fi
  BOOTED="$booted"
  echo "OK to boot one more sim."
}

preflight() { audit; check_capacity; }

acquire() {
  local project=""
  if [ "${1:-}" = "--project" ] && [ $# -eq 2 ]; then project="$2"; elif [ $# -ne 0 ]; then echo "usage: sim-guard acquire [--project DIR]"; return 2; fi
  local known u token missing=0
  known="$(all_udids)" || { echo "BLOCKED: can't read booted simulators (simctl failed)."; return 1; }
  [ -z "$(pool_udids)" ] && missing=1
  for u in $(pool_udids); do printf '%s\n' "$known" | grep -qx "$u" || missing=1; done
  load_profile ${project:+"$project"} || return 1
  if [ "$missing" -eq 1 ]; then
    # init boots new sims to slim them, so it needs the same headroom as acquire.
    check_capacity || return 1
    echo "Pool sims are missing; recreating the pool..."
    u="$(pool_udids | grep -c .)"; [ "$u" -lt "$CAP" ] && u="$CAP"
    [ "$u" -gt 0 ] || u=1
    init_pool "$u" || return 1
  fi
  audit
  BOOTED=""
  check_capacity || return 1
  for u in $(pool_udids); do
    printf '%s\n' "$BOOTED" | grep -qx "$u" && continue
    [ -f "${LEASES:?}/${u:?}" ] && continue   # leased (maybe crashed): needs release --recover, never silent reuse
    token="$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
    printf 'token=%s\nowner=%s\nsince=%s\n' "$token" "$(owner_label)" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "${LEASES:?}/${u:?}"
    echo "Booting pool sim $u (slim, ${PROFILE[*]})..."
    # On a shut-down sim this writes the project's profile and boots once, already slim.
    if ! simslim on "$u" "${PROFILE[@]}" >/dev/null || ! simslim verify "$u" "${PROFILE[@]}" >/dev/null; then
      simslim shutdown "$u" >/dev/null && rm -f "${LEASES:?}/${u:?}" || echo "Shutdown failed: lease kept for recovery."
      echo "Boot failed for $u: could not boot it slim."; return 1
    fi
    simslim measure "$u"
    echo "ACQUIRED $u $token"
    return 0
  done
  echo "BLOCKED: every pool sim is booted or leased. Reuse one you hold, wait, or run audit."
  return 1
}

# Slim a sim outside the pool in place. Booted: no reboot and no app is closed. Shut down: stays shut down.
slim_one() {
  local u="$1" booted="$2" state off
  if printf '%s\n' "$booted" | grep -qx "$u"; then
    echo "Before: $(simslim measure "$u")"
    simslim on "$u" --no-reboot "${PROFILE[@]}" || { echo "Could not slim $u. Undo: sim-guard unslim $u"; return 1; }
    # A live slim only turns services off; start the ones this project needs that were already off.
    # verify exits 1 on drift, so read its JSON and let the parser decide whether it is usable.
    state="$(simslim verify "$u" "${PROFILE[@]}" --json 2>/dev/null)"
    off="$(STATE="$state" python3 -c '
import json,os,re
for l in json.loads(os.environ["STATE"]).get("extra") or []:
    if re.fullmatch(r"com\.apple\.[A-Za-z0-9._-]+", l): print(l)' 2>/dev/null)" || { echo "Can't read the slim state of $u."; return 1; }
    if [ -n "$off" ]; then simslim enable "$u" $off || { echo "Could not start services the project needs."; return 1; }; fi
    simslim verify "$u" "${PROFILE[@]}" || return 1
    echo "After:  $(simslim measure "$u")"
  else
    simslim on "$u" --preserve-boot-state "${PROFILE[@]}" || { echo "Could not slim $u."; return 1; }
  fi
  echo "SLIM $u (undo: sim-guard unslim $u)"
}

slim() {
  local usage="usage: sim-guard slim <udid>|booted [--project DIR]..." target="${1:-}" known booted targets u failed=0
  local projects; projects=()
  [ $# -ge 1 ] || { echo "$usage"; return 2; }
  shift
  while [ $# -gt 0 ]; do
    [ "$1" = "--project" ] && [ -n "${2:-}" ] || { echo "$usage"; return 2; }
    projects+=("$2"); shift 2
  done
  known="$(all_udids)" && booted="$(booted_udids)" || { echo "Can't read simulator state; nothing changed."; return 1; }
  if [ "$target" = booted ]; then
    targets="$(for u in $booted; do in_pool "$u" || echo "$u"; done)"
    [ -n "$targets" ] || { echo "No booted simulators outside the pool."; return 0; }
  else
    valid_udid "$target" || { echo "$usage"; return 2; }
    in_pool "$target" && { echo "REFUSED: $target is a pool sim; acquire slims it."; return 2; }
    printf '%s\n' "$known" | grep -qx "$target" || { echo "No such simulator: $target"; return 2; }
    targets="$target"
  fi
  load_profile ${projects[@]+"${projects[@]}"} || return 1
  echo "Profile: ${PROFILE[*]}"
  for u in $targets; do slim_one "$u" "$booted" || failed=1; done
  return "$failed"
}

unslim() {
  local u="${1:-}" booted ids
  [ $# -eq 1 ] && valid_udid "$u" || { echo "usage: sim-guard unslim <udid>"; return 2; }
  in_pool "$u" && { echo "REFUSED: $u is a pool sim; pool sims stay slim."; return 2; }
  booted="$(booted_udids)" || { echo "Can't read simulator state; nothing changed."; return 1; }
  if printf '%s\n' "$booted" | grep -qx "$u"; then
    ids="$(simslim profiles --json | python3 -c 'import json,sys; print(",".join(c["id"] for c in json.load(sys.stdin)))')" && [ -n "$ids" ] || { echo "Can't read simslim services."; return 1; }
    simslim enable "$u" "$ids" || { echo "Could not turn services back on live. With a reboot: simslim off $u"; return 1; }
  else
    simslim off "$u" --preserve-boot-state || return 1
  fi
  echo "STOCK $u"
}

# acquire -> CMD -> release. The sim is released when CMD ends, fails or is interrupted; CMD's exit code is kept.
run_cmd() {
  exec python3 -c '
import os, re, signal, subprocess, sys
script, args = sys.argv[1], sys.argv[2:]
project, keep = [], []
while args and args[0] != "--":
    a = args.pop(0)
    if a == "--keep-apps": keep = [a]
    elif a == "--project" and args and args[0] != "--": project = [a, args.pop(0)]
    else: args = []
if len(args) < 2: print("usage: sim-guard run [--project DIR] [--keep-apps] -- CMD [ARGS]"); sys.exit(2)
cmd, child, pending = args[1:], None, []
def on_signal(sig, _):
    pending.append(sig)
    # Ctrl-C already reaches a child on the same terminal; other signals come only to us.
    if child and child.poll() is None and not (sig == signal.SIGINT and sys.stdin.isatty()): child.send_signal(sig)
for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP): signal.signal(s, on_signal)
env = dict(os.environ, SIM_GUARD_OWNER=os.environ.get("SIM_GUARD_OWNER") or f"run[{os.getpid()}]")
env.pop("SIM_GUARD_LOCKED", None)
# Own session: a Ctrl-C must not cut acquire or release in half.
def guard(*a, **k): return subprocess.run(["/bin/bash", script, *a], env=env, stdin=subprocess.DEVNULL, start_new_session=True, **k)
r = guard("acquire", *project, stdout=subprocess.PIPE, text=True)
sys.stdout.write(r.stdout); sys.stdout.flush()
m = re.search(r"^ACQUIRED (\S+) ([0-9a-f]{32})$", r.stdout, re.M)
if r.returncode or not m: sys.exit(r.returncode or 1)
udid, token = m.groups()
code = 130
try:
    if not pending:
        try:
            child = subprocess.Popen([a.replace("{udid}", udid) for a in cmd], env=dict(os.environ, SIM_UDID=udid))
            if pending: child.send_signal(pending[-1])
            code = child.wait()
        except OSError as e: print(f"Cannot run {cmd[0]}: {e}", file=sys.stderr); code = 127
finally:
    rel = guard("release", udid, token, *keep)
if rel.returncode: print(f"Release failed; the lease is kept. Clean up with: sim-guard release {udid} --recover", file=sys.stderr)
sys.exit(128 - code if code < 0 else code or (1 if rel.returncode else 0))
' "$0" "$@"
}

release() {
  local u="${1:-}" proof="${2:-}" keep="${3:-}"
  local usage="usage: sim-guard release <udid> <lease-token> [--keep-apps] | sim-guard release <udid> --recover"
  [ $# -ge 2 ] && [ $# -le 3 ] || { echo "$usage"; return 2; }
  valid_udid "$u" || { echo "Not a simulator UDID."; return 2; }
  in_pool "$u" || { echo "REFUSED: $u is not a sim-guard pool sim. sim-guard never wipes other simulators."; return 2; }
  [ -n "$keep" ] && [ "$keep" != "--keep-apps" ] && { echo "$usage"; return 2; }
  if [ "$proof" = "--recover" ]; then
    [ -n "$keep" ] && { echo "$usage"; return 2; }
    echo "Recovering $u (stale lease: $(sed -n 's/^owner=//p' "${LEASES:?}/${u:?}" 2>/dev/null || echo none))."
  else
    [[ "$proof" =~ $TOKEN_RE ]] || { echo "$usage"; return 2; }
    [ "$(lease_token "$u")" = "$proof" ] || { echo "REFUSED: lease token does not match the current lease of $u (released already or held by another agent)."; return 2; }
  fi
  local booted; booted="$(booted_udids)" || { echo "Can't read simulator state; lease kept."; return 1; }
  if [ "$keep" != "--keep-apps" ]; then
    if ! printf '%s\n' "$booted" | grep -qx "$u"; then
      simslim boot "$u" >/dev/null || { echo "Can't boot $u to clean it; lease kept."; return 1; }
    fi
    local apps
    apps="$(xcrun simctl listapps "$u" | plutil -convert json -o - - | python3 -c '
import json,sys
for bid,a in json.load(sys.stdin).items():
    if a.get("ApplicationType")=="User": print(bid)')" || { echo "Can't list apps on $u; lease kept."; return 1; }
    local bid
    for bid in $apps; do
      echo "uninstall $bid"; xcrun simctl uninstall "$u" "$bid" || { echo "Uninstall failed; lease kept."; return 1; }
    done
    xcrun simctl keychain "$u" reset || { echo "Keychain reset failed; lease kept."; return 1; }
    echo "keychain reset"
  fi
  booted="$(booted_udids)" || { echo "Can't read simulator state; lease kept."; return 1; }
  if printf '%s\n' "$booted" | grep -qx "$u"; then simslim shutdown "$u" >/dev/null || { echo "Shutdown failed; lease kept."; return 1; }; fi
  rm -f "${LEASES:?}/${u:?}"
  echo "RELEASED $u"
}

case "$CMD" in
  init) shift; init_pool "$@" ;;
  audit) audit ;;
  preflight) preflight ;;
  acquire) shift; acquire "$@" ;;
  run) shift; run_cmd "$@" ;;
  slim) shift; slim "$@" ;;
  unslim) shift; unslim "$@" ;;
  profile)
    shift; f="$(project_profile "$@")" || exit 1
    if [ -n "$f" ]; then echo "# $f"; cat "$f"; else echo "# no app project: --except $EXCEPT"; fi ;;
  release) shift; release "$@" ;;
  *) sed -n '2,/^$/p' "$0"; exit 2 ;;
esac
