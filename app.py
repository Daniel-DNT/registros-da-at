"""Registros da AT: problemas e soluções por modelo de equipamento.

Para ligar o servidor, use iniciar.py.
"""
import hmac
import mimetypes
import os
import secrets
import threading
import uuid
from datetime import date, datetime
from urllib.parse import urlsplit

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_from_directory, session, url_for)
from markupsafe import Markup

import armazenamento
import backup
import banco
import config
import rede
from banco import agora, chave_modelo, db, normalizar

try:
    import segno  # desenha o QR code para abrir no celular
except ImportError:
    segno = None

PASTA_DO_SISTEMA = os.path.dirname(os.path.abspath(__file__))

TIPOS_DE_ARQUIVO = {
    "pdf": "application/pdf", "jpg": "image/jpeg", "jpeg": "image/jpeg",
    "png": "image/png", "webp": "image/webp", "gif": "image/gif",
}

# Só entram nas listas os problemas que já têm solução
TEM_SOLUCAO = "EXISTS (SELECT 1 FROM solucoes s WHERE s.problema_id = p.id)"

SQL_MODELOS = """
SELECT e.*, (SELECT COUNT(*) FROM problemas p
              WHERE p.equipamento_id = e.id AND %s) AS resolvidos
  FROM equipamentos e
""" % TEM_SOLUCAO

SQL_PROBLEMAS = """
SELECT p.*, e.modelo,
       (SELECT s.descricao FROM solucoes s WHERE s.problema_id = p.id
         ORDER BY s.id DESC LIMIT 1) AS solucao
  FROM problemas p JOIN equipamentos e ON e.id = p.equipamento_id
 WHERE %s
""" % TEM_SOLUCAO

# Alguns Windows antigos têm o registro errado sobre esses tipos
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/manifest+json", ".webmanifest")

app = Flask(__name__)
app.config.from_object(config)
app.config.setdefault("AVISO_DISCO_PERCENTUAL", 90)
app.config.setdefault("AVISO_DISCO_GB_LIVRES", 2)
app.config.setdefault("ARQUIVO_DE_AJUSTES",
                      os.path.join(PASTA_DO_SISTEMA, armazenamento.NOME_DO_ARQUIVO))
app.teardown_appcontext(banco.fechar)

_escrita = threading.Lock()  # uma gravação por vez (e nenhuma ao trocar de pasta)


def preparar_app(**ajustes):
    """Cria pastas e banco. `ajustes` substitui valores do config.py (testes)."""
    app.config.update(ajustes)
    escolhidas = armazenamento.ler_ajustes(app.config["ARQUIVO_DE_AJUSTES"])
    if escolhidas.get("pasta_backup") and "PASTA_BACKUP" not in ajustes:
        app.config["PASTA_BACKUP"] = escolhidas["pasta_backup"]
    if escolhidas.get("pasta_dados") and "PASTA_DADOS" not in ajustes:
        pasta = escolhidas["pasta_dados"]
        # Nunca criar um banco vazio no lugar: pareceria que os dados sumiram
        if not os.path.exists(os.path.join(pasta, banco.NOME_DO_BANCO)):
            raise armazenamento.PastaIndisponivel(
                "A pasta de dados escolhida não está disponível: %s\n"
                "Ligue o disco e tente de novo. Para voltar à pasta padrão, apague o arquivo\n%s"
                % (pasta, app.config["ARQUIVO_DE_AJUSTES"]))
        app.config["PASTA_DADOS"] = pasta
    banco.preparar(app.config["PASTA_DADOS"])
    app.config.update(
        SECRET_KEY=_chave_secreta(app.config["PASTA_DADOS"]),
        MAX_CONTENT_LENGTH=app.config["TAMANHO_MAXIMO_ENVIO_MB"] * 1024 * 1024,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    return app


def _chave_secreta(pasta_dados):
    caminho = os.path.join(pasta_dados, "chave.txt")
    if not os.path.exists(caminho) or os.path.getsize(caminho) == 0:
        with open(caminho, "w") as arquivo:
            arquivo.write(secrets.token_hex(32))
    with open(caminho) as arquivo:
        return arquivo.read().strip()


# ---------------------------------------------------------------- apoio

def token_csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


def eh_local():
    """Verdadeiro só quando o sistema é aberto no próprio computador servidor."""
    nome = urlsplit("//" + request.host).hostname
    return (request.remote_addr in ("127.0.0.1", "::1")
            and nome in ("localhost", "127.0.0.1", "::1"))


@app.before_request
def conferir_pedido():
    if request.endpoint == "static":
        return None
    if not os.path.exists(os.path.join(app.config["PASTA_DADOS"], banco.NOME_DO_BANCO)):
        return pagina_de_erro(503, "A pasta de dados não está acessível. "
                                   "Confira o disco no computador servidor.")
    if request.method == "POST":
        # impede que outro site envie formulários para o sistema
        enviado = request.form.get("csrf", "").encode()
        esperado = session.get("csrf", "").encode()
        if not esperado or not hmac.compare_digest(enviado, esperado):
            abort(400)
        if request.endpoint != "fazer_backup":  # o backup não altera os dados
            _escrita.acquire()
            g.travado = True
    return None


@app.teardown_request
def liberar(_erro):
    if g.pop("travado", False):
        _escrita.release()


@app.after_request
def cabecalhos(resposta):
    resposta.headers["X-Content-Type-Options"] = "nosniff"
    return resposta


@app.context_processor
def variaveis_das_telas():
    uso = armazenamento.uso_do_disco(app.config["PASTA_DADOS"])
    return {"csrf": token_csrf,
            "alerta_backup": backup.alerta(app.config),
            "disco_cheio": uso if armazenamento.quase_cheio(uso, app.config) else None}


app.add_template_filter(chave_modelo, "compacto")
app.add_template_filter(armazenamento.tamanho_legivel, "tamanho")


@app.template_filter("data_hora")
def formatar_data_hora(valor):
    if not valor:
        return ""
    return datetime.strptime(valor, "%Y-%m-%d %H:%M:%S").strftime("%d/%m/%Y %H:%M")


@app.template_filter("data")
def formatar_data(valor):
    if not valor:
        return ""
    return datetime.strptime(valor, "%Y-%m-%d").strftime("%d/%m/%Y")


def converter_data(texto_data):
    """Aceita AAAA-MM-DD (celular) ou DD/MM/AAAA (navegador antigo)."""
    for formato in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            convertida = datetime.strptime(texto_data, formato).date()
        except ValueError:
            continue
        if convertida.year >= 1900:
            return convertida.isoformat()
    return None


def situacao_garantia(garantia):
    if not garantia:
        return None
    dias = (datetime.strptime(garantia, "%Y-%m-%d").date() - date.today()).days
    if dias < 0:
        return {"classe": "vermelha", "texto": "vencida"}
    if dias <= 30:
        return {"classe": "amarela", "texto": "vence em %d dia(s)" % dias}
    return {"classe": "verde", "texto": "em garantia"}


def listar(sql, *parametros):
    return db().execute(sql, parametros).fetchall()


def buscar(sql, *parametros):
    """Primeira linha da consulta, ou página 404."""
    linha = db().execute(sql, parametros).fetchone()
    if linha is None:
        abort(404)
    return linha


def agrupar(linhas, campo):
    grupos = {}
    for linha in linhas:
        grupos.setdefault(linha[campo], []).append(linha)
    return grupos


def campo_texto(nome):
    return request.form.get(nome, "").replace("\r\n", "\n").strip()


def resumo(texto_longo, tamanho=80):
    linha = " ".join(texto_longo.split())
    return linha if len(linha) <= tamanho else linha[:tamanho - 1].rstrip() + "…"


def tecnicos_ativos():
    return listar("SELECT id, nome FROM tecnicos WHERE ativo = 1 ORDER BY normalizar(nome)")


def tecnico_escolhido(erros):
    """Id do técnico ativo escolhido no formulário; sem ele, acrescenta um erro."""
    linha = db().execute("SELECT id FROM tecnicos WHERE id = ? AND ativo = 1",
                         (request.form.get("tecnico_id", ""),)).fetchone()
    if linha is None:
        erros.append("Escolha o técnico responsável.")
        return None
    return linha["id"]


def registrar_historico(equipamento_id, descricao, tecnico_id=None,
                        problema_id=None, quando=None):
    db().execute(
        "INSERT INTO historico (equipamento_id, problema_id, tecnico_id, descricao, criado_em)"
        " VALUES (?, ?, ?, ?, ?)",
        (equipamento_id, problema_id, tecnico_id, descricao, quando or agora()))


# ---------------------------------------------------------------- arquivos

def extensao(nome):
    return os.path.splitext(nome)[1].lower().lstrip(".")


def nome_limpo(arquivo):
    return os.path.basename(arquivo.filename.replace("\\", "/"))[-200:]


def anexos(campo, permitidas, erros):
    """Arquivos enviados no formulário, conferindo o tipo de cada um."""
    lista = [a for a in request.files.getlist(campo) if a.filename]
    for arquivo in lista:
        if extensao(arquivo.filename) not in permitidas:
            erros.append('O arquivo "%s" não é aceito. Tipos aceitos: %s.'
                         % (nome_limpo(arquivo), ", ".join(sorted(permitidas))))
    return lista


def salvar_arquivo(arquivo, subpasta):
    """Grava com um nome único e devolve o caminho que vai para o banco."""
    relativo = "arquivos/%s/%s.%s" % (subpasta, uuid.uuid4().hex, extensao(arquivo.filename))
    destino = os.path.join(app.config["PASTA_DADOS"], *relativo.split("/"))
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    arquivo.save(destino)
    backup.gravar_no_disco(destino)
    return relativo


def gravar_fotos(fotos, problema_id, tecnico_id, quando, solucao_id=None):
    for foto in fotos:
        db().execute(
            "INSERT INTO fotos (problema_id, solucao_id, arquivo, nome_original,"
            " tecnico_id, criado_em) VALUES (?, ?, ?, ?, ?, ?)",
            (problema_id, solucao_id, salvar_arquivo(foto, "fotos"), nome_limpo(foto),
             tecnico_id, quando))


def gravar_solucao(problema_id, texto, tecnico_id, quando):
    return db().execute(
        "INSERT INTO solucoes (problema_id, descricao, tecnico_id, criado_em)"
        " VALUES (?, ?, ?, ?)", (problema_id, texto, tecnico_id, quando)).lastrowid


def entregar_arquivo(relativo, nome_original):
    return send_from_directory(
        app.config["PASTA_DADOS"], relativo, download_name=nome_original,
        mimetype=TIPOS_DE_ARQUIVO.get(extensao(relativo), "application/octet-stream"),
        max_age=86400)


# ---------------------------------------------------------------- equipamentos (modelos)

@app.route("/")
def inicio():
    equipamentos = listar(SQL_MODELOS + " ORDER BY normalizar(e.modelo), e.id")
    return render_template("inicio.html", equipamentos=equipamentos,
                           tecnicos=tecnicos_ativos())


@app.route("/equipamentos/novo", methods=["GET", "POST"])
def equipamento_novo():
    return formulario_equipamento(None)


@app.route("/equipamentos/<int:eid>/editar", methods=["GET", "POST"])
def equipamento_editar(eid):
    return formulario_equipamento(buscar("SELECT * FROM equipamentos WHERE id = ?", eid))


def formulario_equipamento(atual):
    erros, repetido = [], None
    valores = dict(atual) if atual else {}
    if request.method == "POST":
        valores = request.form
        dados = {"modelo": " ".join(campo_texto("modelo").split()),
                 "setor": campo_texto("setor"), "garantia": None}
        if not chave_modelo(dados["modelo"]):
            erros.append("Informe o modelo do equipamento.")
        else:
            repetido = db().execute(
                "SELECT id, modelo FROM equipamentos WHERE chave(modelo) = ? AND id <> ?",
                (chave_modelo(dados["modelo"]), atual["id"] if atual else 0)).fetchone()
            if repetido:
                erros.append('O modelo "%s" já está cadastrado.' % repetido["modelo"])
        if campo_texto("garantia"):
            dados["garantia"] = converter_data(campo_texto("garantia"))
            if not dados["garantia"]:
                erros.append("Data de garantia inválida. Use dia/mês/ano.")
        tecnico_id = None  # opcional no cadastro do equipamento
        if request.form.get("tecnico_id"):
            tecnico_id = tecnico_escolhido(erros)
        if not erros:
            eid = salvar_equipamento(atual, dados, tecnico_id)
            flash("Equipamento salvo.", "ok")
            return redirect(url_for("equipamento", eid=eid))
    setores = [linha["setor"] for linha in listar(
        "SELECT DISTINCT setor FROM equipamentos WHERE setor <> '' ORDER BY setor")]
    return render_template("equipamento_form.html", atual=atual, valores=valores,
                           erros=erros, repetido=repetido, setores=setores,
                           tecnicos=tecnicos_ativos())


def salvar_equipamento(atual, dados, tecnico_id):
    quando = agora()
    with db():
        if atual is None:
            eid = db().execute(
                "INSERT INTO equipamentos (modelo, setor, garantia, criado_em, atualizado_em)"
                " VALUES (?, ?, ?, ?, ?)",
                (dados["modelo"], dados["setor"], dados["garantia"], quando, quando)).lastrowid
            registrar_historico(eid, "Equipamento cadastrado", tecnico_id, quando=quando)
            return eid

        mudancas = []
        for campo, rotulo in (("modelo", "Modelo"), ("setor", "Setor"), ("garantia", "Garantia")):
            antes, depois = atual[campo], dados[campo]
            if antes != depois:
                if campo == "garantia":
                    antes, depois = formatar_data(antes), formatar_data(depois)
                mudancas.append('%s: "%s" → "%s"' % (rotulo, antes or "—", depois or "—"))
        if mudancas:
            db().execute(
                "UPDATE equipamentos SET modelo = ?, setor = ?, garantia = ?, atualizado_em = ?"
                " WHERE id = ?",
                (dados["modelo"], dados["setor"], dados["garantia"], quando, atual["id"]))
            registrar_historico(atual["id"], "Cadastro alterado. " + "; ".join(mudancas),
                                tecnico_id, quando=quando)
        return atual["id"]


@app.route("/equipamentos/<int:eid>")
def equipamento(eid):
    dados = buscar("SELECT * FROM equipamentos WHERE id = ?", eid)
    problemas = listar(
        "SELECT p.* FROM problemas p WHERE p.equipamento_id = ? AND " + TEM_SOLUCAO +
        " ORDER BY p.atualizado_em DESC, p.id DESC", eid)
    solucoes = agrupar(listar(
        "SELECT s.*, t.nome AS tecnico FROM solucoes s JOIN tecnicos t ON t.id = s.tecnico_id"
        " JOIN problemas p ON p.id = s.problema_id WHERE p.equipamento_id = ?"
        " ORDER BY s.id", eid), "problema_id")
    fotos = listar(
        "SELECT f.* FROM fotos f JOIN problemas p ON p.id = f.problema_id"
        " WHERE p.equipamento_id = ? ORDER BY f.id", eid)
    manuais = listar(
        "SELECT m.*, t.nome AS tecnico FROM manuais m JOIN tecnicos t ON t.id = m.tecnico_id"
        " WHERE m.equipamento_id = ? AND m.removido_em IS NULL ORDER BY m.id DESC", eid)
    historico = listar(
        "SELECT h.*, t.nome AS tecnico FROM historico h LEFT JOIN tecnicos t"
        " ON t.id = h.tecnico_id WHERE h.equipamento_id = ? ORDER BY h.id DESC", eid)
    return render_template(
        "equipamento.html", e=dados, problemas=problemas, solucoes=solucoes,
        fotos_do_problema=agrupar([f for f in fotos if f["solucao_id"] is None], "problema_id"),
        fotos_da_solucao=agrupar([f for f in fotos if f["solucao_id"]], "solucao_id"),
        manuais=manuais, historico=historico, tecnicos=tecnicos_ativos(),
        garantia=situacao_garantia(dados["garantia"]))


# ---------------------------------------------------------------- manuais

@app.route("/equipamentos/<int:eid>/manuais", methods=["POST"])
def manual_enviar(eid):
    buscar("SELECT id FROM equipamentos WHERE id = ?", eid)
    erros = []
    arquivos = anexos("arquivo", app.config["EXTENSOES_MANUAL"], erros)
    tecnico_id = tecnico_escolhido(erros)
    if not arquivos:
        erros.append("Escolha o arquivo do manual.")
    if erros:
        for erro in erros:
            flash(erro, "erro")
        return redirect(url_for("equipamento", eid=eid))

    quando = agora()
    titulo = campo_texto("titulo")
    with db():
        for numero, arquivo in enumerate(arquivos, 1):
            este_titulo = titulo or nome_limpo(arquivo)
            if titulo and len(arquivos) > 1:
                este_titulo = "%s (%d)" % (titulo, numero)
            db().execute(
                "INSERT INTO manuais (equipamento_id, titulo, arquivo, nome_original,"
                " tecnico_id, criado_em) VALUES (?, ?, ?, ?, ?, ?)",
                (eid, este_titulo, salvar_arquivo(arquivo, "manuais"), nome_limpo(arquivo),
                 tecnico_id, quando))
            registrar_historico(eid, "Manual enviado: " + este_titulo, tecnico_id, quando=quando)
    flash("Manual enviado." if len(arquivos) == 1 else "Manuais enviados.", "ok")
    return redirect(url_for("equipamento", eid=eid))


@app.route("/manuais/<int:mid>/arquivo")
def manual_arquivo(mid):
    manual = buscar("SELECT * FROM manuais WHERE id = ? AND removido_em IS NULL", mid)
    return entregar_arquivo(manual["arquivo"], manual["nome_original"])


@app.route("/manuais/<int:mid>/remover", methods=["POST"])
def manual_remover(mid):
    """Tira da lista. O arquivo continua guardado e a remoção fica no histórico."""
    manual = buscar("SELECT * FROM manuais WHERE id = ? AND removido_em IS NULL", mid)
    erros = []
    tecnico_id = tecnico_escolhido(erros)
    if erros:
        flash(erros[0], "erro")
    else:
        quando = agora()
        with db():
            db().execute("UPDATE manuais SET removido_em = ? WHERE id = ?", (quando, mid))
            registrar_historico(manual["equipamento_id"], "Manual removido: " + manual["titulo"],
                                tecnico_id, quando=quando)
        flash("Manual removido da lista.", "ok")
    return redirect(url_for("equipamento", eid=manual["equipamento_id"]))


# ---------------------------------------------------------------- problemas e soluções

@app.route("/equipamentos/<int:eid>/problemas/novo", methods=["GET", "POST"])
def problema_novo(eid):
    dados = buscar("SELECT * FROM equipamentos WHERE id = ?", eid)
    valores, erros = {}, []
    if request.method == "POST":
        valores = request.form
        descricao = campo_texto("descricao")
        solucao = campo_texto("solucao")
        if not descricao:
            erros.append("Descreva o problema.")
        if not solucao:
            erros.append("Escreva como foi resolvido.")
        fotos = anexos("fotos", app.config["EXTENSOES_FOTO"], erros)
        tecnico_id = tecnico_escolhido(erros)
        if not erros:
            quando = agora()
            with db():
                pid = db().execute(
                    "INSERT INTO problemas (equipamento_id, descricao, tecnico_id,"
                    " criado_em, atualizado_em) VALUES (?, ?, ?, ?, ?)",
                    (eid, descricao, tecnico_id, quando, quando)).lastrowid
                gravar_solucao(pid, solucao, tecnico_id, quando)
                gravar_fotos(fotos, pid, tecnico_id, quando)
                registrar_historico(eid, "Problema #%d: %s. Solução: %s"
                                    % (pid, resumo(descricao), resumo(solucao)),
                                    tecnico_id, pid, quando)
            flash("Problema e solução salvos.", "ok")
            return redirect(url_for("problema", pid=pid))
    return render_template("problema_form.html", e=dados, valores=valores, erros=erros,
                           tecnicos=tecnicos_ativos())


def pagina_problema(pid, valores=None, erros=()):
    dados = buscar(
        "SELECT p.*, e.modelo, t.nome AS tecnico FROM problemas p"
        " JOIN equipamentos e ON e.id = p.equipamento_id"
        " JOIN tecnicos t ON t.id = p.tecnico_id WHERE p.id = ?", pid)
    solucoes = listar(
        "SELECT s.*, t.nome AS tecnico FROM solucoes s JOIN tecnicos t ON t.id = s.tecnico_id"
        " WHERE s.problema_id = ? ORDER BY s.id", pid)
    fotos = listar("SELECT * FROM fotos WHERE problema_id = ? ORDER BY id", pid)
    return render_template(
        "problema.html", p=dados, solucoes=solucoes,
        fotos_do_problema=[f for f in fotos if f["solucao_id"] is None],
        fotos_da_solucao=agrupar([f for f in fotos if f["solucao_id"]], "solucao_id"),
        valores=valores or {}, erros=erros, tecnicos=tecnicos_ativos())


@app.route("/problemas/<int:pid>")
def problema(pid):
    return pagina_problema(pid)


@app.route("/problemas/<int:pid>/solucoes", methods=["POST"])
def solucao_nova(pid):
    """Outra forma de resolver o mesmo problema."""
    atual = buscar("SELECT * FROM problemas WHERE id = ?", pid)
    erros = []
    solucao = campo_texto("solucao")
    if not solucao:
        erros.append("Escreva como foi resolvido.")
    fotos = anexos("fotos", app.config["EXTENSOES_FOTO"], erros)
    tecnico_id = tecnico_escolhido(erros)
    if erros:
        return pagina_problema(pid, request.form, erros)
    quando = agora()
    with db():
        solucao_id = gravar_solucao(pid, solucao, tecnico_id, quando)
        gravar_fotos(fotos, pid, tecnico_id, quando, solucao_id)
        db().execute("UPDATE problemas SET atualizado_em = ? WHERE id = ?", (quando, pid))
        registrar_historico(atual["equipamento_id"],
                            "Problema #%d, solução: %s" % (pid, resumo(solucao)),
                            tecnico_id, pid, quando)
    flash("Solução salva.", "ok")
    return redirect(url_for("problema", pid=pid))


@app.route("/problemas/<int:pid>/editar", methods=["GET", "POST"])
def problema_editar(pid):
    atual = buscar("SELECT * FROM problemas WHERE id = ?", pid)
    solucoes = listar("SELECT * FROM solucoes WHERE problema_id = ? ORDER BY id", pid)
    valores = {"descricao": atual["descricao"]}
    valores.update({"solucao_%d" % s["id"]: s["descricao"] for s in solucoes})
    erros = []
    if request.method == "POST":
        valores = request.form
        descricao = campo_texto("descricao")
        novas = {s["id"]: campo_texto("solucao_%d" % s["id"]) for s in solucoes}
        if not descricao:
            erros.append("Descreva o problema.")
        if not all(novas.values()):
            erros.append("A solução não pode ficar vazia.")
        tecnico_id = tecnico_escolhido(erros)
        if not erros:
            _salvar_edicao(atual, solucoes, descricao, novas, tecnico_id)
            flash("Alterações salvas.", "ok")
            return redirect(url_for("problema", pid=pid))
    return render_template("problema_editar.html", p=atual, solucoes=solucoes,
                           valores=valores, erros=erros, tecnicos=tecnicos_ativos())


def _salvar_edicao(atual, solucoes, descricao, novas, tecnico_id):
    """Grava o texto novo e guarda o antigo no histórico."""
    pid, eid, quando = atual["id"], atual["equipamento_id"], agora()
    with db():
        mudou = False
        if descricao != atual["descricao"]:
            mudou = True
            db().execute("UPDATE problemas SET descricao = ? WHERE id = ?", (descricao, pid))
            registrar_historico(eid, "Problema #%d, descrição alterada. Antes: %s"
                                % (pid, atual["descricao"]), tecnico_id, pid, quando)
        for solucao in solucoes:
            if novas[solucao["id"]] != solucao["descricao"]:
                mudou = True
                db().execute("UPDATE solucoes SET descricao = ? WHERE id = ?",
                             (novas[solucao["id"]], solucao["id"]))
                registrar_historico(eid, "Problema #%d, solução alterada. Antes: %s"
                                    % (pid, solucao["descricao"]), tecnico_id, pid, quando)
        if mudou:
            db().execute("UPDATE problemas SET atualizado_em = ? WHERE id = ?", (quando, pid))


@app.route("/fotos/<int:fid>")
def foto(fid):
    dados = buscar("SELECT * FROM fotos WHERE id = ?", fid)
    return entregar_arquivo(dados["arquivo"], dados["nome_original"])


# ---------------------------------------------------------------- busca

@app.route("/busca")
def busca():
    consulta = request.args.get("q", "").strip()
    termos = normalizar(consulta).split()[:10]
    equipamentos, problemas = [], []
    if termos:
        parametros = []
        for termo in termos:
            # no texto, ou no modelo escrito de outro jeito ("zt-230" acha "ZT230")
            parametros += [_contem(termo), _contem(chave_modelo(termo) or termo)]
        do_modelo = "e.modelo || ' ' || e.setor"
        do_problema = (do_modelo + " || ' ' || p.descricao || ' ' || (SELECT"
                       " group_concat(s.descricao, ' ') FROM solucoes s"
                       " WHERE s.problema_id = p.id)")

        def todos_os_termos(campos):
            um = ("(normalizar(%s) LIKE ? ESCAPE '\\'"
                  " OR chave(e.modelo) LIKE ? ESCAPE '\\')" % campos)
            return " AND ".join([um] * len(termos))

        equipamentos = listar(SQL_MODELOS + " WHERE " + todos_os_termos(do_modelo)
                              + " ORDER BY normalizar(e.modelo)", *parametros)
        problemas = listar(SQL_PROBLEMAS + " AND " + todos_os_termos(do_problema)
                           + " ORDER BY p.atualizado_em DESC", *parametros)
    return render_template("busca.html", consulta=consulta, equipamentos=equipamentos,
                           problemas=problemas)


def _contem(termo):
    """Padrão do LIKE para "contém este texto"."""
    return "%" + termo.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


# ---------------------------------------------------------------- técnicos

def nome_em_uso(nome, ignorar_id=0):
    return db().execute("SELECT 1 FROM tecnicos WHERE normalizar(nome) = normalizar(?)"
                        " AND id <> ?", (nome, ignorar_id)).fetchone() is not None


@app.route("/tecnicos", methods=["GET", "POST"])
def tecnicos():
    if request.method == "POST":
        nome = " ".join(request.form.get("nome", "").split())
        if not nome:
            flash("Digite o nome do técnico.", "erro")
        elif nome_em_uso(nome):
            flash("Já existe um técnico com esse nome.", "erro")
        else:
            with db():
                db().execute("INSERT INTO tecnicos (nome) VALUES (?)", (nome,))
            flash("Técnico cadastrado.", "ok")
        return redirect(url_for("tecnicos"))
    lista = listar("SELECT * FROM tecnicos ORDER BY ativo DESC, normalizar(nome)")
    return render_template("tecnicos.html", lista=lista)


@app.route("/tecnicos/<int:tid>", methods=["POST"])
def tecnico_alterar(tid):
    buscar("SELECT id FROM tecnicos WHERE id = ?", tid)
    acao = request.form.get("acao")
    with db():
        if acao in ("desativar", "reativar"):
            db().execute("UPDATE tecnicos SET ativo = ? WHERE id = ?",
                         (int(acao == "reativar"), tid))
            flash("Técnico %s." % ("reativado" if acao == "reativar" else "desativado"), "ok")
        else:
            nome = " ".join(request.form.get("nome", "").split())
            if not nome or nome_em_uso(nome, tid):
                flash("Nome vazio ou já usado por outro técnico.", "erro")
            else:
                db().execute("UPDATE tecnicos SET nome = ? WHERE id = ?", (nome, tid))
                flash("Nome salvo.", "ok")
    return redirect(url_for("tecnicos"))


# ---------------------------------------------------------------- sistema

def enderecos_para_celular():
    if not eh_local():
        return [request.host_url]  # o endereço que este aparelho usou funciona
    return ["http://%s:%d/" % (ip, app.config["PORTA"]) for ip in rede.enderecos_na_rede()]


@app.route("/sistema")
def sistema():
    cfg = app.config
    pasta = cfg["PASTA_DADOS"]
    discos = [("Disco onde estão os dados", armazenamento.uso_do_disco(pasta))]
    if not backup.no_mesmo_disco(cfg):
        discos.append(("Disco do backup", armazenamento.uso_do_disco(cfg["PASTA_BACKUP"])))
    enderecos = enderecos_para_celular()
    qr = None
    if segno and enderecos:
        qr = Markup(segno.make(enderecos[0], micro=False).svg_inline(omitsize=True, border=2))
    return render_template(
        "sistema.html", local=eh_local(), enderecos=enderecos, qr=qr,
        discos=[(nome, uso, armazenamento.quase_cheio(uso, cfg)) for nome, uso in discos if uso],
        tamanho_banco=os.path.getsize(os.path.join(pasta, banco.NOME_DO_BANCO)),
        tamanho_arquivos=armazenamento.tamanho_da_pasta(os.path.join(pasta, "arquivos")),
        status=backup.ler_status(cfg), copias=backup.copias_do_banco(cfg),
        mesmo_disco=backup.no_mesmo_disco(cfg), horas=cfg["BACKUP_A_CADA_HORAS"],
        pasta_dados=pasta, pasta_backup=cfg["PASTA_BACKUP"])


@app.route("/sistema/backup", methods=["POST"])
def fazer_backup():
    resultado = backup.executar(app.config)
    if resultado["ok"] or eh_local():
        flash(resultado["mensagem"], "ok" if resultado["ok"] else "erro")
    else:
        flash("O backup falhou. Veja no computador servidor.", "erro")
    return redirect(url_for("sistema"))


@app.route("/sistema/pasta-<any(dados, backup):tipo>", methods=["GET", "POST"])
def escolher_pasta(tipo):
    """Só no computador servidor: onde guardar os dados ou o backup."""
    if not eh_local():
        abort(403)
    atual = app.config["PASTA_DADOS" if tipo == "dados" else "PASTA_BACKUP"]
    caminho = request.values.get("caminho", "").strip() or atual
    erro = confirmar = None
    if request.method == "POST":
        try:
            if tipo == "dados":
                nova = armazenamento.mudar_pasta_dados(
                    app.config, caminho, request.form.get("usar_existente", ""))
                flash("Agora os dados ficam em %s. A pasta anterior não foi apagada." % nova, "ok")
            else:
                nova, resultado = armazenamento.mudar_pasta_backup(app.config, caminho)
                flash("Backup em %s. %s" % (nova, resultado["mensagem"]),
                      "ok" if resultado["ok"] else "erro")
            return redirect(url_for("sistema"))
        except armazenamento.JaTemDados as existente:
            confirmar = caminho = str(existente)
        except (ValueError, OSError) as problema_na_pasta:
            erro = str(problema_na_pasta)

    pastas = []
    navegar = caminho if os.path.isdir(caminho) else os.path.dirname(caminho)
    try:
        pastas = [(nome, os.path.join(navegar, nome))
                  for nome in armazenamento.subpastas(navegar)]
    except OSError:
        erro = erro or "Não foi possível abrir essa pasta."
    pai = os.path.dirname(os.path.normpath(navegar)) if navegar else ""
    return render_template(
        "pastas.html", tipo=tipo, caminho=caminho, erro=erro, confirmar=confirmar,
        pastas=pastas, pai=pai if pai != navegar else "", unidades=armazenamento.unidades())


# ---------------------------------------------------------------- erros

def pagina_de_erro(codigo, mensagem):
    return render_template("erro.html", mensagem=mensagem), codigo


@app.errorhandler(400)
def erro_envio(_erro):
    return pagina_de_erro(400, "Não foi possível enviar. Volte, recarregue a página e tente de novo.")


@app.errorhandler(403)
def erro_so_no_servidor(_erro):
    return pagina_de_erro(403, "Essa opção só funciona no computador servidor, "
                               "em http://localhost:%d" % app.config["PORTA"])


@app.errorhandler(404)
def erro_nao_encontrado(_erro):
    return pagina_de_erro(404, "Página não encontrada.")


@app.errorhandler(413)
def erro_grande_demais(_erro):
    return pagina_de_erro(413, "Envio grande demais. O limite é %d MB por vez."
                          % app.config["TAMANHO_MAXIMO_ENVIO_MB"])


@app.errorhandler(500)
def erro_interno(_erro):
    return pagina_de_erro(500, "Erro no servidor. Confira se há espaço em disco e olhe a "
                               "janela do servidor ou o arquivo registro.log.")
