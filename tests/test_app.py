"""Ciclo completo com banco fictício descartável.

Rodar da raiz do repositório:  python tests/test_app.py
Não usa dados reais nem toca em produção: o banco é um arquivo
temporário criado e apagado pelo próprio teste.
"""

import os
import re
import sqlite3
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_tmp = tempfile.mkdtemp(prefix="adega-teste-")
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(_tmp, "teste.db")
os.environ["SECRET_KEY"] = "chave-so-para-teste-local-1234567890"

import app as adega  # noqa: E402

client = adega.app.test_client()
_passed = []


def check(name, condition, detail=""):
    status = "OK  " if condition else "FALHA"
    print(f"[{status}] {name}" + (f" ({detail})" if detail and not condition else ""))
    if not condition:
        raise AssertionError(name)
    _passed.append(name)


def csrf_from(html):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "csrf_token não encontrado na página"
    return match.group(1)


def get_csrf(path="/login"):
    return csrf_from(client.get(path).get_data(as_text=True))


# --- Sem login, tudo recusa ---
check("painel sem login redireciona", client.get("/").status_code == 302)
check("api get_data sem login recusa", client.get("/api/get_data").status_code == 302)
check(
    "api save_data sem login recusa",
    client.post("/api/save_data", json={}).status_code == 302,
)
check(
    "api clear_data sem login recusa",
    client.post("/api/clear_data").status_code == 302,
)

# --- Primeira configuração ---
html = client.get("/login").get_data(as_text=True)
check("login usa tema.css único", "css/tema.css" in html)
check("login sem CSS embutido", "<style" not in html and "style=" not in html)
check("primeira configuração aparece", "primeira configuração" in html.lower())

resp = client.post(
    "/login", data={"username": "admin", "password": "senha1234", "pin": "123456"}
)
check("POST sem CSRF é recusado (400)", resp.status_code == 400)

resp = client.post(
    "/login",
    data={
        "csrf_token": get_csrf(),
        "username": "admin",
        "password": "curta",
        "pin": "123456",
    },
)
check(
    "senha com menos de 8 é recusada",
    resp.status_code == 200 and "pelo menos 8" in resp.get_data(as_text=True),
)

resp = client.post(
    "/login",
    data={
        "csrf_token": get_csrf(),
        "username": "admin",
        "password": "senha1234",
        "pin": "12345",
    },
)
check("PIN com 5 dígitos é recusado", resp.status_code == 200)

resp = client.post(
    "/login",
    data={
        "csrf_token": get_csrf(),
        "username": "admin",
        "password": "senha1234",
        "pin": "123456",
    },
)
check("primeira configuração cria admin e entra", resp.status_code == 302)

html = client.get("/").get_data(as_text=True)
check("painel renderiza com tema.css", "css/tema.css" in html)
check("painel sem estilo inline", "style=" not in html)
check("campos de dinheiro com teclado decimal", html.count('inputmode="decimal"') == 8)
check("tabela com rolagem contida", "table-wrap" in html)
check("quem já tem PIN não vê cadastro de PIN", "Cadastre seu PIN" not in html)
meta = re.search(r'name="csrf-token" content="([^"]+)"', html)
check("painel expõe token CSRF para o JS", bool(meta))
token = meta.group(1)

# --- Salvar / ler / limpar ---
data = client.get("/api/get_data").get_json()
check("dados começam zerados", data["fat"] == 0 and data["socios"] == 0)

payload = {
    "fat": 50000, "socios": 2, "base_esc": 3500, "base_cax": 2200,
    "base_rep": 1800, "q_esc": 1, "q_cax": 2, "q_rep": 3,
    "agua": 300, "energia": 900, "combustivel": 1200, "aluguel": 4000,
}
resp = client.post("/api/save_data", json=payload)
check("save_data sem CSRF é recusado (400)", resp.status_code == 400)

resp = client.post(
    "/api/save_data", json=payload, headers={"X-CSRFToken": token}
)
check("save_data válido salva", resp.status_code == 200)
resp = client.post("/api/save_data", json=dict(payload, escala="6x1"), headers={"X-CSRFToken": token})
data = client.get("/api/get_data").get_json()
check("escala 6x1 salva e volta", resp.status_code == 200 and data.get("escala") == "6x1")
data = client.get("/api/get_data").get_json()
check(
    "dados lidos conferem",
    data["fat"] == 50000 and data["q_rep"] == 3 and data["aluguel"] == 4000,
)

for name, bad in [
    ("negativo", dict(payload, fat=-1)),
    ("escala inválida", dict(payload, escala="4x3")),
    ("texto", dict(payload, fat="cinquenta mil")),
    ("absurdo", dict(payload, fat=10**15)),
    ("booleano", dict(payload, socios=True)),
    ("sócios fracionado", dict(payload, socios=1.5)),
    ("colaboradores negativos", dict(payload, q_esc=-2)),
]:
    resp = client.post(
        "/api/save_data", json=bad, headers={"X-CSRFToken": token}
    )
    check(f"save_data inválido recusado: {name}", resp.status_code == 400)

resp = client.post(
    "/api/save_data", data="não é json",
    content_type="application/json", headers={"X-CSRFToken": token},
)
check("save_data sem JSON válido recusado", resp.status_code == 400)
data = client.get("/api/get_data").get_json()
check("valor inválido não gravou por cima", data["fat"] == 50000)

resp = client.post("/api/clear_data", headers={"X-CSRFToken": token})
check("clear_data limpa", resp.status_code == 200)
data = client.get("/api/get_data").get_json()
check("depois de limpar está zerado", data["fat"] == 0 and data["q_cax"] == 0)

# --- Logout, login errado e limite de tentativas ---
resp = client.post("/logout", data={"csrf_token": csrf_from(html)})
check("logout por POST funciona", resp.status_code == 302)
check("logout por GET não existe mais", client.get("/logout").status_code in (302, 405))

for i in range(4):
    resp = client.post(
        "/login",
        data={"csrf_token": get_csrf(), "username": "admin", "password": "errada123"},
    )
    check(f"login errado {i + 1} recusado", resp.status_code == 200)
resp = client.post(
    "/login",
    data={"csrf_token": get_csrf(), "username": "admin", "password": "errada123"},
)
check("5ª falha bloqueia (429)", resp.status_code == 429)
resp = client.post(
    "/login",
    data={"csrf_token": get_csrf(), "username": "admin", "password": "senha1234"},
)
check("bloqueado nem com a senha certa", resp.status_code == 429)
adega._failures.clear()  # simula o fim dos 15 minutos

resp = client.post(
    "/login",
    data={"csrf_token": get_csrf(), "username": "admin", "password": "senha1234"},
)
check("login certo entra", resp.status_code == 302)
client.post("/logout", data={"csrf_token": csrf_from(client.get("/").get_data(as_text=True))})

# --- Reset com PIN ---
html = client.get("/reset-password").get_data(as_text=True)
check("reset usa tema.css único", "css/tema.css" in html and "<style" not in html)

resp = client.post(
    "/reset-password",
    data={
        "csrf_token": get_csrf("/reset-password"), "username": "admin",
        "pin": "999999", "new_password": "novaSenha1",
        "confirm_password": "novaSenha1",
    },
)
check("reset com PIN errado recusado", resp.status_code == 200)

resp = client.post(
    "/reset-password",
    data={
        "csrf_token": get_csrf("/reset-password"), "username": "admin",
        "pin": "123456", "new_password": "curta", "confirm_password": "curta",
    },
)
check("reset com senha curta recusado", resp.status_code == 200)

resp = client.post(
    "/reset-password",
    data={
        "csrf_token": get_csrf("/reset-password"), "username": "admin",
        "pin": "123456", "new_password": "novaSenha1",
        "confirm_password": "novaSenha1",
    },
)
check("reset com PIN certo troca a senha", resp.status_code == 302)

resp = client.post(
    "/login",
    data={"csrf_token": get_csrf(), "username": "admin", "password": "senha1234"},
)
check("senha antiga não entra mais", resp.status_code == 200)
resp = client.post(
    "/login",
    data={"csrf_token": get_csrf(), "username": "admin", "password": "novaSenha1"},
)
check("senha nova entra", resp.status_code == 302)

# --- Banco antigo sem recovery_pin migra sem perder o usuário ---
old_dir = tempfile.mkdtemp(prefix="adega-antigo-")
old_db = os.path.join(old_dir, "antigo.db")
conn = sqlite3.connect(old_db)
conn.execute(
    "CREATE TABLE user (id INTEGER PRIMARY KEY, username VARCHAR(80) "
    "UNIQUE NOT NULL, password VARCHAR(120) NOT NULL)"
)
conn.execute(
    "CREATE TABLE dashboard_state (id INTEGER PRIMARY KEY, "
    "user_id INTEGER UNIQUE NOT NULL, fat FLOAT, socios INTEGER)"
)
conn.commit()
conn.close()

script = r"""
import os, re, sqlite3, sys
sys.path.insert(0, os.environ["ADEGA_ROOT"])
from werkzeug.security import generate_password_hash
conn = sqlite3.connect(os.environ["OLD_DB_PATH"])
conn.execute("INSERT INTO user (username, password) VALUES (?, ?)",
             ("dono", generate_password_hash("senhaAntiga1")))
conn.execute("INSERT INTO dashboard_state (user_id, fat, socios) VALUES (1, 12345, 1)")
conn.commit(); conn.close()

import app as adega
cols = [r[1] for r in sqlite3.connect(os.environ["OLD_DB_PATH"])
        .execute("PRAGMA table_info(user)")]
assert "recovery_pin" in cols, cols
c = adega.app.test_client()
def csrf(path):
    html = c.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1), html

# Reset antes de cadastrar PIN: mensagem clara, sem quebrar
resp = c.post("/reset-password", data={
    "csrf_token": csrf("/reset-password")[0], "username": "dono",
    "pin": "123456", "new_password": "outraSenha1",
    "confirm_password": "outraSenha1"})
assert "ainda não tem PIN" in resp.get_data(as_text=True)

resp = c.post("/login", data={
    "csrf_token": csrf("/login")[0], "username": "dono",
    "password": "senhaAntiga1"})
assert resp.status_code == 302, resp.status_code
token, html = csrf("/")
assert "Cadastre seu PIN" in html
data = c.get("/api/get_data").get_json()
assert data["fat"] == 12345, data  # dado antigo preservado

resp = c.post("/set-recovery-pin", data={
    "csrf_token": token, "password": "senhaAntiga1", "pin": "654321"})
assert resp.status_code == 302
token, html = csrf("/")
assert "Cadastre seu PIN" not in html
c.post("/logout", data={"csrf_token": token})
resp = c.post("/reset-password", data={
    "csrf_token": csrf("/reset-password")[0], "username": "dono",
    "pin": "654321", "new_password": "senhaNova22",
    "confirm_password": "senhaNova22"})
assert resp.status_code == 302, resp.status_code
print("migração ok")
"""
env = dict(
    os.environ,
    ADEGA_ROOT=ROOT,
    OLD_DB_PATH=old_db,
    DATABASE_URL="sqlite:///" + old_db,
    SECRET_KEY="chave-so-para-teste-local-1234567890",
)
proc = subprocess.run(
    [sys.executable, "-c", script], env=env, capture_output=True, text=True
)
check(
    "banco antigo migra, preserva usuário/dados e cadastra PIN",
    proc.returncode == 0 and "migração ok" in proc.stdout,
    proc.stdout + proc.stderr,
)

# --- Arquivos do tema ---
check(
    "styles.css e bg.png removidos",
    not os.path.exists(os.path.join(ROOT, "static/css/styles.css"))
    and not os.path.exists(os.path.join(ROOT, "static/bg.png")),
)
tema = open(os.path.join(ROOT, "static/css/tema.css"), encoding="utf-8").read()
check(
    "tema sem blur/foto/vidro",
    "backdrop-filter" not in tema and "bg.png" not in tema,
)
check("celular: 1 coluna em tela estreita", "@media (max-width: 720px)" in tema)

# --- Cookie reforçado em HTTPS ---
https_client = adega.app.test_client()
resp = https_client.get("/login", base_url="https://exemplo.local")
cookie = resp.headers.get("Set-Cookie", "")
check(
    "cookie HttpOnly + SameSite=Lax + Secure em HTTPS",
    "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Secure" in cookie,
    cookie,
)

# --- SECRET_KEY sem ambiente: gera arquivo local 0600 e reaproveita ---
key_dir = tempfile.mkdtemp(prefix="adega-chave-")
key_path = os.path.join(key_dir, ".secret_key")
script_key = r"""
import os, stat, sys
sys.path.insert(0, os.environ["ADEGA_ROOT"])
import app as adega
mode = stat.S_IMODE(os.stat(os.environ["SECRET_KEY_FILE"]).st_mode)
assert mode == 0o600, oct(mode)
assert len(adega.app.config["SECRET_KEY"]) >= 32
print("chave ok")
"""
env_key = {
    k: v for k, v in os.environ.items() if k != "SECRET_KEY"
}
env_key.update(
    ADEGA_ROOT=ROOT,
    SECRET_KEY_FILE=key_path,
    DATABASE_URL="sqlite:///" + os.path.join(key_dir, "chave.db"),
)
for rodada in (1, 2):
    proc = subprocess.run(
        [sys.executable, "-c", script_key],
        env=env_key, capture_output=True, text=True,
    )
    check(
        f"SECRET_KEY gerada em arquivo 0600 e reaproveitada (rodada {rodada})",
        proc.returncode == 0 and "chave ok" in proc.stdout,
        proc.stdout + proc.stderr,
    )

print(f"\n{len(_passed)} verificações passaram.")
