from contextlib import contextmanager
from pathlib import Path
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from urllib.parse import quote

from fastapi import Cookie, Depends, FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

ROOT = Path(__file__).parent
DATABASE = os.getenv("VAULT_DB", str(ROOT / "vault.sqlite3"))
LIMIT = 5 * 1024 * 1024
app = FastAPI(title="Полка — файловое хранилище", version="1.0")


@contextmanager
def database():
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


with database() as db:
    db.executescript((ROOT / "schema.sql").read_text())


def password_digest(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600000)


def filename(value):
    value = value.strip()
    if not 1 <= len(value) <= 120 or any(ord(c) < 32 or c in '/\\' for c in value):
        raise HTTPException(422, "Введите имя длиной до 120 символов без разделителей пути")
    return value


def owner(session: str = Cookie(default="")):
    with database() as db:
        row = db.execute("SELECT owner FROM sessions WHERE token=? AND expires>?",
                         (hashlib.sha256(session.encode()).hexdigest(), time.time())).fetchone()
    if row is None:
        raise HTTPException(401, "Войдите в аккаунт")
    return row[0]


class Credentials(BaseModel):
    login: str
    password: str


class Rename(BaseModel):
    name: str


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(ROOT / "index.html")


@app.post("/api/register", status_code=201)
def register(data: Credentials):
    login = data.login.strip().lower()
    if not 3 <= len(login) <= 40 or not 8 <= len(data.password) <= 128:
        raise HTTPException(422, "Логин — 3–40 символов, пароль — 8–128")
    salt = secrets.token_bytes(16)
    try:
        with database() as db:
            db.execute("INSERT INTO users(login,salt,digest) VALUES(?,?,?)",
                       (login, salt, password_digest(data.password, salt)))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Логин занят")
    return {"login": login}


@app.post("/api/login")
def login(data: Credentials, response: Response):
    with database() as db:
        row = db.execute("SELECT * FROM users WHERE login=?", (data.login.strip().lower(),)).fetchone()
        if not row or not hmac.compare_digest(row["digest"], password_digest(data.password, row["salt"])):
            raise HTTPException(401, "Проверьте логин и пароль")
        token = secrets.token_urlsafe(32)
        db.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
        db.execute("INSERT INTO sessions VALUES(?,?,?)",
                   (hashlib.sha256(token.encode()).hexdigest(), row["id"], int(time.time()) + 28800))
    response.set_cookie("session", token, httponly=True, samesite="strict", max_age=28800,
                        secure=os.getenv("VAULT_HTTPS") == "1")
    return {"login": row["login"]}


@app.post("/api/logout")
def logout(response: Response, session: str = Cookie(default="")):
    with database() as db:
        db.execute("DELETE FROM sessions WHERE token=?", (hashlib.sha256(session.encode()).hexdigest(),))
    response.delete_cookie("session")
    return {"ok": True}


@app.get("/api/files")
def catalog(q: str = "", page: int = 1, user: int = Depends(owner)):
    with database() as db:
        db.create_function("fold", 1, str.casefold)
        condition = " FROM files WHERE owner=? AND instr(fold(name),?)>0"
        args = (user, q.casefold())
        total = db.execute("SELECT count(*)" + condition, args).fetchone()[0]
        page = max(1, min(page, (total + 9) // 10))
        rows = db.execute("SELECT id,name,length(content) AS size,uploaded" + condition +
                          " ORDER BY id DESC LIMIT 10 OFFSET ?", (*args, (page-1)*10))
        return {"items": [dict(row) for row in rows], "total": total, "page": page}


@app.post("/api/files", status_code=201)
def upload(file: UploadFile = File(), user: int = Depends(owner)):
    name = filename(file.filename or "")
    content = file.file.read(LIMIT + 1)
    if len(content) > LIMIT:
        raise HTTPException(413, "Один файл может занимать до 5 МиБ")
    try:
        with database() as db:
            result = db.execute("INSERT INTO files(owner,name,content) VALUES(?,?,?)", (user,name,content))
            return {"id": result.lastrowid}
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Файл с таким именем уже есть")


@app.get("/api/files/{key}")
def download(key: int, user: int = Depends(owner)):
    with database() as db:
        row = db.execute("SELECT name,content FROM files WHERE id=? AND owner=?", (key,user)).fetchone()
    if row is None:
        raise HTTPException(404, "Файл не найден")
    return Response(row["content"], media_type="application/octet-stream", headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(row["name"], safe=""),
        "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@app.patch("/api/files/{key}")
def rename(key: int, data: Rename, user: int = Depends(owner)):
    try:
        with database() as db:
            changed = db.execute("UPDATE files SET name=? WHERE id=? AND owner=?",
                                 (filename(data.name),key,user)).rowcount
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Имя уже занято")
    if not changed:
        raise HTTPException(404, "Файл не найден")
    return {"ok": True}


@app.delete("/api/files/{key}")
def remove(key: int, user: int = Depends(owner)):
    with database() as db:
        if not db.execute("DELETE FROM files WHERE id=? AND owner=?", (key,user)).rowcount:
            raise HTTPException(404, "Файл не найден")
    return {"ok": True}
