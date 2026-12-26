import os, sqlite3, uuid, secrets, hmac, json, math, shutil
import time
from contextlib import contextmanager
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
from functools import wraps
from flask import Flask, request, jsonify, render_template, session, redirect, url_for, send_file
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from PIL import Image, ImageOps, UnidentifiedImageError
from deepface import DeepFace

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE, "attendance.db")
FACE_DIR = os.path.join(BASE, "private_faces")
ATTENDANCE_PHOTO_DIR = os.path.join(BASE, "private_attendance_photos")
LOGO_DIR = os.path.join(BASE, "static", "org_logos")
os.makedirs(FACE_DIR, exist_ok=True)
os.makedirs(ATTENDANCE_PHOTO_DIR, exist_ok=True)
os.makedirs(LOGO_DIR, exist_ok=True)

app = Flask(__name__)
configured_secret = os.environ.get("FLASK_SECRET_KEY")
if os.environ.get("APP_ENV", "").lower() == "production" and not configured_secret:
    raise RuntimeError("FLASK_SECRET_KEY must be configured in production.")
app.secret_key = configured_secret or secrets.token_hex(32)
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("COOKIE_SECURE", "0") == "1"
MODEL = os.getenv("FACE_MODEL", "Facenet512")
IST = ZoneInfo("Asia/Kolkata")

@contextmanager
def connect():
    """Yield a SQLite connection and always commit/rollback and close it."""
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()

def init_db():
    with connect() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS organizations(
          id TEXT PRIMARY KEY, name TEXT NOT NULL, code TEXT UNIQUE NOT NULL,
          created_at TEXT NOT NULL, logo_filename TEXT
        );
        CREATE TABLE IF NOT EXISTS admins(
          id TEXT PRIMARY KEY, org_id TEXT NOT NULL UNIQUE,
          email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
          FOREIGN KEY(org_id) REFERENCES organizations(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS people(
          id TEXT PRIMARY KEY, org_id TEXT NOT NULL, full_name TEXT NOT NULL,
          member_code TEXT NOT NULL, face_path TEXT NOT NULL, created_at TEXT NOT NULL,
          face_embedding TEXT,
          face_embedding_model TEXT, fee_paise INTEGER NOT NULL DEFAULT 0, latest_photo_path TEXT,
          UNIQUE(org_id, member_code),
          FOREIGN KEY(org_id) REFERENCES organizations(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS attendance(
          id INTEGER PRIMARY KEY AUTOINCREMENT, person_id TEXT NOT NULL,
          org_id TEXT NOT NULL, event_type TEXT NOT NULL DEFAULT 'CHECK_IN',
          marked_at TEXT NOT NULL, photo_path TEXT,
          FOREIGN KEY(person_id) REFERENCES people(id) ON DELETE CASCADE,
          FOREIGN KEY(org_id) REFERENCES organizations(id) ON DELETE CASCADE
        );
        """)
        # Enforce case-insensitive uniqueness even when older rows contain
        # different capitalization or surrounding whitespace. These indexes
        # also protect against simultaneous signup requests (race conditions).
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_organizations_name_normalized ON organizations(lower(trim(name)))")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_organizations_code_normalized ON organizations(upper(trim(code)))")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_admins_email_normalized ON admins(lower(trim(email)))")

        # Backward-compatible migrations for existing installations.
        org_cols = [row["name"] for row in c.execute("PRAGMA table_info(organizations)").fetchall()]
        if "logo_filename" not in org_cols:
            c.execute("ALTER TABLE organizations ADD COLUMN logo_filename TEXT")
        people_cols = [row["name"] for row in c.execute("PRAGMA table_info(people)").fetchall()]
        if "face_embedding" not in people_cols:
            c.execute("ALTER TABLE people ADD COLUMN face_embedding TEXT")
        if "face_embedding_model" not in people_cols:
            c.execute("ALTER TABLE people ADD COLUMN face_embedding_model TEXT")
        if "fee_paise" not in people_cols:
            c.execute("ALTER TABLE people ADD COLUMN fee_paise INTEGER NOT NULL DEFAULT 0")
        if "latest_photo_path" not in people_cols:
            c.execute("ALTER TABLE people ADD COLUMN latest_photo_path TEXT")
        cols = [row["name"] for row in c.execute("PRAGMA table_info(attendance)").fetchall()]
        if "event_type" not in cols:
            c.execute("ALTER TABLE attendance ADD COLUMN event_type TEXT NOT NULL DEFAULT 'CHECK_IN'")
        if "photo_path" not in cols:
            c.execute("ALTER TABLE attendance ADD COLUMN photo_path TEXT")
        c.execute("""CREATE TABLE IF NOT EXISTS payments(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            person_id TEXT NOT NULL, org_id TEXT NOT NULL,
            amount_paise INTEGER NOT NULL CHECK(amount_paise > 0),
            paid_at TEXT NOT NULL, method TEXT NOT NULL DEFAULT 'Other', note TEXT,
            FOREIGN KEY(person_id) REFERENCES people(id) ON DELETE CASCADE,
            FOREIGN KEY(org_id) REFERENCES organizations(id) ON DELETE CASCADE
        )""")
init_db()
def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("org_id") or not session.get("admin_id"):
            return jsonify(error="Please sign in as an organization administrator."), 401
        return fn(*args, **kwargs)
    return wrapper

def super_admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("super_admin"):
            return jsonify(error="Super administrator sign-in required."), 401
        return fn(*args, **kwargs)
    return wrapper


def save_image(upload):
    """Validate and normalize face captures before sending them to DeepFace.

    A bounded 640px image is sufficient for face embeddings and avoids running
    the detector over full-resolution phone-camera frames on small instances.
    """
    if not upload or not upload.filename:
        raise ValueError("A camera image is required.")
    mimetype = (upload.mimetype or "").lower()
    if not mimetype.startswith("image/"):
        raise ValueError("Uploaded file must be an image.")
    filename = secure_filename(uuid.uuid4().hex + ".jpg")
    path = os.path.join(FACE_DIR, filename)
    try:
        image = Image.open(upload.stream)
        image.load()
        if image.format not in ("JPEG", "PNG", "WEBP"):
            raise ValueError("Use a JPG, PNG, or WEBP face image.")
        image = ImageOps.exif_transpose(image)
        image.thumbnail((640, 640), Image.Resampling.LANCZOS)
        if image.mode != "RGB":
            image = image.convert("RGB")
        image.save(path, format="JPEG", quality=82, optimize=True)
    except (UnidentifiedImageError, OSError) as exc:
        if os.path.exists(path):
            os.remove(path)
        raise ValueError("Uploaded file is not a valid supported image.") from exc
    return path

# Cosine thresholds used by DeepFace's standard model configurations.
# Deployments should still calibrate these against their own camera samples.
MODEL_COSINE_THRESHOLDS = {
    "VGG-Face": 0.40, "Facenet": 0.40, "Facenet512": 0.30,
    "ArcFace": 0.68, "Dlib": 0.07, "SFace": 0.593,
    "OpenFace": 0.10, "DeepFace": 0.23, "GhostFaceNet": 0.65,
}
FACE_COSINE_THRESHOLD_OVERRIDE = os.getenv("FACE_COSINE_THRESHOLD")


def face_cosine_threshold(model_name=MODEL):
    if FACE_COSINE_THRESHOLD_OVERRIDE:
        return float(FACE_COSINE_THRESHOLD_OVERRIDE)
    return MODEL_COSINE_THRESHOLDS.get(model_name, 0.30)


def get_face_embedding(path):
    """Detect one face and create its embedding once using the configured model."""
    representations = DeepFace.represent(
        img_path=path, model_name=MODEL, detector_backend="opencv",
        enforce_detection=True, align=True
    )
    if not representations or len(representations) != 1:
        raise ValueError("Image must contain exactly one detectable face.")
    embedding = representations[0].get("embedding")
    if not embedding or not all(math.isfinite(float(v)) for v in embedding):
        raise ValueError("Could not create a valid face embedding.")
    return [float(v) for v in embedding]


def verify_face_liveness(image_path):
    """Run DeepFace FasNet anti-spoofing on the server; fail closed."""
    faces = DeepFace.extract_faces(
        img_path=image_path,
        detector_backend="opencv",
        enforce_detection=True,
        align=True,
        anti_spoofing=True,
    )
    if len(faces) != 1:
        return False, None
    face = faces[0]
    if face.get("is_real") is not True:
        return False, face.get("antispoof_score")
    return True, face.get("antispoof_score")


def cosine_distance(left, right):
    if len(left) != len(right) or not left:
        return 1.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if not left_norm or not right_norm:
        return 1.0
    return 1.0 - (dot / (left_norm * right_norm))


def match_embedding(live_embedding, enrolled_embedding, model_name=MODEL):
    distance = cosine_distance(live_embedding, enrolled_embedding)
    return distance <= face_cosine_threshold(model_name), distance


def stored_embedding_for(person):
    """Return an embedding generated by the active model, refreshing stale cache."""
    cached = person["face_embedding"]
    cached_model = person["face_embedding_model"] if "face_embedding_model" in person.keys() else None
    if cached and cached_model == MODEL:
        try:
            vector = json.loads(cached)
            if vector and all(math.isfinite(float(v)) for v in vector):
                return [float(v) for v in vector], False
        except (TypeError, ValueError, json.JSONDecodeError):
            pass
    vector = get_face_embedding(person["face_path"])
    return vector, True


def match_face(live_path, enrolled_path):
    # Used by the member-code attendance route. Embeddings avoid repeating
    # face detection and model inference for the enrolled image.
    return match_embedding(get_face_embedding(live_path), get_face_embedding(enrolled_path))

@app.get("/")
def index():
    return render_template("index.html")

@app.get("/attendance")
def attendance_page():
    return render_template("attendance.html")

@app.get("/dashboard")
def dashboard_page():
    return render_template("dashboard.html",
                           signed_in=bool(session.get("admin_id")),
                           org_name=session.get("org_name"))

@app.post("/api/org/signup")
def org_signup():
    data = request.get_json(silent=True) or {}
    name, email = (data.get("org_name") or "").strip(), (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    if not name or not email or len(password) < 10:
        return jsonify(error="Enter an organization name, valid email, and password of at least 10 characters."), 400
    if len(name) > 120 or len(email) > 254:
        return jsonify(error="Organization name or email is too long."), 400
    org_id, admin_id = str(uuid.uuid4()), str(uuid.uuid4())
    code = secrets.token_urlsafe(6).replace("-", "").replace("_", "").upper()[:8]
    try:
        with connect() as c:
            # Friendly checks provide a clear message; unique indexes above
            # remain the final authority if two signups arrive simultaneously.
            if c.execute("SELECT 1 FROM organizations WHERE lower(trim(name))=?",
                         (name.lower(),)).fetchone():
                return jsonify(error="An organization with this name already exists. Please use a different organization name."), 409
            if c.execute("SELECT 1 FROM admins WHERE lower(trim(email))=?",
                         (email.lower(),)).fetchone():
                return jsonify(error="This email address is already registered with another organization. Use a different email address."), 409
            if c.execute("SELECT 1 FROM organizations WHERE upper(trim(code))=?",
                         (code.upper(),)).fetchone():
                return jsonify(error="This organization code is already in use. Please try again."), 409
            c.execute("INSERT INTO organizations (id,name,code,created_at) VALUES(?,?,?,?)",
                      (org_id, name, code, datetime.now(timezone.utc).isoformat()))
            c.execute("INSERT INTO admins VALUES(?,?,?,?)",
                      (admin_id, org_id, email, generate_password_hash(password)))
        session.clear()
        session.update(admin_id=admin_id, org_id=org_id, org_name=name)
        return jsonify(message="Organization created.", organization_code=code)
    except sqlite3.IntegrityError:
        return jsonify(error="An organization name, email address, or organization code is already in use."), 409

@app.post("/api/admin/login")
def admin_login():
    data = request.get_json(silent=True) or {}
    email, password = (data.get("email") or "").strip().lower(), data.get("password") or ""
    with connect() as c:
        row = c.execute("""SELECT a.*, o.name AS org_name FROM admins a
                           JOIN organizations o ON o.id=a.org_id WHERE a.email=?""", (email,)).fetchone()
    if not row or not check_password_hash(row["password_hash"], password):
        return jsonify(error="Incorrect email or password."), 401
    session.clear()
    session.update(admin_id=row["id"], org_id=row["org_id"], org_name=row["org_name"])
    return jsonify(message="Signed in.", organization=row["org_name"])

@app.get("/reset-admin")
def reset_admin_page():
    return render_template("reset_admin.html")

@app.post("/api/admin/reset-password")
def reset_admin_password():
    # A shared static recovery key is not safe for account recovery.
    # Keep the route disabled until a verified, expiring, one-time flow exists.
    return jsonify(error="Password recovery is temporarily unavailable. Contact your organization operator."), 410

@app.post("/api/admin/logout")
def admin_logout():
    session.clear()
    return jsonify(message="Signed out.")

@app.get("/api/admin/me")
@admin_required
def admin_me():
    with connect() as c:
        org = c.execute("SELECT name, code, logo_filename FROM organizations WHERE id=?", (session["org_id"],)).fetchone()
    return jsonify(organization={**dict(org), "logo_url": url_for("static", filename="org_logos/" + org["logo_filename"]) if org["logo_filename"] else None})

@app.get("/api/org/branding")
def organization_branding():
    code = (request.args.get("code") or "").strip().upper()
    if not code or len(code) > 32:
        return jsonify(error="Enter a valid organization code."), 400
    with connect() as c:
        org = c.execute("SELECT name, logo_filename FROM organizations WHERE code=?", (code,)).fetchone()
    if not org:
        return jsonify(error="Organization not found."), 404
    return jsonify(name=org["name"], logo_url=url_for("static", filename="org_logos/" + org["logo_filename"]) if org["logo_filename"] else None)

@app.post("/api/admin/branding/logo")
@admin_required
def upload_organization_logo():
    upload = request.files.get("logo")
    if not upload or not upload.filename:
        return jsonify(error="Choose a logo image first."), 400
    try:
        image = Image.open(upload.stream)
        image.load()
        if image.format not in ("PNG", "JPEG", "WEBP"):
            return jsonify(error="Use a PNG, JPG, or WEBP image."), 400
        if image.width < 32 or image.height < 32 or image.width > 3000 or image.height > 3000:
            return jsonify(error="Logo dimensions must be between 32 and 3000 pixels."), 400
        image.thumbnail((1200, 1200))
        if image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGBA")
        filename = session["org_id"] + ".png"
        destination = os.path.join(LOGO_DIR, filename)
        image.save(destination, format="PNG", optimize=True)
        with connect() as c:
            c.execute("UPDATE organizations SET logo_filename=? WHERE id=?", (filename, session["org_id"]))
        return jsonify(message="Organization background logo updated.", logo_url=url_for("static", filename="org_logos/" + filename))
    except (UnidentifiedImageError, OSError, ValueError):
        return jsonify(error="That file is not a valid supported image."), 400

@app.delete("/api/admin/branding/logo")
@admin_required
def delete_organization_logo():
    with connect() as c:
        row = c.execute("SELECT logo_filename FROM organizations WHERE id=?", (session["org_id"],)).fetchone()
        c.execute("UPDATE organizations SET logo_filename=NULL WHERE id=?", (session["org_id"],))
    if row and row["logo_filename"]:
        path = os.path.join(LOGO_DIR, row["logo_filename"])
        if os.path.isfile(path):
            os.remove(path)
    return jsonify(message="Organization logo removed.")

@app.post("/api/admin/members")
@admin_required
def add_member():
    name = (request.form.get("full_name") or "").strip()
    member_code = (request.form.get("member_code") or "").strip()
    face_file = request.files.get("face")

    if not name or not member_code:
        return jsonify(error="Name and member code are required."), 400
    if len(name) > 100 or len(member_code) > 50:
        return jsonify(error="Name or member code is too long."), 400
    if not face_file or not face_file.filename:
        return jsonify(error="Face camera capture is required."), 400

    path = None
    keep_enrolled_image = False
    try:
        path = save_image(face_file)
        # Enrollment uses the same server-side anti-spoof gate as kiosk attendance.
        try:
            is_live, antispoof_score = verify_face_liveness(path)
        except Exception:
            app.logger.exception("Server-side enrollment liveness model failed")
            return jsonify(status="liveness_unavailable", liveness_passed=False,
                           error="Liveness verification is temporarily unavailable. Member was not enrolled."), 503
        if not is_live:
            return jsonify(status="liveness_failed", liveness_passed=False,
                           error="Live-face check failed. Use the camera with one real face in view."), 403

        embedding = get_face_embedding(path)
        person_id = str(uuid.uuid4())
        with connect() as c:
            c.execute("""INSERT INTO people
                         (id,org_id,full_name,member_code,face_path,created_at,face_embedding,face_embedding_model)
                         VALUES(?,?,?,?,?,?,?,?)""",
                      (person_id, session["org_id"], name, member_code, path,
                       datetime.now(timezone.utc).isoformat(), json.dumps(embedding), MODEL))
        keep_enrolled_image = True
        return jsonify(status="success", liveness_passed=True, message="Live face verified. Member enrolled.",
                       member_id=person_id, antispoof_score=antispoof_score)
    except sqlite3.IntegrityError:
        return jsonify(error="That member code is already in use in this organization."), 409
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except Exception:
        app.logger.exception("Member enrollment failed")
        return jsonify(error="Could not enroll face. Use a clear, front-facing image."), 400
    finally:
        if path and not keep_enrolled_image and os.path.exists(path):
            os.remove(path)

# Basic rate limiting for attendance attempts
ATTENDANCE_ATTEMPTS = defaultdict(list)
ATTENDANCE_LIMIT = 8
ATTENDANCE_WINDOW = 60  # seconds


def attendance_rate_limited(ip):
    now = time.monotonic()
    attempts = ATTENDANCE_ATTEMPTS[ip]

    attempts[:] = [t for t in attempts if now - t < ATTENDANCE_WINDOW]

    if len(attempts) >= ATTENDANCE_LIMIT:
        return True

    attempts.append(now)
    return False
@app.post("/api/attendance")
def mark_attendance():
    ip = request.remote_addr or "unknown"
    if attendance_rate_limited(ip):
        return jsonify(error="Too many attempts. Please wait 60 seconds and try again."), 429

    org_code = (request.form.get("org_code") or "").strip().upper()
    member_code = (request.form.get("member_code") or "").strip()
    face_file = request.files.get("face")
    if not org_code or not member_code:
        return jsonify(error="Organization code and member code are required."), 400
    if not face_file or not face_file.filename:
        return jsonify(error="Face image is required."), 400

    live_path = None
    try:
        live_path = save_image(face_file)
        live_embedding = get_face_embedding(live_path)
        with connect() as c:
            person = c.execute("""SELECT p.* FROM people p JOIN organizations o ON o.id=p.org_id
                                  WHERE o.code=? AND p.member_code=?""",
                               (org_code, member_code)).fetchone()
            if not person:
                return jsonify(error="Organization code or member code not found."), 404
            enrolled_embedding, refreshed = stored_embedding_for(person)
            matched, distance = match_embedding(live_embedding, enrolled_embedding)
            if refreshed:
                c.execute("UPDATE people SET face_embedding=?, face_embedding_model=? WHERE id=?",
                          (json.dumps(enrolled_embedding), MODEL, person["id"]))
            if not matched:
                return jsonify(error="Face did not match. Please try again."), 401
            now = datetime.now(timezone.utc).isoformat()
            c.execute("INSERT INTO attendance(person_id,org_id,marked_at) VALUES(?,?,?)",
                      (person["id"], person["org_id"], now))
        return jsonify(message="Face matched. Attendance recorded.",
                       member=person["full_name"], marked_at=now)
    except Exception:
        return jsonify(error="Verification failed. Try again with good lighting."), 400
    finally:
        if live_path and os.path.exists(live_path):
            os.remove(live_path)

@app.post("/api/kiosk/identify")
def kiosk_identify():
    """Shared mobile kiosk: identify a member and alternate check-in/check-out.
    Timestamps and daily attendance boundaries use Asia/Kolkata.
    """
    org_code = (request.form.get("org_code") or "").strip().upper()
    live_path = None
    attendance_photo_path = None
    previous_attendance_photo_path = None
    keep_attendance_photo = False
    scan_started = time.perf_counter()
    try:
        live_path = save_image(request.files.get("face"))
        # Never trust the browser's green alignment indicator as proof of liveness.
        try:
            is_live, _antispoof_score = verify_face_liveness(live_path)
        except Exception:
            app.logger.exception("Server-side liveness model failed")
            return jsonify(status="liveness_unavailable", liveness_passed=False,
                           error="Liveness verification is temporarily unavailable. Attendance was not recorded."), 503
        if not is_live:
            return jsonify(status="liveness_failed", liveness_passed=False,
                           message="Live-face check failed. Remove the face from the camera and try again."), 403

        embedding_started = time.perf_counter()
        live_embedding = get_face_embedding(live_path)
        embedding_ms = (time.perf_counter() - embedding_started) * 1000
        with connect() as c:
            org = c.execute("SELECT id FROM organizations WHERE code=?", (org_code,)).fetchone()
            if not org:
                return jsonify(error="Organization code not recognized."), 404
            people = c.execute(
                "SELECT id, full_name, member_code, face_path, face_embedding, face_embedding_model FROM people WHERE org_id=?",
                (org["id"],)
            ).fetchall()

        if not people:
            return jsonify(error="No members are enrolled for this organization."), 404

        matches = []
        legacy_refreshed = 0
        # Existing records are upgraded lazily: calculate their embedding once,
        # persist it, then use fast vector comparisons on all later scans.
        with connect() as c:
            for person in people:
                try:
                    enrolled_embedding, refreshed = stored_embedding_for(person)
                    if refreshed:
                        legacy_refreshed += 1
                        c.execute("UPDATE people SET face_embedding=?, face_embedding_model=? WHERE id=?",
                                  (json.dumps(enrolled_embedding), MODEL, person["id"]))
                    ok, distance = match_embedding(live_embedding, enrolled_embedding)
                    if ok:
                        matches.append((distance, person))
                except (ValueError, TypeError, json.JSONDecodeError):
                    # Skip corrupt legacy embeddings; do not fail the whole kiosk scan.
                    continue

        if not matches:
            app.logger.info(
                "Kiosk verification timing: total_ms=%.0f live_embedding_ms=%.0f candidates=%d legacy_refreshed=%d",
                (time.perf_counter() - scan_started) * 1000, embedding_ms, len(people), legacy_refreshed
            )
            return jsonify(status="no_match", liveness_passed=True,
                           message="Live face verified, but identity was not recognized. Please try again or ask an administrator."), 200

        matches.sort(key=lambda item: item[0])
        best_distance, best = matches[0]
        if len(matches) > 1 and abs(matches[1][0] - best_distance) < 0.03:
            return jsonify(status="ambiguous", liveness_passed=True,
                           message="Live face verified, but identity is uncertain. Please try again or contact an administrator."), 200

        now = datetime.now(IST)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        now_iso = now.isoformat(timespec="seconds")

        with connect() as c:
            events = c.execute("""
                SELECT event_type, marked_at FROM attendance
                WHERE person_id=? AND org_id=? AND marked_at>=?
                ORDER BY marked_at DESC LIMIT 1
            """, (best["id"], org["id"], day_start)).fetchone()

            if events is not None:
                # A shared kiosk can see the same face in several consecutive
                # camera frames. Never let an automatic retry turn one arrival
                # into an immediate check-out.
                previous_marked = datetime.fromisoformat(events["marked_at"])
                if previous_marked.tzinfo is None:
                    previous_marked = previous_marked.replace(tzinfo=IST)
                elapsed = (now - previous_marked).total_seconds()
                if elapsed < 60:
                    return jsonify(
                        status="duplicate_scan",
                        liveness_passed=True,
                        message="Your attendance was just processed. Please step away from the camera.",
                        member=best["full_name"],
                        retry_after_seconds=max(1, math.ceil(60 - elapsed))
                    ), 200

            if events is None:
                event_type = "CHECK_IN"
            elif events["event_type"] == "CHECK_IN":
                event_type = "CHECK_OUT"
            else:
                return jsonify(status="already_completed", liveness_passed=True,
                               message="Today's check-in and check-out are already recorded.",
                               member=best["full_name"]), 200

            # Keep exactly one private attendance capture per worker: replace the previous image.
            previous = c.execute("SELECT latest_photo_path FROM people WHERE id=? AND org_id=?",
                                 (best["id"], org["id"])).fetchone()
            previous_attendance_photo_path = previous["latest_photo_path"] if previous else None
            attendance_photo_path = os.path.join(ATTENDANCE_PHOTO_DIR, uuid.uuid4().hex + ".jpg")
            shutil.copyfile(live_path, attendance_photo_path)
            c.execute("""
                INSERT INTO attendance(person_id,org_id,event_type,marked_at)
                VALUES(?,?,?,?)
            """, (best["id"], org["id"], event_type, now_iso))
            c.execute("UPDATE people SET latest_photo_path=? WHERE id=? AND org_id=?",
                      (attendance_photo_path, best["id"], org["id"]))
            keep_attendance_photo = True

        app.logger.info(
            "Kiosk verification timing: total_ms=%.0f live_embedding_ms=%.0f candidates=%d legacy_refreshed=%d",
            (time.perf_counter() - scan_started) * 1000, embedding_ms, len(people), legacy_refreshed
        )
        label = "Check-in" if event_type == "CHECK_IN" else "Check-out"
        return jsonify(status="success", liveness_passed=True, event_type=event_type, event_label=label,
                       message=f"{label} recorded successfully.",
                       member=best["full_name"], marked_at=now_iso,
                       timezone="Asia/Kolkata")
    except Exception:
        return jsonify(error="Kiosk scan failed. Check camera and lighting, then try again."), 400
    finally:
        if live_path and os.path.exists(live_path):
            os.remove(live_path)
        if attendance_photo_path and not keep_attendance_photo and os.path.exists(attendance_photo_path):
            os.remove(attendance_photo_path)
        if keep_attendance_photo and previous_attendance_photo_path:
            old_path = os.path.abspath(previous_attendance_photo_path)
            photo_root = os.path.abspath(ATTENDANCE_PHOTO_DIR)
            if os.path.commonpath([photo_root, old_path]) == photo_root and os.path.isfile(old_path):
                try:
                    os.remove(old_path)
                except OSError:
                    app.logger.exception("Could not remove the previous worker attendance photo")

@app.get("/api/admin/members/<person_id>/photo")
@admin_required
def admin_member_photo(person_id):
    with connect() as c:
        row = c.execute("SELECT face_path,latest_photo_path FROM people WHERE id=? AND org_id=?",
                        (person_id, session["org_id"])).fetchone()
    if not row or not row["face_path"]:
        return jsonify(error="Member photo not found."), 404
    root = os.path.abspath(ATTENDANCE_PHOTO_DIR if row["latest_photo_path"] else FACE_DIR)
    candidate = os.path.abspath(row["latest_photo_path"] or row["face_path"])
    if os.path.commonpath([root, candidate]) != root or not os.path.isfile(candidate):
        return jsonify(error="Member photo is unavailable."), 404
    response = send_file(candidate, mimetype="image/jpeg", max_age=0)
    response.headers["Cache-Control"] = "private, no-store"
    return response

@app.get("/api/admin/payments")
@admin_required
def admin_payments():
    with connect() as c:
        people = c.execute("""
            SELECT p.id,p.full_name,p.member_code,p.fee_paise,
                   COALESCE(SUM(pm.amount_paise),0) AS paid_paise,
                   COUNT(pm.id) AS payment_count
            FROM people p LEFT JOIN payments pm ON pm.person_id=p.id AND pm.org_id=p.org_id
            WHERE p.org_id=? GROUP BY p.id ORDER BY p.full_name COLLATE NOCASE
        """, (session["org_id"],)).fetchall()
        history = c.execute("""
            SELECT pm.id,pm.person_id,pm.amount_paise,pm.paid_at,pm.method,pm.note,
                   p.full_name,p.member_code
            FROM payments pm JOIN people p ON p.id=pm.person_id
            WHERE pm.org_id=? ORDER BY pm.paid_at DESC LIMIT 300
        """, (session["org_id"],)).fetchall()
    members=[]
    for row in people:
        item=dict(row)
        item["balance_paise"]=max(0,item["fee_paise"]-item["paid_paise"])
        item["status"]="Not set" if item["fee_paise"]==0 else ("Paid" if item["balance_paise"]==0 else ("Partially paid" if item["paid_paise"] else "Pending"))
        item["photo_url"]=url_for("admin_member_photo",person_id=item["id"])
        members.append(item)
    total_fee=sum(x["fee_paise"] for x in members)
    total_paid=sum(x["paid_paise"] for x in members)
    return jsonify(members=members,history=[dict(x) for x in history],
                   totals={"fee_paise":total_fee,"paid_paise":total_paid,
                           "balance_paise":max(0,total_fee-total_paid),
                           "paid_members":sum(1 for x in members if x["fee_paise"] and x["balance_paise"]==0),
                           "pending_members":sum(1 for x in members if x["balance_paise"]>0)})

@app.put("/api/admin/members/<person_id>/fee")
@admin_required
def set_member_fee(person_id):
    data=request.get_json(silent=True) or {}
    try:
        amount=Decimal(str(data.get("fee",""))).quantize(Decimal("0.01"))
        if not amount.is_finite() or amount < 0 or amount > Decimal("100000000"):
            raise InvalidOperation()
        fee_paise=int(amount*100)
    except (InvalidOperation,ValueError,TypeError):
        return jsonify(error="Enter a valid fee amount in rupees."),400
    with connect() as c:
        person=c.execute("SELECT id FROM people WHERE id=? AND org_id=?",
                         (person_id,session["org_id"])).fetchone()
        if not person:
            return jsonify(error="Worker not found."),404
        paid=c.execute("SELECT COALESCE(SUM(amount_paise),0) FROM payments WHERE person_id=? AND org_id=?",
                       (person_id,session["org_id"])).fetchone()[0]
        if fee_paise < paid:
            return jsonify(error="Fee cannot be lower than the amount already paid."),400
        c.execute("UPDATE people SET fee_paise=? WHERE id=? AND org_id=?",
                  (fee_paise,person_id,session["org_id"]))
    return jsonify(message="Worker fee updated.",fee_paise=fee_paise)

@app.post("/api/admin/members/<person_id>/payments")
@admin_required
def add_member_payment(person_id):
    data=request.get_json(silent=True) or {}
    try:
        amount=Decimal(str(data.get("amount",""))).quantize(Decimal("0.01"))
        if not amount.is_finite() or amount <= 0 or amount > Decimal("100000000"):
            raise InvalidOperation()
        amount_paise=int(amount*100)
    except (InvalidOperation,ValueError,TypeError):
        return jsonify(error="Enter a valid payment amount in rupees."),400
    method=(data.get("method") or "Other").strip()
    if method not in ("Cash","UPI","Bank transfer","Card","Other"):
        return jsonify(error="Choose a valid payment method."),400
    note=(data.get("note") or "").strip()[:200]
    with connect() as c:
        person=c.execute("SELECT id,fee_paise FROM people WHERE id=? AND org_id=?",
                         (person_id,session["org_id"])).fetchone()
        if not person:
            return jsonify(error="Worker not found."),404
        paid=c.execute("SELECT COALESCE(SUM(amount_paise),0) FROM payments WHERE person_id=? AND org_id=?",
                       (person_id,session["org_id"])).fetchone()[0]
        if person["fee_paise"]<=0:
            return jsonify(error="Set this worker's total fee before recording a payment."),400
        if amount_paise > person["fee_paise"]-paid:
            return jsonify(error="Payment is greater than the remaining balance."),400
        c.execute("INSERT INTO payments(person_id,org_id,amount_paise,paid_at,method,note) VALUES(?,?,?,?,?,?)",
                  (person_id,session["org_id"],amount_paise,datetime.now(IST).isoformat(timespec="seconds"),method,note))
    return jsonify(message="Payment recorded.")

@app.get("/api/admin/report")
@admin_required
def report():
    with connect() as c:
        rows = c.execute("""SELECT p.full_name,p.member_code,a.event_type,a.marked_at
                            FROM attendance a JOIN people p ON p.id=a.person_id
                            WHERE a.org_id=? ORDER BY a.marked_at DESC LIMIT 500""",
                         (session["org_id"],)).fetchall()
        count = c.execute("SELECT COUNT(*) FROM people WHERE org_id=?", (session["org_id"],)).fetchone()[0]
    return jsonify(member_count=count, records=[dict(r) for r in rows])


@app.get("/api/admin/work-hours")
@admin_required
def work_hours_report():
    """Organization-scoped daily attendance and paired work-duration report."""
    start_date = (request.args.get("start_date") or "").strip()
    end_date = (request.args.get("end_date") or "").strip()
    person_id = (request.args.get("person_id") or "").strip()
    for value in (start_date, end_date):
        if value:
            try:
                datetime.strptime(value, "%Y-%m-%d")
            except ValueError:
                return jsonify(error="Dates must use YYYY-MM-DD format."), 400
    if start_date and end_date and start_date > end_date:
        return jsonify(error="Start date must be on or before end date."), 400

    params = [session["org_id"]]
    where = ["p.org_id=?"]
    if person_id:
        where.append("p.id=?")
        params.append(person_id)

    with connect() as c:
        people = c.execute(
            "SELECT id, full_name, member_code FROM people WHERE org_id=? ORDER BY full_name",
            (session["org_id"],)
        ).fetchall()
        rows = c.execute("""
            SELECT p.id AS person_id, p.full_name, p.member_code,
                   a.event_type, a.marked_at
            FROM attendance a
            JOIN people p ON p.id=a.person_id
            WHERE """ + " AND ".join(where) + """
            ORDER BY p.full_name, a.marked_at
        """, params).fetchall()

    # Attendance timestamps from the kiosk are stored with Asia/Kolkata offsets.
    # Older records may be UTC; normalize all rows to the organization's IST day.
    grouped = {}
    for row in rows:
        try:
            stamp = datetime.fromisoformat(row["marked_at"])
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            local = stamp.astimezone(IST)
        except (TypeError, ValueError):
            continue
        local_day = local.date().isoformat()
        if start_date and local_day < start_date:
            continue
        if end_date and local_day > end_date:
            continue
        key = (row["person_id"], local_day)
        grouped.setdefault(key, []).append({
            "event_type": row["event_type"],
            "time": local.strftime("%H:%M:%S"),
            "timestamp": local
        })

    daily = []
    totals = {p["id"]: {"days_worked": 0, "completed_days": 0, "total_seconds": 0,
                        "incomplete_days": 0} for p in people}
    for (pid, day), events in sorted(grouped.items(), key=lambda item: (item[0][1], item[0][0]), reverse=True):
        events.sort(key=lambda event: event["timestamp"])
        checkins = [e for e in events if e["event_type"] == "CHECK_IN"]
        checkouts = [e for e in events if e["event_type"] == "CHECK_OUT"]
        first_in = checkins[0] if checkins else None
        last_out = checkouts[-1] if checkouts else None
        seconds = 0
        if first_in and last_out and last_out["timestamp"] > first_in["timestamp"]:
            seconds = int((last_out["timestamp"] - first_in["timestamp"]).total_seconds())
        state = "complete" if first_in and last_out else ("incomplete" if first_in or last_out else "no_check_in")
        t = totals[pid]
        if first_in:
            t["days_worked"] += 1
        if state == "complete":
            t["completed_days"] += 1
            t["total_seconds"] += seconds
        else:
            t["incomplete_days"] += 1
        person = next(p for p in people if p["id"] == pid)
        daily.append({
            "person_id": pid, "full_name": person["full_name"], "member_code": person["member_code"],
            "date": day, "check_in": first_in["time"] if first_in else None,
            "check_out": last_out["time"] if last_out else None,
            "worked_seconds": seconds, "status": state
        })

    summary = []
    for person in people:
        t = totals[person["id"]]
        if person_id and person["id"] != person_id:
            continue
        summary.append({
            "person_id": person["id"], "full_name": person["full_name"],
            "member_code": person["member_code"], **t,
            "total_hours": round(t["total_seconds"] / 3600, 2)
        })
    return jsonify(timezone="Asia/Kolkata", employees=summary, days=daily)

@app.get("/superadmin")
def super_admin_page():
    return render_template("superadmin.html")


SUPER_ADMIN_LOGIN_ATTEMPTS = defaultdict(list)


@app.post("/api/superadmin/login")
def super_admin_login():
    ip = request.remote_addr or "unknown"
    now_monotonic = time.monotonic()
    attempts = SUPER_ADMIN_LOGIN_ATTEMPTS[ip]
    attempts[:] = [stamp for stamp in attempts if now_monotonic - stamp < 300]
    if len(attempts) >= 5:
        return jsonify(error="Too many sign-in attempts. Wait five minutes and try again."), 429
    attempts.append(now_monotonic)

    configured_email = (os.environ.get("SUPER_ADMIN_EMAIL") or "").strip().lower()
    configured_password = os.environ.get("SUPER_ADMIN_PASSWORD") or ""
    if not configured_email or len(configured_password) < 16:
        return jsonify(error="Super Admin is not configured yet. Set SUPER_ADMIN_EMAIL and a strong SUPER_ADMIN_PASSWORD in Render."), 503
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    if not hmac.compare_digest(email, configured_email) or not hmac.compare_digest(password, configured_password):
        return jsonify(error="Incorrect email or password."), 401
    session.clear()
    session["super_admin"] = True
    return jsonify(message="Super Admin signed in.")


@app.post("/api/superadmin/logout")
@super_admin_required
def super_admin_logout():
    session.clear()
    return jsonify(message="Signed out.")


@app.get("/api/superadmin/stats")
@super_admin_required
def super_admin_stats():
    now = datetime.now(IST)
    with connect() as c:
        totals = c.execute("""
            SELECT
              (SELECT COUNT(*) FROM organizations) AS organizations,
              (SELECT COUNT(*) FROM people) AS members,
              (SELECT COUNT(*) FROM attendance) AS attendance_records,
              (SELECT COUNT(*) FROM organizations WHERE substr(created_at,1,7)=?) AS new_this_month
        """, (now.strftime("%Y-%m"),)).fetchone()
        orgs = c.execute("""
            SELECT o.id, o.name, o.code, o.created_at, ad.email AS admin_email,
                   COUNT(DISTINCT p.id) AS member_count,
                   COUNT(DISTINCT a.id) AS attendance_count,
                   MAX(a.marked_at) AS last_activity
            FROM organizations o
            LEFT JOIN admins ad ON ad.org_id=o.id
            LEFT JOIN people p ON p.org_id=o.id
            LEFT JOIN attendance a ON a.org_id=o.id
            GROUP BY o.id, o.name, o.code, o.created_at, ad.email
            ORDER BY o.created_at DESC
            LIMIT 100
        """).fetchall()
        first_month = (now.replace(day=1) - __import__("datetime").timedelta(days=150)).strftime("%Y-%m")
        growth = c.execute("""
            SELECT substr(created_at,1,7) AS month, COUNT(*) AS count
            FROM organizations
            WHERE substr(created_at,1,7) >= ?
            GROUP BY substr(created_at,1,7)
            ORDER BY month
        """, (first_month,)).fetchall()
    return jsonify(
        totals=dict(totals),
        organizations=[dict(row) for row in orgs],
        growth=[dict(row) for row in growth],
        timezone="Asia/Kolkata",
        generated_at=now.isoformat(),
        organizations_limit=100
    )


@app.get("/api/superadmin/organizations/<org_id>")
@super_admin_required
def super_admin_organization_detail(org_id):
    """Expose contact, member and attendance data, never biometric material."""
    with connect() as c:
        org = c.execute("""SELECT o.id,o.name,o.code,o.created_at,ad.email AS admin_email
                           FROM organizations o LEFT JOIN admins ad ON ad.org_id=o.id
                           WHERE o.id=?""", (org_id,)).fetchone()
        if not org:
            return jsonify(error="Organisation not found."), 404
        members = c.execute("""SELECT p.id,p.full_name,p.member_code,p.created_at,
                                      COUNT(a.id) AS attendance_count,MAX(a.marked_at) AS last_activity
                               FROM people p LEFT JOIN attendance a
                                 ON a.person_id=p.id AND a.org_id=p.org_id
                               WHERE p.org_id=?
                               GROUP BY p.id,p.full_name,p.member_code,p.created_at
                               ORDER BY p.full_name COLLATE NOCASE""", (org_id,)).fetchall()
        events = c.execute("""SELECT person_id,event_type,marked_at FROM attendance
                              WHERE org_id=? ORDER BY marked_at DESC LIMIT 1000""", (org_id,)).fetchall()
    by_person = {}
    for event in events:
        by_person.setdefault(event["person_id"], []).append({
            "event_type": event["event_type"], "marked_at": event["marked_at"]
        })
    result_members = []
    for member in members:
        item = dict(member)
        item["attendance_records"] = by_person.get(member["id"], [])
        result_members.append(item)
    return jsonify(organization=dict(org), members=result_members)


@app.delete("/api/superadmin/organizations/<org_id>")
@super_admin_required
def super_admin_delete_organization(org_id):
    """Permanently delete one organisation and all linked records and files."""
    data = request.get_json(silent=True) or {}
    confirm_name = (data.get("confirm_name") or "").strip()
    with connect() as c:
        org = c.execute("SELECT id,name,logo_filename FROM organizations WHERE id=?",
                        (org_id,)).fetchone()
        if not org:
            return jsonify(error="Organisation not found."), 404
        if confirm_name != org["name"]:
            return jsonify(error="The organisation name confirmation does not match."), 400
        member_files = [(r["face_path"], r["latest_photo_path"]) for r in c.execute(
            "SELECT face_path,latest_photo_path FROM people WHERE org_id=?", (org_id,)).fetchall()]
        logo_filename = org["logo_filename"]
        # Foreign-key cascades delete the admin, members and attendance rows.
        c.execute("DELETE FROM organizations WHERE id=?", (org_id,))

    # Delete only files inside the application's own managed directories.
    for face_path, latest_photo_path in member_files:
        for stored_path, managed_dir in ((face_path, FACE_DIR), (latest_photo_path, ATTENDANCE_PHOTO_DIR)):
            if not stored_path:
                continue
            candidate = os.path.abspath(stored_path)
            root = os.path.abspath(managed_dir)
            if os.path.commonpath([root, candidate]) == root and os.path.isfile(candidate):
                try:
                    os.remove(candidate)
                except OSError:
                    app.logger.exception("Could not remove an organisation member photo")
    if logo_filename:
        candidate = os.path.abspath(os.path.join(LOGO_DIR, os.path.basename(logo_filename)))
        if os.path.commonpath([LOGO_DIR, candidate]) == LOGO_DIR and os.path.isfile(candidate):
            try:
                os.remove(candidate)
            except OSError:
                app.logger.exception("Could not remove an organisation logo")
    return jsonify(message="Organisation and all associated member and attendance records were permanently deleted.")


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
    response.headers.setdefault("X-Frame-Options", "DENY")
    if request.is_secure:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response

@app.get("/health")
def health():
    return jsonify(status="ok")


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5000, debug=False)


