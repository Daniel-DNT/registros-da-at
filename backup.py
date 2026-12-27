"""Backup do banco e dos arquivos enviados.

- O banco ganha uma cópia por dia (banco_AAAA-MM-DD.db).
- Os arquivos (PDFs e fotos) nunca mudam depois de enviados, então só os
  novos são copiados.

Também pode ser rodado na mão:  python backup.py
"""
import json
import logging
import os
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timedelta

import banco

FORMATO = "%Y-%m-%d %H:%M:%S"
ARQUIVO_DE_STATUS = "ultimo_backup.json"

_trava = threading.Lock()  # nunca dois backups ao mesmo tempo


def gravar_no_disco(caminho):
    """Força o arquivo para o disco, para uma queda de energia não o estragar."""
    with open(caminho, "rb+") as arquivo:
        os.fsync(arquivo.fileno())


def copiar_banco(origem, destino):
    """Cópia segura mesmo com o sistema em uso (API de backup do SQLite)."""
    if not os.path.exists(origem):
        raise RuntimeError("banco de dados não encontrado")
    parcial = destino + ".parcial"
    if os.path.exists(parcial):
        os.remove(parcial)
    conexao = sqlite3.connect(origem, timeout=30)
    copia = sqlite3.connect(parcial)
    try:
        conexao.backup(copia)
        if copia.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise RuntimeError("a cópia do banco saiu com defeito")
    finally:
        copia.close()
        conexao.close()
    os.replace(parcial, destino)


def copiar_arquivos(origem, destino):
    """Copia os arquivos novos (ou que ficaram pela metade). Devolve quantos."""
    novos = 0
    for raiz, _pastas, nomes in os.walk(origem):
        for nome in nomes:
            de = os.path.join(raiz, nome)
            para = os.path.join(destino, os.path.relpath(de, origem))
            if os.path.exists(para) and os.path.getsize(para) == os.path.getsize(de):
                continue
            os.makedirs(os.path.dirname(para), exist_ok=True)
            shutil.copyfile(de, para + ".parcial")
            gravar_no_disco(para + ".parcial")
            os.replace(para + ".parcial", para)
            novos += 1
    return novos


def executar(cfg):
    """Faz o backup agora e grava o resultado (mesmo quando falha)."""
    with _trava:
        cfg = dict(cfg)  # as pastas não mudam no meio do backup
        quando = datetime.now().strftime(FORMATO)
        anterior = ler_status(cfg) or {}
        try:
            novos = _copiar(cfg)
            status = {"ok": True, "quando": quando, "ultimo_ok": quando,
                      "mensagem": "Backup concluído. Arquivos novos copiados: %d." % novos}
        except Exception as erro:  # pendrive fora, disco cheio etc.
            logging.exception("Falha no backup")
            status = {"ok": False, "quando": quando, "ultimo_ok": anterior.get("ultimo_ok"),
                      "mensagem": "O backup falhou: %s" % erro}
        caminho = os.path.join(cfg["PASTA_DADOS"], ARQUIVO_DE_STATUS)
        with open(caminho, "w", encoding="utf-8") as arquivo:
            json.dump(status, arquivo)
        return status


def _copiar(cfg):
    pasta_banco = os.path.join(cfg["PASTA_BACKUP"], "banco")
    os.makedirs(pasta_banco, exist_ok=True)

    # 1) Banco antes dos arquivos, para a cópia nunca apontar para arquivo que falte
    nome = "banco_%s.db" % datetime.now().strftime("%Y-%m-%d")
    copiar_banco(os.path.join(cfg["PASTA_DADOS"], banco.NOME_DO_BANCO),
                 os.path.join(pasta_banco, nome))
    # 2) Arquivos novos
    novos = copiar_arquivos(os.path.join(cfg["PASTA_DADOS"], "arquivos"),
                            os.path.join(cfg["PASTA_BACKUP"], "arquivos"))
    # 3) Apaga as cópias antigas do banco (nunca a que acabou de ser feita)
    outras = sorted(n for n in copias_do_banco(cfg) if n != nome)
    excesso = len(outras) + 1 - cfg["DIAS_DE_BACKUP_GUARDADOS"]
    for antiga in outras[:max(excesso, 0)]:
        os.remove(os.path.join(pasta_banco, antiga))
    return novos


def copias_do_banco(cfg):
    """Nomes das cópias guardadas, da mais nova para a mais antiga."""
    try:
        nomes = os.listdir(os.path.join(cfg["PASTA_BACKUP"], "banco"))
    except OSError:
        return []
    return sorted((n for n in nomes if n.startswith("banco_") and n.endswith(".db")),
                  reverse=True)


def ler_status(cfg):
    try:
        with open(os.path.join(cfg["PASTA_DADOS"], ARQUIVO_DE_STATUS), encoding="utf-8") as arq:
            return json.load(arq)
    except (OSError, ValueError):
        return None


def _horas_desde_o_ultimo(status):
    if not status or not status.get("ultimo_ok"):
        return None
    return (datetime.now() - datetime.strptime(status["ultimo_ok"], FORMATO)) / timedelta(hours=1)


def alerta(cfg):
    """Aviso mostrado em todas as telas quando o backup não está em dia."""
    status = ler_status(cfg)
    if not status:
        return None
    if not status["ok"]:
        return "Atenção: o último backup falhou. Toque para ver."
    if _horas_desde_o_ultimo(status) > 2 * cfg["BACKUP_A_CADA_HORAS"]:
        return "Atenção: o backup está atrasado. Toque para ver."
    return None


def precisa_fazer(cfg):
    horas = _horas_desde_o_ultimo(ler_status(cfg))
    # horas negativas = o relógio do computador voltou no tempo
    return horas is None or horas < 0 or horas >= cfg["BACKUP_A_CADA_HORAS"]


def no_mesmo_disco(cfg):
    try:
        return os.stat(cfg["PASTA_DADOS"]).st_dev == os.stat(cfg["PASTA_BACKUP"]).st_dev
    except OSError:
        return False


def iniciar_agendador(cfg, intervalo_segundos=600):
    """Confere ao ligar e a cada 10 minutos se está na hora do backup."""
    def vigiar():
        while True:
            try:
                if precisa_fazer(cfg):
                    logging.info(executar(cfg)["mensagem"])
            except Exception:
                logging.exception("Erro no agendador de backup")
            time.sleep(intervalo_segundos)

    threading.Thread(target=vigiar, name="backup", daemon=True).start()


if __name__ == "__main__":
    from app import preparar_app
    print(executar(preparar_app().config)["mensagem"])
