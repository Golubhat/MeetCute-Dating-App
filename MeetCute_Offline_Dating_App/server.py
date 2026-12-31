#!/usr/bin/env python3
"""Local CSV-backed runtime for the offline dating app. Python 3.10+; standard library only."""
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, quote
from pathlib import Path
import csv, json, os, secrets, hashlib, hmac, time, threading, mimetypes, base64, re

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
PHOTOS = DATA / "photos"
PHOTOS.mkdir(exist_ok=True)
LOCK = threading.RLock()
SESSIONS = {}  # In-memory sessions; restarting the runtime logs everyone out.
SESSION_TTL = 60 * 60 * 12

SCHEMAS = {
    "users.csv": ["username", "password_salt", "password_hash", "created_at", "status"],
    "profiles.csv": ["username", "display_name", "gender", "gender_other", "age", "country", "state", "city", "height_ft", "height_in", "religion", "about_me", "auto_swipe", "photo_note", "photo_filename", "photo_position_x", "photo_position_y"],
    "preferences.csv": ["username", "looking_for", "age_min", "age_max", "country", "state", "city", "height_min_total_inches", "height_max_total_inches", "religion"],
    "swipes.csv": ["from_user", "to_user", "direction", "created_at", "eligible_after"],
    "matches.csv": ["user_a", "user_b", "status", "created_at", "ended_at", "eligible_after"],
    "messages.csv": ["message_id", "from_user", "to_user", "created_at", "text"],
    "deleted_chats.csv": ["survivor_username", "deleted_username", "display_name", "deleted_at"],
    "unmatched_chats.csv": ["event_id", "viewer_username", "other_username", "unmatched_by", "unmatched_at"],
    "settings.csv": ["key", "value"],
}
DEFAULT_SETTINGS = {
    "LEFT_SWIPE_COOLDOWN_HOURS": "24",
    "UNMATCH_COOLDOWN_HOURS": "48",
}

def ensure_files():
    for filename, headers in SCHEMAS.items():
        path = DATA / filename
        if not path.exists():
            with path.open("w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(headers)
        else:
            # Safely add new columns to existing CSV files without losing user data.
            with path.open("r", newline="", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                old_headers = reader.fieldnames or []
                old_rows = list(reader)
            if any(h not in old_headers for h in headers):
                write_rows(filename, old_rows)
    rows = read_rows("settings.csv")
    present = {r.get("key") for r in rows}
    for key, value in DEFAULT_SETTINGS.items():
        if key not in present:
            append_row("settings.csv", {"key": key, "value": value})

def read_rows(filename):
    path = DATA / filename
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))

def write_rows(filename, rows):
    path = DATA / filename
    headers = SCHEMAS[filename]
    temp = path.with_suffix(".csv.tmp")
    with temp.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    os.replace(temp, path)

def append_row(filename, row):
    path = DATA / filename
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=SCHEMAS[filename], extrasaction="ignore")
        writer.writerow({k: row.get(k, "") for k in SCHEMAS[filename]})

def now_ts():
    return int(time.time())

def timestamp_value(value):
    """Parse integer or decimal Unix timestamps written by older/newer cooldown code."""
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0

def user_row(username):
    return next((r for r in read_rows("users.csv") if r["username"] == username), None)

def profile_row(username):
    return next((r for r in read_rows("profiles.csv") if r["username"] == username), None)

def pref_row(username):
    return next((r for r in read_rows("preferences.csv") if r["username"] == username), None)

def setting(key):
    return next((r["value"] for r in read_rows("settings.csv") if r["key"] == key), DEFAULT_SETTINGS.get(key, ""))

def cooldown_hours(key):
    """Read cooldowns as decimal hours; invalid values fall back to the configured default."""
    raw = setting(key)
    try:
        hours = float(raw)
        if not (0 <= hours <= 87600):
            raise ValueError
        return hours
    except (TypeError, ValueError):
        return float(DEFAULT_SETTINGS.get(key, "0"))

def save_upsert(filename, key_fields, row):
    rows = read_rows(filename)
    found = False
    for i, old in enumerate(rows):
        if all(old.get(k, "") == row.get(k, "") for k in key_fields):
            rows[i] = {**old, **row}
            found = True
            break
    if not found:
        rows.append(row)
    write_rows(filename, rows)

def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310000)
    return salt.hex(), digest.hex()

def verify_password(password, salt_hex, digest_hex):
    try:
        _, candidate = hash_password(password, bytes.fromhex(salt_hex))
        return hmac.compare_digest(candidate, digest_hex)
    except (ValueError, TypeError):
        return False

def clean_str(value, name, max_len, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        value = str(value)
    value = value.strip()
    if required and not value:
        raise ValueError(f"{name} is required.")
    if len(value) > max_len:
        raise ValueError(f"{name} must be {max_len} characters or fewer.")
    return value

def int_field(value, name, low, high):
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a whole number.")
    if n < low or n > high:
        raise ValueError(f"{name} must be between {low} and {high}.")
    return n

def total_inches(profile):
    try:
        return int(profile["height_ft"]) * 12 + int(profile["height_in"])
    except (ValueError, KeyError):
        return None

def pair(a, b):
    return tuple(sorted((a, b)))

def pair_has_pass(a, b):
    """Return True only while a Pass cooldown is active for this pair.

    A Pass is temporary, not a permanent rejection. During its cooldown both users
    are kept out of each other's Discover feeds. Once it expires, normal matching
    rules apply again.
    """
    current = now_ts()
    wanted = pair(a, b)
    return any(
        pair(s.get("from_user", ""), s.get("to_user", "")) == wanted
        and s.get("direction") == "left"
        and current < timestamp_value(s.get("eligible_after"))
        for s in read_rows("swipes.csv")
    )

def is_blocked_by_cooldown(a, b):
    current = now_ts()
    wanted = pair(a, b)
    # A Pass hides this pair from both Discover feeds until the pass cooldown ends.
    for swipe in read_rows("swipes.csv"):
        if (pair(swipe.get("from_user", ""), swipe.get("to_user", "")) == wanted
                and swipe.get("direction") == "left"
                and current < timestamp_value(swipe.get("eligible_after"))):
            return True
    # Unmatch cooldown is separate from the left-swipe cooldown.
    for match in read_rows("matches.csv"):
        if (pair(match["user_a"], match["user_b"]) == wanted
                and match["status"] == "unmatched"
                and current < timestamp_value(match.get("eligible_after"))):
            return True
    return False

def reset_expired_unmatch_approvals():
    """Remove stale positive swipes for already-expired unmatches, including legacy data."""
    current = now_ts()
    expired_pairs = {
        pair(m.get("user_a", ""), m.get("user_b", ""))
        for m in read_rows("matches.csv")
        if m.get("status") == "unmatched"
        and current >= timestamp_value(m.get("eligible_after"))
    }
    if not expired_pairs:
        return
    swipes = read_rows("swipes.csv")
    filtered = [s for s in swipes if not (
        pair(s.get("from_user", ""), s.get("to_user", "")) in expired_pairs
        and s.get("direction") in ("right", "right_auto")
    )]
    if len(filtered) != len(swipes):
        write_rows("swipes.csv", filtered)

def has_active_match(a, b):
    return any(pair(m["user_a"], m["user_b"]) == pair(a, b) and m["status"] == "active"
               for m in read_rows("matches.csv"))


def get_swipe(a, b):
    return next((s for s in reversed(read_rows("swipes.csv"))
                 if s["from_user"] == a and s["to_user"] == b), None)

def compatible(a, b):
    pa, pb = profile_row(a), profile_row(b)
    qa, qb = pref_row(a), pref_row(b)
    if not pa or not pb or not qa or not qb or a == b:
        return False
    if pa.get("status") == "disabled" or pb.get("status") == "disabled":
        return False
    def gender_matches(wanted, gender):
        return wanted == "Everyone" or wanted == gender
    if not gender_matches(qa["looking_for"], pb["gender"]):
        return False
    if not gender_matches(qb["looking_for"], pa["gender"]):
        return False
    if not (int(qa["age_min"]) <= int(pb["age"]) <= int(qa["age_max"])):
        return False
    if not (int(qb["age_min"]) <= int(pa["age"]) <= int(qb["age_max"])):
        return False
    for pref, candidate in ((qa, pb), (qb, pa)):
        for field in ("country", "state", "city"):
            wanted = (pref.get(field) or "").strip()
            actual = (candidate.get(field) or "").strip()
            if wanted and wanted.casefold() != actual.casefold():
                return False
        wanted_religion = (pref.get("religion") or "").strip()
        if wanted_religion and wanted_religion.casefold() != (candidate.get("religion") or "").strip().casefold():
            return False
        low, high, height = pref.get("height_min_total_inches", ""), pref.get("height_max_total_inches", ""), total_inches(candidate)
        if height is not None:
            if low and height < int(low): return False
            if high and height > int(high): return False
    return True

def create_match(a, b):
    if a == b or has_active_match(a, b):
        return
    rows = read_rows("matches.csv")
    # Re-open an old ended record as a new active record rather than duplicating pair rows.
    existing = next((m for m in rows if pair(m["user_a"], m["user_b"]) == pair(a, b) and m["status"] == "unmatched"), None)
    row = {"user_a": pair(a, b)[0], "user_b": pair(a, b)[1], "status": "active",
           "created_at": str(now_ts()), "ended_at": "", "eligible_after": ""}
    if existing:
        rows.remove(existing)
        rows.append(row)
        write_rows("matches.csv", rows)
    else:
        append_row("matches.csv", row)

def record_approval(a, b, automatic=False):
    # Active Pass and Unmatch cooldowns block approvals. After expiry, old decisions
    # are not treated as approvals; users follow the same rules as a fresh pair.
    if is_blocked_by_cooldown(a, b):
        return
    old = get_swipe(a, b)
    if old and old["direction"] == "left" and now_ts() < timestamp_value(old.get("eligible_after")):
        return
    append_row("swipes.csv", {
        "from_user": a, "to_user": b, "direction": "right_auto" if automatic else "right",
        "created_at": str(now_ts()), "eligible_after": ""
    })
    reverse = get_swipe(b, a)
    # Matching requires a fresh approval from each side. Auto-Swipe counts as an
    # approval; a prior match does not grant an automatic one-Like rematch.
    if compatible(a, b) and reverse and reverse["direction"] in ("right", "right_auto"):
        create_match(a, b)

def apply_auto_swipes(username):
    own = profile_row(username)
    if not own or own.get("auto_swipe") != "on":
        return
    for other in read_rows("profiles.csv"):
        candidate = other["username"]
        if candidate == username or not compatible(username, candidate):
            continue
        if pair_has_pass(username, candidate):
            continue
        if is_blocked_by_cooldown(username, candidate):
            continue
        old = get_swipe(username, candidate)
        if old and old["direction"] == "left" and now_ts() < timestamp_value(old.get("eligible_after")):
            continue
        if not old or old["direction"] not in ("right", "right_auto"):
            record_approval(username, candidate, automatic=True)

def save_photo_data_url(username, data_url):
    """Validate and save an optional JPEG/PNG/WebP photo, returning its opaque filename."""
    if not data_url:
        return ""
    if not isinstance(data_url, str) or len(data_url) > 3_000_000:
        raise ValueError("Display picture must be 2 MB or smaller.")
    match = re.fullmatch(r"data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=]+)", data_url)
    if not match:
        raise ValueError("Choose a JPEG, PNG or WebP image.")
    mime, encoded = match.groups()
    try:
        raw = base64.b64decode(encoded, validate=True)
    except Exception:
        raise ValueError("The selected image could not be read.")
    if not raw or len(raw) > 2 * 1024 * 1024:
        raise ValueError("Display picture must be 2 MB or smaller.")
    signatures = {
        "image/jpeg": raw.startswith(b"\xff\xd8\xff"),
        "image/png": raw.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/webp": len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP",
    }
    if not signatures.get(mime, False):
        raise ValueError("The selected file doesn't appear to be a valid image of that type.")
    ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}[mime]
    filename = secrets.token_hex(16) + ext
    (PHOTOS / filename).write_bytes(raw)
    return filename

def remove_photo_file(filename):
    if not filename:
        return
    candidate = (PHOTOS / Path(filename).name).resolve()
    if candidate.parent == PHOTOS.resolve() and candidate.is_file():
        try: candidate.unlink()
        except OSError: pass

def public_profile(username):
    p = profile_row(username)
    if not p:
        return None
    return {
        "username": p["username"], "displayName": p["display_name"] or p["username"],
        "gender": p["gender"], "genderOther": p["gender_other"], "age": int(p["age"]),
        "country": p["country"], "state": p["state"], "city": p["city"],
        "heightFt": int(p["height_ft"]), "heightIn": int(p["height_in"]),
        "religion": p["religion"], "aboutMe": p["about_me"],
        "autoSwipe": p["auto_swipe"] == "on",
        "photoUrl": (f"/api/photo?username={quote(username)}&v={quote(p.get('photo_filename', '') or '')}" if p.get("photo_filename") else ""),
        "photoPositionX": int_field(p.get("photo_position_x") or 50, "Photo horizontal position", 0, 100),
        "photoPositionY": int_field(p.get("photo_position_y") or 50, "Photo vertical position", 0, 100),
    }

def candidate_list(username):
    # Clean stale approvals from expired unmatches, including pairs unmatched on older app versions.
    reset_expired_unmatch_approvals()
    # Evaluate every auto-swipe-enabled account when discovery runs. This makes mixed-mode
    # behavior work even if the other account has not opened its own discovery screen yet.
    for profile in read_rows("profiles.csv"):
        if profile.get("auto_swipe") == "on":
            apply_auto_swipes(profile["username"])
    out = []
    for p in read_rows("profiles.csv"):
        other = p["username"]
        if other == username or not compatible(username, other):
            continue
        if is_blocked_by_cooldown(username, other):
            continue
        if has_active_match(username, other):
            continue
        swipe = get_swipe(username, other)
        if swipe and swipe["direction"] in ("right", "right_auto"):
            continue
        # If candidate auto-swipes, they have already approved current user; still show to manual user.
        if profile_row(username).get("auto_swipe") != "on":
            out.append(public_profile(other))
    return out

def auth_user(handler):
    token = handler.headers.get("X-Session-Token", "")
    entry = SESSIONS.get(token)
    if not entry or entry["expires"] < time.time():
        SESSIONS.pop(token, None)
        return None
    entry["expires"] = time.time() + SESSION_TTL
    return entry["username"]

class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC), **kwargs)

    def log_message(self, fmt, *args):
        print("[http]", fmt % args)

    def send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length > 4_000_000:
            raise ValueError("Request is too large.")
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        # API endpoints share CSV files and the in-memory session table.
        # Protect API reads with the same lock used by POST requests so a
        # second device cannot read a half-written CSV while another writes it.
        if urlparse(self.path).path.startswith("/api/"):
            with LOCK:
                return self._do_api_get()
        return super().do_GET()

    def _do_api_get(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/photo":
            username = parse_qs(parsed.query).get("username", [""])[0]
            p = profile_row(username)
            filename = (p or {}).get("photo_filename", "")
            if not filename:
                return self.send_error(404, "Photo not found")
            candidate = (PHOTOS / Path(filename).name).resolve()
            if candidate.parent != PHOTOS.resolve() or not candidate.is_file():
                return self.send_error(404, "Photo not found")
            ext = candidate.suffix.lower()
            content_type = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}.get(ext, "application/octet-stream")
            body = candidate.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/health":
            return self.send_json(200, {"ok": True})
        if path == "/api/me":
            username = auth_user(self)
            if not username:
                return self.send_json(401, {"error": "Please sign in."})
            return self.send_json(200, {"user": public_profile(username), "preferences": pref_row(username),
                                        "settings": {"leftSwipeCooldownHours": cooldown_hours("LEFT_SWIPE_COOLDOWN_HOURS"),
                                                     "unmatchCooldownHours": cooldown_hours("UNMATCH_COOLDOWN_HOURS")}})
        username = auth_user(self)
        if path == "/api/discover":
            if not username: return self.send_json(401, {"error": "Please sign in."})
            with LOCK:
                return self.send_json(200, {"profiles": candidate_list(username)})
        if path == "/api/matches":
            if not username: return self.send_json(401, {"error": "Please sign in."})
            out = []
            for m in read_rows("matches.csv"):
                if m["status"] == "active" and username in (m["user_a"], m["user_b"]):
                    other = m["user_b"] if m["user_a"] == username else m["user_a"]
                    p = public_profile(other)
                    if p: out.append({"profile": p, "matchedAt": int(m["created_at"])})
            return self.send_json(200, {"matches": out})
        if path == "/api/deleted-chats":
            # Account deletion now removes the conversation entirely; no deletion archive is exposed.
            if not username: return self.send_json(401, {"error": "Please sign in."})
            return self.send_json(200, {"conversations": []})
        if path == "/api/unmatched-chats":
            if not username: return self.send_json(401, {"error": "Please sign in."})
            latest = {}
            for event in sorted(read_rows("unmatched_chats.csv"), key=lambda r: int(r.get("unmatched_at") or 0), reverse=True):
                other = event.get("other_username", "")
                if event.get("viewer_username") != username or not other or other in latest:
                    continue
                if not user_row(other) or has_active_match(username, other):
                    continue
                p = profile_row(other)
                public = public_profile(other)
                latest[other] = {"username": other, "displayName": (p or {}).get("display_name") or other,
                                 "photoUrl": (public or {}).get("photoUrl", ""),
                                 "unmatchedBy": event.get("unmatched_by", ""),
                                 "unmatchedAt": int(event.get("unmatched_at") or 0)}
            return self.send_json(200, {"conversations": list(latest.values())})
        if path == "/api/messages":
            if not username: return self.send_json(401, {"error": "Please sign in."})
            query = parse_qs(urlparse(self.path).query)
            other = query.get("with", [""])[0]
            pair_events = [r for r in read_rows("unmatched_chats.csv")
                           if r.get("viewer_username") == username and r.get("other_username") == other]
            if not other or (not has_active_match(username, other) and not pair_events):
                return self.send_json(403, {"error": "Conversation history is available only for current or previously unmatched pairs."})
            messages = []
            for m in read_rows("messages.csv"):
                if ((m["from_user"] == username and m["to_user"] == other) or
                    (m["from_user"] == other and m["to_user"] == username)):
                    messages.append({
                        "messageId": m["message_id"], "from": m["from_user"],
                        "to": m["to_user"], "createdAt": int(m["created_at"]),
                        "text": m["text"], "system": m["message_id"].startswith("system-")
                    })
            for event in pair_events:
                unmatched_by = event.get("unmatched_by", "")
                if unmatched_by == username:
                    notice = f"You unmatched {other}. You can send messages again only if you match again."
                else:
                    notice = f"{unmatched_by} has unmatched you. You can send messages only if you match again."
                stamp = int(event.get("unmatched_at") or 0)
                messages.append({"messageId": "system-unmatch-" + event.get("event_id", str(stamp)),
                                 "from": "system", "to": username, "createdAt": stamp,
                                 "text": notice, "system": True})
            messages.sort(key=lambda item: (item["createdAt"], item["messageId"]))
            return self.send_json(200, {"messages": messages, "with": other})
        if path == "/api/settings":
            return self.send_json(200, {"leftSwipeCooldownHours": cooldown_hours("LEFT_SWIPE_COOLDOWN_HOURS"),
                                        "unmatchCooldownHours": cooldown_hours("UNMATCH_COOLDOWN_HOURS")})
        return self.send_json(404, {"error": "Unknown endpoint."})

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            data = self.read_json()
            with LOCK:
                if path == "/api/register":
                    return self.handle_register(data)
                if path == "/api/login":
                    return self.handle_login(data)
                username = auth_user(self)
                if not username:
                    return self.send_json(401, {"error": "Please sign in."})
                if path == "/api/logout":
                    SESSIONS.pop(self.headers.get("X-Session-Token", ""), None)
                    return self.send_json(200, {"ok": True})
                if path == "/api/profile":
                    return self.handle_profile(username, data)
                if path == "/api/preferences":
                    return self.handle_preferences(username, data)
                if path == "/api/swipe":
                    return self.handle_swipe(username, data)
                if path == "/api/unmatch":
                    return self.handle_unmatch(username, data)
                if path == "/api/messages":
                    return self.handle_send_message(username, data)
                if path == "/api/delete-account":
                    return self.handle_delete_account(username, data)
                return self.send_json(404, {"error": "Unknown endpoint."})
        except ValueError as e:
            return self.send_json(400, {"error": str(e)})
        except Exception as e:
            print("[error]", repr(e))
            return self.send_json(500, {"error": "Something went wrong. Check the local runtime window."})

    def handle_register(self, d):
        username = clean_str(d.get("username"), "Username", 32, True)
        if any(c.isspace() for c in username) or not all(c.isalnum() or c in "._-" for c in username):
            raise ValueError("Username can contain letters, numbers, dots, underscores and hyphens, without spaces.")
        password = d.get("password", "")
        if not isinstance(password, str) or len(password) < 8:
            raise ValueError("Password must be at least 8 characters.")
        if len(password) > 256:
            raise ValueError("Password is too long.")
        confirm_password = d.get("confirmPassword", "")
        if not isinstance(confirm_password, str) or password != confirm_password:
            raise ValueError("Passwords do not match.")
        if user_row(username):
            raise ValueError("That exact username is already taken.")
        display_name = clean_str(d.get("displayName"), "Display name", 60)
        gender = d.get("gender", "")
        if gender not in ("Man", "Woman", "Other"):
            raise ValueError("Choose Man, Woman or Other.")
        gender_other = clean_str(d.get("genderOther"), "Gender description", 80, gender == "Other")
        age = int_field(d.get("age"), "Age", 18, 120)
        country = clean_str(d.get("country"), "Country", 80, True)
        state = clean_str(d.get("state"), "State", 80, True)
        city = clean_str(d.get("city"), "City", 80, True)
        ft = int_field(d.get("heightFt"), "Height (feet)", 3, 8)
        inch = int_field(d.get("heightIn"), "Height (inches)", 0, 11)
        religion = clean_str(d.get("religion"), "Religion", 80)
        about = clean_str(d.get("aboutMe"), "About me", 500)
        auto = "on" if d.get("autoSwipe") is True else "off"
        looking = d.get("lookingFor", "")
        if looking not in ("Man", "Woman", "Everyone"):
            raise ValueError("Choose who you are looking for.")
        age_min = int_field(d.get("ageMin", 18), "Minimum desired age", 18, 120)
        age_max = int_field(d.get("ageMax", 99), "Maximum desired age", 18, 120)
        if age_min > age_max: raise ValueError("Minimum desired age cannot exceed maximum age.")
        pref_country = clean_str(d.get("prefCountry"), "Preferred country", 80)
        pref_state = clean_str(d.get("prefState"), "Preferred state", 80)
        pref_city = clean_str(d.get("prefCity"), "Preferred city", 80)
        hmin_ft = d.get("heightMinFt", "")
        hmin_in = d.get("heightMinIn", "")
        hmax_ft = d.get("heightMaxFt", "")
        hmax_in = d.get("heightMaxIn", "")
        def optional_height(ftv, inv, label):
            if ftv in ("", None) and inv in ("", None): return ""
            f = int_field(ftv if ftv not in ("", None) else 0, label + " feet", 0, 8)
            i = int_field(inv if inv not in ("", None) else 0, label + " inches", 0, 11)
            return str(f * 12 + i)
        min_total = optional_height(hmin_ft, hmin_in, "Minimum height")
        max_total = optional_height(hmax_ft, hmax_in, "Maximum height")
        if min_total and max_total and int(min_total) > int(max_total):
            raise ValueError("Minimum desired height cannot exceed maximum height.")
        pref_religion = clean_str(d.get("prefReligion"), "Preferred religion", 80)
        photo_filename = save_photo_data_url(username, d.get("photoDataUrl", "")) if d.get("photoDataUrl") else ""
        salt, digest = hash_password(password)
        append_row("users.csv", {"username": username, "password_salt": salt, "password_hash": digest,
                                 "created_at": str(now_ts()), "status": "active"})
        append_row("profiles.csv", {"username": username, "display_name": display_name or username,
                    "gender": gender, "gender_other": gender_other if gender == "Other" else "",
                    "age": str(age), "country": country, "state": state, "city": city,
                    "height_ft": str(ft), "height_in": str(inch), "religion": religion,
                    "about_me": about, "auto_swipe": auto, "photo_note": "", "photo_filename": photo_filename,
                    "photo_position_x": str(int_field(d.get("photoPositionX", 50), "Photo horizontal position", 0, 100)),
                    "photo_position_y": str(int_field(d.get("photoPositionY", 50), "Photo vertical position", 0, 100))})
        append_row("preferences.csv", {"username": username, "looking_for": looking,
                    "age_min": str(age_min), "age_max": str(age_max), "country": pref_country,
                    "state": pref_state, "city": pref_city, "height_min_total_inches": min_total,
                    "height_max_total_inches": max_total, "religion": pref_religion})
        token = secrets.token_urlsafe(32)
        SESSIONS[token] = {"username": username, "expires": time.time() + SESSION_TTL}
        return self.send_json(201, {"ok": True, "token": token, "user": public_profile(username)})

    def handle_login(self, d):
        username = clean_str(d.get("username"), "Username", 32, True)
        password = d.get("password", "")
        row = user_row(username)
        if not row or row.get("status") != "active" or not verify_password(password, row["password_salt"], row["password_hash"]):
            return self.send_json(401, {"error": "Incorrect username or password."})
        token = secrets.token_urlsafe(32)
        SESSIONS[token] = {"username": username, "expires": time.time() + SESSION_TTL}
        return self.send_json(200, {"ok": True, "token": token, "user": public_profile(username)})

    def handle_profile(self, username, d):
        p = profile_row(username)
        if not p: raise ValueError("Profile not found.")
        gender = d.get("gender", p["gender"])
        if gender not in ("Man", "Woman", "Other"): raise ValueError("Choose Man, Woman or Other.")
        gender_other = clean_str(d.get("genderOther", p["gender_other"]), "Gender description", 80, gender == "Other")
        age = int_field(d.get("age", p["age"]), "Age", 18, 120)
        ft = int_field(d.get("heightFt", p["height_ft"]), "Height (feet)", 3, 8)
        inch = int_field(d.get("heightIn", p["height_in"]), "Height (inches)", 0, 11)
        display = clean_str(d.get("displayName", p["display_name"]), "Display name", 60) or username
        old_photo = p.get("photo_filename", "")
        new_photo = old_photo
        if d.get("removePhoto") is True:
            new_photo = ""
        elif d.get("photoDataUrl"):
            new_photo = save_photo_data_url(username, d.get("photoDataUrl"))
        updated = {**p, "display_name": display, "gender": gender, "gender_other": gender_other if gender == "Other" else "",
                   "age": str(age), "height_ft": str(ft), "height_in": str(inch), "photo_filename": new_photo,
                   "photo_position_x": str(int_field(d.get("photoPositionX", p.get("photo_position_x") or 50), "Photo horizontal position", 0, 100)),
                   "photo_position_y": str(int_field(d.get("photoPositionY", p.get("photo_position_y") or 50), "Photo vertical position", 0, 100)),
                   "country": clean_str(d.get("country", p["country"]), "Country", 80, True),
                   "state": clean_str(d.get("state", p["state"]), "State", 80, True),
                   "city": clean_str(d.get("city", p["city"]), "City", 80, True),
                   "religion": clean_str(d.get("religion", p["religion"]), "Religion", 80),
                   "about_me": clean_str(d.get("aboutMe", p["about_me"]), "About me", 500),
                   "auto_swipe": "on" if d.get("autoSwipe", p["auto_swipe"] == "on") is True else "off"}
        save_upsert("profiles.csv", ["username"], updated)
        if old_photo and old_photo != new_photo:
            remove_photo_file(old_photo)
        return self.send_json(200, {"ok": True, "user": public_profile(username)})

    def handle_preferences(self, username, d):
        old = pref_row(username)
        if not old: raise ValueError("Preferences not found.")
        looking = d.get("lookingFor", old["looking_for"])
        if looking not in ("Man", "Woman", "Everyone"): raise ValueError("Choose who you are looking for.")
        amin = int_field(d.get("ageMin", old["age_min"]), "Minimum desired age", 18, 120)
        amax = int_field(d.get("ageMax", old["age_max"]), "Maximum desired age", 18, 120)
        if amin > amax: raise ValueError("Minimum desired age cannot exceed maximum age.")
        def optional_existing(key, ftkey, inkey, label):
            if ftkey not in d and inkey not in d: return old[key]
            ftv, inv = d.get(ftkey, ""), d.get(inkey, "")
            if ftv in ("", None) and inv in ("", None): return ""
            f = int_field(ftv if ftv not in ("", None) else 0, label + " feet", 0, 8)
            i = int_field(inv if inv not in ("", None) else 0, label + " inches", 0, 11)
            return str(f * 12 + i)
        hmin = optional_existing("height_min_total_inches", "heightMinFt", "heightMinIn", "Minimum height")
        hmax = optional_existing("height_max_total_inches", "heightMaxFt", "heightMaxIn", "Maximum height")
        if hmin and hmax and int(hmin) > int(hmax): raise ValueError("Minimum desired height cannot exceed maximum height.")
        row = {"username": username, "looking_for": looking, "age_min": str(amin), "age_max": str(amax),
               "country": clean_str(d.get("prefCountry", old["country"]), "Preferred country", 80),
               "state": clean_str(d.get("prefState", old["state"]), "Preferred state", 80),
               "city": clean_str(d.get("prefCity", old["city"]), "Preferred city", 80),
               "height_min_total_inches": hmin, "height_max_total_inches": hmax,
               "religion": clean_str(d.get("prefReligion", old["religion"]), "Preferred religion", 80)}
        save_upsert("preferences.csv", ["username"], row)
        return self.send_json(200, {"ok": True})

    def handle_swipe(self, username, d):
        target = clean_str(d.get("target"), "Target username", 32, True)
        direction = d.get("direction")
        if direction not in ("left", "right"): raise ValueError("Swipe must be left or right.")
        if target == username or not profile_row(target): raise ValueError("Profile not found.")
        if not compatible(username, target): raise ValueError("This profile doesn't meet mutual preferences.")
        if is_blocked_by_cooldown(username, target): raise ValueError("This profile is in a cooldown period.")
        if has_active_match(username, target): raise ValueError("You are already matched.")
        if direction == "left":
            hours = cooldown_hours("LEFT_SWIPE_COOLDOWN_HOURS")
            # A Pass starts a fresh cooldown period and invalidates prior Likes from
            # either side, so a stale approval cannot create a match when it expires.
            swipes = read_rows("swipes.csv")
            wanted = pair(username, target)
            swipes = [s for s in swipes if not (
                pair(s.get("from_user", ""), s.get("to_user", "")) == wanted
                and s.get("direction") in ("right", "right_auto")
            )]
            write_rows("swipes.csv", swipes)
            append_row("swipes.csv", {"from_user": username, "to_user": target, "direction": "left",
                                      "created_at": str(now_ts()), "eligible_after": str(now_ts() + hours * 3600)})
            return self.send_json(200, {"ok": True, "matched": False})
        record_approval(username, target, automatic=False)
        return self.send_json(200, {"ok": True, "matched": has_active_match(username, target)})

    def handle_unmatch(self, username, d):
        target = clean_str(d.get("target"), "Target username", 32, True)
        if not has_active_match(username, target): raise ValueError("No active match exists.")
        hours = cooldown_hours("UNMATCH_COOLDOWN_HOURS")
        rows = read_rows("matches.csv")
        for m in rows:
            if pair(m["user_a"], m["user_b"]) == pair(username, target) and m["status"] == "active":
                m["status"] = "unmatched"
                m["ended_at"] = str(now_ts())
                m["eligible_after"] = str(now_ts() + hours * 3600)
        write_rows("matches.csv", rows)
        # Reset old positive approvals in both directions. Otherwise candidate_list()
        # keeps hiding this pair forever because their most recent swipe remains right/right_auto,
        # even after the unmatch cooldown expires. Old left swipes remain so their own
        # independent left-swipe cooldown can still be honored.
        swipes = read_rows("swipes.csv")
        swipes = [s for s in swipes if not (
            pair(s.get("from_user", ""), s.get("to_user", "")) == pair(username, target)
            and s.get("direction") in ("right", "right_auto")
        )]
        write_rows("swipes.csv", swipes)
        # Keep the conversation history. Add a per-viewer event so each person sees
        # the correct notice, while the API still blocks sending until they match again.
        event_id = secrets.token_hex(12)
        unmatched_at = str(now_ts())
        events = read_rows("unmatched_chats.csv")
        for viewer, other in ((username, target), (target, username)):
            events.append({"event_id": event_id, "viewer_username": viewer, "other_username": other,
                           "unmatched_by": username, "unmatched_at": unmatched_at})
        write_rows("unmatched_chats.csv", events)
        return self.send_json(200, {"ok": True})

    def handle_send_message(self, username, d):
        target = clean_str(d.get("target"), "Recipient", 32, True)
        text = clean_str(d.get("text"), "Message", 2000, True)
        if target == username or not has_active_match(username, target):
            raise ValueError("You can message only someone you are currently matched with.")
        if not text:
            raise ValueError("Message cannot be empty.")
        append_row("messages.csv", {
            "message_id": secrets.token_hex(12),
            "from_user": username,
            "to_user": target,
            "created_at": str(now_ts()),
            "text": text
        })
        return self.send_json(201, {"ok": True})

    def handle_delete_account(self, username, d):
        confirmation = clean_str(d.get("confirmUsername"), "Username confirmation", 32, True)
        password = d.get("password", "")
        if confirmation != username:
            raise ValueError("Type your exact username to confirm account deletion.")
        row = user_row(username)
        if not row or not verify_password(password, row["password_salt"], row["password_hash"]):
            raise ValueError("Password is incorrect. Account was not deleted.")

        # Account deletion removes the account, photo and all conversation history involving it.
        # No deletion notice or archived conversation is retained for the other user.
        remove_photo_file((profile_row(username) or {}).get("photo_filename", ""))
        users = [r for r in read_rows("users.csv") if r["username"] != username]
        profiles = [r for r in read_rows("profiles.csv") if r["username"] != username]
        preferences = [r for r in read_rows("preferences.csv") if r["username"] != username]
        swipes = [r for r in read_rows("swipes.csv")
                  if r["from_user"] != username and r["to_user"] != username]
        matches = [r for r in read_rows("matches.csv")
                   if r["user_a"] != username and r["user_b"] != username]
        messages = [r for r in read_rows("messages.csv")
                    if r["from_user"] != username and r["to_user"] != username]
        deleted_chats = [r for r in read_rows("deleted_chats.csv")
                         if r.get("survivor_username") != username and r.get("deleted_username") != username]
        unmatched_chats = [r for r in read_rows("unmatched_chats.csv")
                            if r.get("viewer_username") != username and r.get("other_username") != username]
        write_rows("users.csv", users)
        write_rows("profiles.csv", profiles)
        write_rows("preferences.csv", preferences)
        write_rows("swipes.csv", swipes)
        write_rows("matches.csv", matches)
        write_rows("messages.csv", messages)
        write_rows("deleted_chats.csv", deleted_chats)
        write_rows("unmatched_chats.csv", unmatched_chats)

        # Revoke every local session for this account.
        for token, entry in list(SESSIONS.items()):
            if entry["username"] == username:
                SESSIONS.pop(token, None)
        return self.send_json(200, {"ok": True, "message": "Your account and associated local data have been deleted."})

class MeetCuteHTTPServer(ThreadingHTTPServer):
    # Each device/request is handled in its own thread. The shared LOCK above
    # protects CSV/session operations that must not overlap.
    daemon_threads = True
    allow_reuse_address = True


def detect_lan_ip():
    """Return this PC's likely Wi-Fi/LAN IPv4 address without sending data."""
    import socket

    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # UDP connect selects the outgoing network interface; it sends no packet.
        probe.connect(("8.8.8.8", 80))
        address = probe.getsockname()[0]
        if address and not address.startswith("127."):
            return address
    except OSError:
        pass
    finally:
        probe.close()

    # Fallback for systems where route detection is unavailable.
    try:
        for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            address = item[4][0]
            if address and not address.startswith("127."):
                return address
    except OSError:
        pass
    return None


def main():
    ensure_files()
    # Listen on all network interfaces so other devices on the same Wi-Fi/LAN
    # can connect using this PC's IPv4 address. Clients should NOT use 0.0.0.0.
    host = os.environ.get("DATING_HOST", "0.0.0.0")
    port = int(os.environ.get("DATING_PORT", "8000"))
    server = MeetCuteHTTPServer((host, port), Handler)
    lan_ip = detect_lan_ip()

    print("=" * 60)
    print("MeetCute v16 is running (same-Wi-Fi multi-device mode).")
    print(f"On this PC:       http://127.0.0.1:{port}")
    if lan_ip:
        print(f"Other devices:    http://{lan_ip}:{port}")
    else:
        print("Other devices:    Find this PC's IPv4 address with 'ipconfig',")
        print(f"                  then open http://<PC-IPv4-address>:{port}")
    print(f"Listening on:     {host}:{port}")
    print(f"CSV data folder:  {DATA}")
    print("All devices must be connected to the same Wi-Fi/local network.")
    print("Allow Python/inbound TCP port 8000 through Windows Firewall if prompted.")
    print("Keep this terminal open while using the app. Press Ctrl+C to stop.")
    print("=" * 60)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping local runtime...")
    finally:
        server.server_close()
if __name__ == "__main__":
    main()
