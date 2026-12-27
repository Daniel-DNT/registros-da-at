"""Banco de dados SQLite. Os arquivos ficam em pasta; aqui só o caminho."""
import os
import re
import sqlite3
import unicodedata
from datetime import datetime

from flask import current_app, g

NOME_DO_BANCO = "sistema.db"

# Um "equipamento" é um MODELO: todos os problemas e soluções dele ficam juntos.
TABELA_EQUIPAMENTOS = """
CREATE TABLE IF NOT EXISTS {nome} (
    id            INTEGER PRIMARY KEY,
    modelo        TEXT NOT NULL,
    setor         TEXT NOT NULL DEFAULT '',
    garantia      TEXT,                       -- AAAA-MM-DD ou vazio
    criado_em     TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
)"""

TABELA_PROBLEMAS = """
CREATE TABLE IF NOT EXISTS {nome} (
    id             INTEGER PRIMARY KEY,
    equipamento_id INTEGER NOT NULL REFERENCES equipamentos(id),
    descricao      TEXT NOT NULL,
    tecnico_id     INTEGER NOT NULL REFERENCES tecnicos(id),
    criado_em      TEXT NOT NULL,
    atualizado_em  TEXT NOT NULL
)"""

TABELA_SOLUCOES = """
CREATE TABLE IF NOT EXISTS {nome} (
    id          INTEGER PRIMARY KEY,
    problema_id INTEGER NOT NULL REFERENCES problemas(id),
    descricao   TEXT NOT NULL,
    tecnico_id  INTEGER NOT NULL REFERENCES tecnicos(id),
    criado_em   TEXT NOT NULL
)"""

ESQUEMA = [
    """CREATE TABLE IF NOT EXISTS tecnicos (
        id    INTEGER PRIMARY KEY,
        nome  TEXT NOT NULL,
        ativo INTEGER NOT NULL DEFAULT 1
    )""",
    TABELA_EQUIPAMENTOS.format(nome="equipamentos"),
    """CREATE TABLE IF NOT EXISTS manuais (
        id             INTEGER PRIMARY KEY,
        equipamento_id INTEGER NOT NULL REFERENCES equipamentos(id),
        titulo         TEXT NOT NULL,
        arquivo        TEXT NOT NULL,         -- caminho dentro da pasta de dados
        nome_original  TEXT NOT NULL,
        tecnico_id     INTEGER NOT NULL REFERENCES tecnicos(id),
        criado_em      TEXT NOT NULL,
        removido_em    TEXT
    )""",
    TABELA_PROBLEMAS.format(nome="problemas"),
    TABELA_SOLUCOES.format(nome="solucoes"),
    """CREATE TABLE IF NOT EXISTS fotos (
        id            INTEGER PRIMARY KEY,
        problema_id   INTEGER NOT NULL REFERENCES problemas(id),
        solucao_id    INTEGER REFERENCES solucoes(id),
        arquivo       TEXT NOT NULL,
        nome_original TEXT NOT NULL,
        tecnico_id    INTEGER NOT NULL REFERENCES tecnicos(id),
        criado_em     TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS historico (
        id             INTEGER PRIMARY KEY,
        equipamento_id INTEGER NOT NULL REFERENCES equipamentos(id),
        problema_id    INTEGER REFERENCES problemas(id),
        tecnico_id     INTEGER REFERENCES tecnicos(id),
        descricao      TEXT NOT NULL,
        criado_em      TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_manuais_equip   ON manuais (equipamento_id)",
    "CREATE INDEX IF NOT EXISTS ix_problemas_equip ON problemas (equipamento_id)",
    "CREATE INDEX IF NOT EXISTS ix_solucoes_prob   ON solucoes (problema_id)",
    "CREATE INDEX IF NOT EXISTS ix_fotos_prob      ON fotos (problema_id)",
    "CREATE INDEX IF NOT EXISTS ix_historico_equip ON historico (equipamento_id)",
]


def agora():
    """Data e hora do servidor, usada em todos os registros."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def normalizar(texto):
    """Minúsculas e sem acentos, para a busca: 'Não LIGA' vira 'nao liga'."""
    if texto is None:
        return ""
    decomposto = unicodedata.normalize("NFKD", str(texto))
    return "".join(c for c in decomposto if not unicodedata.combining(c)).casefold()


def chave_modelo(texto):
    """'ZT-230', 'zt 230' e 'ZT230' são o mesmo modelo."""
    return re.sub(r"[\s\-_]+", "", normalizar(texto))


def conectar(pasta_dados):
    conexao = sqlite3.connect(os.path.join(pasta_dados, NOME_DO_BANCO), timeout=20)
    conexao.row_factory = sqlite3.Row
    conexao.execute("PRAGMA foreign_keys = ON")
    conexao.create_function("normalizar", 1, normalizar)
    conexao.create_function("chave", 1, chave_modelo)
    return conexao


def db():
    """Conexão da requisição atual."""
    if "db" not in g:
        g.db = conectar(current_app.config["PASTA_DADOS"])
    return g.db


def fechar(_erro=None):
    conexao = g.pop("db", None)
    if conexao is not None:
        conexao.close()


def preparar(pasta_dados):
    """Cria a pasta, o banco e as tabelas, se ainda não existirem."""
    os.makedirs(os.path.join(pasta_dados, "arquivos"), exist_ok=True)
    conexao = conectar(pasta_dados)
    try:
        _atualizar_da_primeira_versao(conexao, pasta_dados)
        with conexao:
            for comando in ESQUEMA:
                conexao.execute(comando)
    finally:
        conexao.close()


def eh_do_sistema(caminho):
    """O arquivo é um banco deste sistema?"""
    try:
        conexao = sqlite3.connect(caminho)
        try:
            tabelas = {linha[0] for linha in conexao.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
        finally:
            conexao.close()
    except sqlite3.DatabaseError:
        return False
    return {"tecnicos", "equipamentos", "problemas", "solucoes"} <= tabelas


# ---------------------------------------------------------------- atualização

def _atualizar_da_primeira_versao(conexao, pasta_dados):
    """A 1ª versão tinha nome, série e status. Passa os dados para o formato novo.

    Antes de mexer, guarda uma cópia em sistema_antes_da_atualizacao.db.
    """
    colunas = [c["name"] for c in conexao.execute("PRAGMA table_info(equipamentos)")]
    if "nome" not in colunas:
        return
    copia = sqlite3.connect(os.path.join(pasta_dados, "sistema_antes_da_atualizacao.db"))
    try:
        conexao.backup(copia)
    finally:
        copia.close()

    conexao.isolation_level = None  # a transação é controlada aqui
    conexao.execute("PRAGMA foreign_keys = OFF")
    conexao.execute("BEGIN IMMEDIATE")
    try:
        conexao.execute(
            "INSERT INTO historico (equipamento_id, descricao, criado_em)"
            " SELECT id, 'Na versão anterior: ' || nome || CASE WHEN serie <> ''"
            " THEN ' (série/patrimônio ' || serie || ')' ELSE '' END, ? FROM equipamentos",
            (agora(),))
        conexao.execute("UPDATE fotos SET solucao_id = NULL WHERE solucao_id IN"
                        " (SELECT id FROM solucoes WHERE TRIM(descricao) = '')")
        conexao.execute("DELETE FROM solucoes WHERE TRIM(descricao) = ''")
        _refazer(conexao, "equipamentos", TABELA_EQUIPAMENTOS,
                 "id, CASE WHEN TRIM(modelo) <> '' THEN TRIM(modelo) ELSE nome END,"
                 " setor, garantia, criado_em, atualizado_em")
        _refazer(conexao, "problemas", TABELA_PROBLEMAS,
                 "id, equipamento_id, descricao, tecnico_id, criado_em, atualizado_em")
        _refazer(conexao, "solucoes", TABELA_SOLUCOES,
                 "id, problema_id, descricao, tecnico_id, criado_em")
        _juntar_modelos_repetidos(conexao)
        conexao.execute("COMMIT")
    except Exception:
        conexao.execute("ROLLBACK")
        raise
    finally:
        conexao.execute("PRAGMA foreign_keys = ON")
        conexao.isolation_level = ""


def _refazer(conexao, tabela, definicao, colunas):
    conexao.execute(definicao.format(nome=tabela + "_nova"))
    conexao.execute("INSERT INTO %s_nova SELECT %s FROM %s" % (tabela, colunas, tabela))
    conexao.execute("DROP TABLE " + tabela)
    conexao.execute("ALTER TABLE %s_nova RENAME TO %s" % (tabela, tabela))


def _juntar_modelos_repetidos(conexao):
    mantidos = {}
    for linha in conexao.execute("SELECT id, modelo FROM equipamentos ORDER BY id").fetchall():
        chave = chave_modelo(linha["modelo"])
        if chave not in mantidos:
            mantidos[chave] = linha["id"]
            continue
        for tabela in ("manuais", "problemas", "historico"):
            conexao.execute("UPDATE %s SET equipamento_id = ? WHERE equipamento_id = ?" % tabela,
                            (mantidos[chave], linha["id"]))
        conexao.execute("DELETE FROM equipamentos WHERE id = ?", (linha["id"],))
