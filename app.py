import math
import os
import secrets
import time

from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    has_request_context,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask.sessions import SecureCookieSessionInterface
from flask_login import (
    LoginManager,
    UserMixin,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect, text
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _load_secret_key():
    """Chave de sessão sem valor fixo no código.

    Ordem: variável de ambiente SECRET_KEY; senão, arquivo local
    `.secret_key` ao lado do app.py (fora do Git, permissão 0600),
    gerado uma única vez com chave forte. Assim a publicação não
    derruba o site se a variável não estiver configurada no servidor,
    e as sessões sobrevivem a reloads. Se o arquivo sumir, só as
    sessões abertas caem; ninguém perde a senha.
    """
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key:
        return env_key

    key_path = os.environ.get(
        "SECRET_KEY_FILE", os.path.join(BASE_DIR, ".secret_key")
    )
    try:
        with open(key_path, "r", encoding="utf-8") as fh:
            saved = fh.read().strip()
        if len(saved) >= 32:
            return saved
    except OSError:
        pass

    new_key = secrets.token_hex(32)
    try:
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        # Outro processo gerou primeiro; usa a chave dele.
        with open(key_path, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError as exc:
        raise RuntimeError(
            "Não foi possível guardar a chave de sessão. Defina a "
            "variável de ambiente SECRET_KEY ou libere escrita em "
            f"{key_path}."
        ) from exc
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(new_key)
    return new_key


class _AdaptiveSessionInterface(SecureCookieSessionInterface):
    """Cookie Secure só quando a requisição chega por HTTPS.

    Em produção (PythonAnywhere com HTTPS) o cookie vai marcado
    Secure; rodando local em HTTP o login continua funcionando.
    SESSION_COOKIE_SECURE=1 força o Secure sempre.
    """

    def get_cookie_secure(self, app):
        forced = os.environ.get("SESSION_COOKIE_SECURE", "").strip().lower()
        if forced in ("1", "true", "sim"):
            return True
        if has_request_context():
            return request.is_secure
        return bool(app.config.get("SESSION_COOKIE_SECURE"))


app = Flask(__name__)
app.session_interface = _AdaptiveSessionInterface()
app.config["SECRET_KEY"] = _load_secret_key()
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
    "DATABASE_URL", "sqlite:///adega.db"
)
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"connect_args": {"timeout": 20}}
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["REMEMBER_COOKIE_HTTPONLY"] = True
app.config["REMEMBER_COOKIE_SAMESITE"] = "Lax"
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message = "Faça login para acessar esta página."


# --- Modelos ---
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    # Nullable: bancos antigos (antes do PIN) migram sem apagar o
    # usuário; ele cadastra o PIN depois de entrar com a senha.
    recovery_pin = db.Column(db.String(255), nullable=True)


class DashboardState(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id"), unique=True, nullable=False
    )
    fat = db.Column(db.Float, default=0.0)
    socios = db.Column(db.Integer, default=0)
    base_esc = db.Column(db.Float, default=0.0)
    base_cax = db.Column(db.Float, default=0.0)
    base_rep = db.Column(db.Float, default=0.0)
    q_esc = db.Column(db.Integer, default=0)
    q_cax = db.Column(db.Integer, default=0)
    q_rep = db.Column(db.Integer, default=0)
    agua = db.Column(db.Float, default=0.0)
    energia = db.Column(db.Float, default=0.0)
    combustivel = db.Column(db.Float, default=0.0)
    aluguel = db.Column(db.Float, default=0.0)
    escala = db.Column(db.String(10), default="5x2")


def _migrate_missing_columns():
    """Adiciona colunas que faltam em bancos antigos, sem apagar dados.

    `db.create_all()` cria tabelas novas, mas não altera tabela
    existente. Um banco anterior ao PIN (ou aos custos fixos) quebraria
    o login; aqui cada coluna do modelo que não existe na tabela é
    criada com ALTER TABLE, preservando todas as linhas.
    """
    inspector = inspect(db.engine)
    preparer = db.engine.dialect.identifier_preparer
    with db.engine.begin() as conn:
        for model in (User, DashboardState):
            table = model.__tablename__
            if not inspector.has_table(table):
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for column in model.__table__.columns:
                if column.name in existing:
                    continue
                col_type = column.type.compile(dialect=db.engine.dialect)
                conn.execute(
                    text(
                        f"ALTER TABLE {preparer.quote(table)} "
                        f"ADD COLUMN {preparer.quote(column.name)} {col_type}"
                    )
                )


with app.app_context():
    db.create_all()
    _migrate_missing_columns()


@login_manager.user_loader
def load_user(user_id):
    try:
        return db.session.get(User, int(user_id))
    except (TypeError, ValueError):
        return None


# --- CSRF ---
def _csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


@app.context_processor
def _inject_csrf():
    return {"csrf_token": _csrf_token}


@app.before_request
def _check_csrf():
    if request.method != "POST":
        return None
    # API sem login cai no @login_required (redirect), não no CSRF.
    if request.path.startswith("/api/") and not current_user.is_authenticated:
        return None
    expected = session.get("_csrf_token", "")
    sent = (
        request.headers.get("X-CSRFToken")
        or request.headers.get("X-CSRF-Token")
        or request.form.get("csrf_token", "")
    )
    if not expected or not sent or not secrets.compare_digest(expected, sent):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Sessão expirada. Recarregue a página."}), 400
        abort(400, "Sessão expirada. Volte e tente de novo.")
    return None


# --- Limite de tentativas (login e PIN) ---
# Em memória, por processo: simples e sem dependência nova. No
# PythonAnywhere gratuito (um worker) cobre o uso real; um reload
# zera os bloqueios, o que é aceitável para esta escala.
_MAX_FAILURES = 5
_BLOCK_SECONDS = 15 * 60
_failures = {}


def _attempt_key(scope, username):
    return (scope, (username or "").strip().lower(), request.remote_addr or "")


def _blocked_seconds(key):
    entry = _failures.get(key)
    if not entry:
        return 0
    remaining = entry.get("blocked_until", 0) - time.time()
    return int(remaining) if remaining > 0 else 0


def _record_failure(key):
    now = time.time()
    entry = _failures.setdefault(key, {"count": 0, "blocked_until": 0})
    entry["count"] += 1
    if entry["count"] >= _MAX_FAILURES:
        entry["blocked_until"] = now + _BLOCK_SECONDS
        entry["count"] = 0


def _clear_failures(key):
    _failures.pop(key, None)


def _block_message(seconds):
    minutes = max(1, math.ceil(seconds / 60))
    return (
        "Muitas tentativas erradas. Aguarde "
        f"{minutes} minuto(s) e tente de novo."
    )


MIN_PASSWORD_LEN = 8


def _password_error(password):
    if not password or len(password) < MIN_PASSWORD_LEN:
        return f"A senha deve ter pelo menos {MIN_PASSWORD_LEN} caracteres."
    return None


def _pin_error(pin):
    if not pin or len(pin) != 6 or not pin.isdigit():
        return "O PIN de recuperação deve ter exatamente 6 dígitos numéricos."
    return None


# --- Rotas ---
@app.route("/")
@login_required
def index():
    return render_template(
        "index.html", user_has_pin=bool(current_user.recovery_pin)
    )


@app.route("/login", methods=["GET", "POST"])
def login():
    user_exists = User.query.first() is not None

    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""

        if not user_exists:
            pin = request.form.get("pin") or ""
            error = _pin_error(pin) or _password_error(password)
            if not username:
                error = "Informe um nome de usuário."
            if error:
                flash(error)
                return render_template("login.html", user_exists=user_exists)
            new_user = User(
                username=username,
                password=generate_password_hash(password),
                recovery_pin=generate_password_hash(pin),
            )
            db.session.add(new_user)
            db.session.commit()
            session.pop("_csrf_token", None)
            login_user(new_user)
            return redirect(url_for("index"))

        key = _attempt_key("login", username)
        blocked = _blocked_seconds(key)
        if blocked:
            flash(_block_message(blocked))
            return render_template("login.html", user_exists=user_exists), 429

        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password, password):
            _clear_failures(key)
            session.pop("_csrf_token", None)
            login_user(user)
            return redirect(url_for("index"))

        _record_failure(key)
        blocked = _blocked_seconds(key)
        if blocked:
            flash(_block_message(blocked))
            return render_template("login.html", user_exists=user_exists), 429
        flash("Usuário ou senha inválidos")

    return render_template("login.html", user_exists=user_exists)


@app.route("/reset-password", methods=["GET", "POST"])
def reset_password():
    if User.query.first() is None:
        return redirect(url_for("login"))

    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        pin = request.form.get("pin") or ""
        new_password = request.form.get("new_password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        key = _attempt_key("reset", username)
        blocked = _blocked_seconds(key)
        if blocked:
            flash(_block_message(blocked))
            return render_template("reset_password.html"), 429

        if new_password != confirm_password:
            flash("As senhas não coincidem.")
            return render_template("reset_password.html")
        error = _password_error(new_password)
        if error:
            flash(error)
            return render_template("reset_password.html")

        user = User.query.filter_by(username=username).first()
        if user and not user.recovery_pin:
            flash(
                "Este usuário ainda não tem PIN de recuperação cadastrado. "
                "Entre com a senha atual e cadastre o PIN no painel."
            )
            return render_template("reset_password.html")
        if user and check_password_hash(user.recovery_pin, pin):
            _clear_failures(key)
            user.password = generate_password_hash(new_password)
            db.session.commit()
            flash("Senha alterada com sucesso! Faça login com a nova senha.")
            return redirect(url_for("login"))

        _record_failure(key)
        blocked = _blocked_seconds(key)
        if blocked:
            flash(_block_message(blocked))
            return render_template("reset_password.html"), 429
        flash("Usuário ou PIN de recuperação inválidos.")

    return render_template("reset_password.html")


@app.route("/set-recovery-pin", methods=["POST"])
@login_required
def set_recovery_pin():
    """Cadastra/troca o PIN de quem entrou com a senha atual.

    É o caminho de saída para usuário migrado de banco antigo, que
    chegou sem PIN: ele entra com a senha e define o PIN aqui.
    """
    password = request.form.get("password") or ""
    pin = request.form.get("pin") or ""
    error = _pin_error(pin)
    if error:
        flash(error)
    elif not check_password_hash(current_user.password, password):
        flash("Senha atual incorreta. O PIN não foi alterado.")
    else:
        current_user.recovery_pin = generate_password_hash(pin)
        db.session.commit()
        flash("PIN de recuperação cadastrado com sucesso.")
    return redirect(url_for("index"))


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    session.pop("_csrf_token", None)
    return redirect(url_for("login"))


def _get_or_create_state():
    state = DashboardState.query.filter_by(user_id=current_user.id).first()
    if not state:
        state = DashboardState(user_id=current_user.id)
        db.session.add(state)
        db.session.commit()
    return state


@app.route("/api/get_data", methods=["GET"])
@login_required
def get_data():
    state = _get_or_create_state()
    fields = (
        "fat", "socios", "base_esc", "base_cax", "base_rep",
        "q_esc", "q_cax", "q_rep", "agua", "energia",
        "combustivel", "aluguel", "escala",
    )
    data = {f: getattr(state, f) or 0 for f in fields}
    data["escala"] = state.escala or "5x2"
    return jsonify(data)


# Faixas sãs: dinheiro até R$ 100 milhões, sócios até 1.000,
# colaboradores por categoria até 10.000. Fora disso é erro de
# digitação ou abuso, não dado real de adega.
_MONEY_FIELDS = (
    "fat", "base_esc", "base_cax", "base_rep",
    "agua", "energia", "combustivel", "aluguel",
)
_INT_FIELDS = {"socios": 1000, "q_esc": 10000, "q_cax": 10000, "q_rep": 10000}
_MAX_MONEY = 100_000_000


def _validate_payload(data):
    """Retorna (valores, erro). Erro vira 400 claro, nunca 500."""
    if not isinstance(data, dict):
        return None, "Dados inválidos: esperado um objeto JSON."
    values = {}
    for field in _MONEY_FIELDS:
        raw = data.get(field, 0)
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            return None, f"Campo '{field}' deve ser um número."
        if not math.isfinite(raw) or raw < 0 or raw > _MAX_MONEY:
            return None, f"Campo '{field}' fora da faixa permitida."
        values[field] = float(raw)
    for field, maximum in _INT_FIELDS.items():
        raw = data.get(field, 0)
        if isinstance(raw, bool) or not isinstance(raw, int):
            # Aceita 3.0 vindo de JSON, recusa 3.5 e texto.
            if isinstance(raw, float) and raw.is_integer():
                raw = int(raw)
            else:
                return None, f"Campo '{field}' deve ser um número inteiro."
        if raw < 0 or raw > maximum:
            return None, f"Campo '{field}' fora da faixa permitida."
        values[field] = int(raw)
    escala = data.get("escala", "5x2")
    if escala not in ("5x2", "6x1", "sem"):
        return None, "Campo 'escala' inválido."
    values["escala"] = escala
    return values, None


@app.route("/api/save_data", methods=["POST"])
@login_required
def save_data():
    values, error = _validate_payload(request.get_json(silent=True))
    if error:
        return jsonify({"error": error}), 400
    state = _get_or_create_state()
    for field, value in values.items():
        setattr(state, field, value)
    db.session.commit()
    return jsonify({"status": "success"})


@app.route("/api/clear_data", methods=["POST"])
@login_required
def clear_data():
    state = _get_or_create_state()
    for field in _MONEY_FIELDS:
        setattr(state, field, 0.0)
    for field in _INT_FIELDS:
        setattr(state, field, 0)
    db.session.commit()
    return jsonify({"status": "success"})


if __name__ == "__main__":
    debug = os.environ.get("FLASK_DEBUG", "").strip().lower() in (
        "1", "true", "sim",
    )
    app.run(
        debug=debug,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5000")),
    )
