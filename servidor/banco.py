"""Banco de dados (SQLite) e senhas da Nuvem Cobaia."""
import hashlib
import hmac
import os
import secrets
import sqlite3
import threading
import time

_LOCK = threading.RLock()

ESQUEMA = """
CREATE TABLE IF NOT EXISTS usuarios (
  id INTEGER PRIMARY KEY, nome TEXT UNIQUE NOT NULL, senha TEXT NOT NULL, admin INTEGER DEFAULT 0, criado REAL);
CREATE TABLE IF NOT EXISTS sessoes (token TEXT PRIMARY KEY, usuario INTEGER NOT NULL, criado REAL);
CREATE TABLE IF NOT EXISTS envios (
  id TEXT PRIMARY KEY, usuario INTEGER NOT NULL, nome TEXT, tamanho INTEGER, recebido INTEGER DEFAULT 0,
  modo TEXT, modificado REAL, criado REAL);
CREATE TABLE IF NOT EXISTS arquivos (
  id TEXT PRIMARY KEY, usuario INTEGER NOT NULL, nome TEXT, tipo TEXT, mime TEXT, modo TEXT,
  status TEXT, progresso INTEGER DEFAULT 0, erro TEXT,
  original INTEGER, guardado INTEGER, metodo TEXT, conferido INTEGER DEFAULT 0,
  sha256 TEXT, sha_guardado TEXT, objeto TEXT, ext_guardado TEXT, duplicata_de TEXT,
  largura INTEGER, altura INTEGER, duracao REAL, data REAL, enviado REAL);
CREATE INDEX IF NOT EXISTS ix_arq_usuario ON arquivos(usuario, data);
CREATE INDEX IF NOT EXISTS ix_arq_sha ON arquivos(usuario, sha256, modo);
CREATE INDEX IF NOT EXISTS ix_arq_status ON arquivos(status);
"""


class Banco:
    def __init__(self, caminho):
        self.con = sqlite3.connect(caminho, check_same_thread=False, isolation_level=None)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.executescript(ESQUEMA)

    def q(self, sql, *args):
        with _LOCK:
            return [dict(r) for r in self.con.execute(sql, args).fetchall()]

    def um(self, sql, *args):
        r = self.q(sql, *args)
        return r[0] if r else None

    def x(self, sql, *args):
        with _LOCK:
            return self.con.execute(sql, args)


def hash_senha(senha):
    sal = os.urandom(16)
    h = hashlib.scrypt(senha.encode(), salt=sal, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + sal.hex() + "$" + h.hex()


def confere_senha(senha, guardada):
    try:
        _, sal, h = guardada.split("$")
        calc = hashlib.scrypt(senha.encode(), salt=bytes.fromhex(sal), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(calc.hex(), h)
    except Exception:
        return False


def novo_token():
    return secrets.token_urlsafe(32)


def agora():
    return time.time()
