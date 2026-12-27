"""Testes automáticos:  python testes.py   (não mexem nos seus dados)"""
import contextlib
import io
import json
import os
import shutil
import socket
import sqlite3
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

import app as sistema
import armazenamento
import backup
import banco
import iniciar
import inicio_automatico
import rede

FOTO = b"\x89PNG\r\n\x1a\n" + b"0" * 64
PDF = b"%PDF-1.4\n%teste\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.dados = os.path.join(self.tmp, "dados")
        self.ajustes = os.path.join(self.tmp, "configuracao_local.json")
        self.app = sistema.preparar_app(
            TESTING=True, PASTA_DADOS=self.dados,
            PASTA_BACKUP=os.path.join(self.tmp, "backups"), ARQUIVO_DE_AJUSTES=self.ajustes,
            AVISO_DISCO_PERCENTUAL=101, AVISO_DISCO_GB_LIVRES=0)
        self.cliente = self.app.test_client()
        self.ler("/tecnicos")  # uma tela com formulário cria o token
        with self.cliente.session_transaction() as sessao:
            self.csrf = sessao["csrf"]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ler(self, url, **extra):
        resposta = self.cliente.get(url, **extra)
        try:
            return resposta.status_code, resposta.get_data(as_text=True)
        finally:
            resposta.close()

    def enviar(self, url, dados=None, **extra):
        resposta = self.cliente.post(url, data=dict(dados or {}, csrf=self.csrf),
                                     content_type="multipart/form-data",
                                     follow_redirects=True, **extra)
        try:
            return resposta.status_code, resposta.get_data(as_text=True)
        finally:
            resposta.close()

    def consultar(self, sql, *parametros):
        conexao = banco.conectar(self.app.config["PASTA_DADOS"])
        try:
            return conexao.execute(sql, parametros).fetchall()
        finally:
            conexao.close()

    def tecnico(self, nome="Ana"):
        self.enviar("/tecnicos", {"nome": nome})
        return str(self.consultar("SELECT id FROM tecnicos WHERE nome = ?", nome)[0]["id"])

    def modelo(self, nome="Zebra ZT230", **campos):
        self.enviar("/equipamentos/novo", dict(campos, modelo=nome))
        return self.consultar("SELECT id FROM equipamentos WHERE chave(modelo) = chave(?)",
                              nome)[0]["id"]

    def problema(self, eid, tecnico, descricao="Não liga", solucao="Trocar a fonte", **campos):
        return self.enviar("/equipamentos/%d/problemas/novo" % eid,
                           dict(campos, descricao=descricao, solucao=solucao, tecnico_id=tecnico))


class Registros(Base):
    def test_cadastro_so_pede_modelo(self):
        _, pagina = self.ler("/equipamentos/novo")
        self.assertIn('name="modelo"', pagina)
        self.assertNotIn('name="nome"', pagina)
        self.assertNotIn('name="serie"', pagina)
        self.modelo("ZT230")
        _, pagina = self.enviar("/equipamentos/novo", {"modelo": " zt-230 "})
        self.assertIn("já está cadastrado", pagina)
        self.assertEqual(len(self.consultar("SELECT * FROM equipamentos")), 1)

    def test_problema_exige_solucao_e_tecnico(self):
        eid, ana = self.modelo(), self.tecnico()
        _, pagina = self.problema(eid, ana, solucao="  ")
        self.assertIn("Escreva como foi resolvido", pagina)
        _, pagina = self.problema(eid, "")
        self.assertIn("Escolha o técnico responsável", pagina)
        self.assertEqual(self.consultar("SELECT * FROM problemas"), [])

    def test_lista_por_modelo(self):
        ana = self.tecnico()
        zebra, dell = self.modelo("Zebra ZT230"), self.modelo("Dell 3080")
        self.problema(zebra, ana, "Etiqueta sai em branco", "Inverter o ribbon")
        self.problema(dell, ana, "Bipa três vezes", "Reencaixar a memória")
        _, pagina = self.ler("/equipamentos/%d" % zebra)
        self.assertIn("Problemas resolvidos (1)", pagina)
        self.assertIn("Etiqueta sai em branco", pagina)
        self.assertIn("Inverter o ribbon", pagina)
        self.assertNotIn("Reencaixar", pagina)
        _, inicio = self.ler("/")
        self.assertIn("1 problema resolvido", inicio)
        for palavra in ("Pendente", "Em andamento", "Status"):
            self.assertNotIn(palavra, pagina + inicio)

    def test_outra_solucao_e_edicao(self):
        eid, ana = self.modelo(), self.tecnico()
        self.problema(eid, ana)
        _, pagina = self.enviar("/problemas/1/solucoes",
                                {"solucao": "Trocar o cabo", "tecnico_id": ana})
        self.assertIn("opção 2", pagina)
        _, pagina = self.enviar("/problemas/1/editar", {
            "descricao": "Não liga mais", "solucao_1": "Trocar a fonte 24V",
            "solucao_2": "Trocar o cabo", "tecnico_id": ana})
        self.assertIn("Trocar a fonte 24V", pagina)
        _, historico = self.ler("/equipamentos/%d" % eid)
        self.assertIn("solução alterada. Antes: Trocar a fonte", historico)

    def test_busca(self):
        eid, ana = self.modelo("ZT230", setor="Expedição"), self.tecnico()
        self.problema(eid, ana, "Não liga", "Trocar a fonte")
        for consulta in ("nao liga", "FONTE", "zt-230 liga", "expedicao"):
            _, pagina = self.ler("/busca", query_string={"q": consulta})
            self.assertIn("Trocar a fonte", pagina, consulta)
        for consulta in ("impressora laser", "100%", "_"):
            _, pagina = self.ler("/busca", query_string={"q": consulta})
            self.assertIn("Nada encontrado", pagina, consulta)

    def test_fotos_e_manuais(self):
        eid, ana = self.modelo(), self.tecnico()
        self.problema(eid, ana, fotos=(io.BytesIO(FOTO), "antes.png"))
        with self.cliente.get("/fotos/1") as foto:
            self.assertEqual((foto.status_code, foto.mimetype), (200, "image/png"))
            self.assertEqual(foto.data, FOTO)
        self.enviar("/equipamentos/%d/manuais" % eid,
                    {"arquivo": (io.BytesIO(PDF), "Guia rápido.pdf"), "tecnico_id": ana})
        with self.cliente.get("/manuais/1/arquivo") as manual:
            self.assertEqual(manual.mimetype, "application/pdf")
        self.enviar("/manuais/1/remover", {"tecnico_id": ana})
        self.assertEqual(self.ler("/manuais/1/arquivo")[0], 404)
        _, pagina = self.problema(eid, ana, fotos=(io.BytesIO(b"x"), "virus.exe"))
        self.assertIn("não é aceito", pagina)

    def test_formulario_de_outro_site_e_recusado(self):
        resposta = self.cliente.post("/tecnicos", data={"nome": "Intruso"})
        self.assertEqual(resposta.status_code, 400)
        self.assertEqual(self.consultar("SELECT * FROM tecnicos"), [])


class CaraDeApp(Base):
    def test_nome_icones_e_atalho(self):
        _, pagina = self.ler("/")
        self.assertIn("Registros da AT", pagina)
        self.assertIn("apple-touch-icon", pagina)
        with self.cliente.get("/static/manifest.webmanifest") as resposta:
            dados = json.loads(resposta.get_data(as_text=True))
        self.assertEqual((dados["name"], dados["display"]), ("Registros da AT", "standalone"))
        for icone in dados["icons"]:
            with self.cliente.get("/static/" + icone["src"]) as resposta:
                self.assertEqual(resposta.status_code, 200)
        _, pagina = self.ler("/sistema")
        self.assertIn("Adicionar à tela inicial", pagina)


class Armazenamento(Base):
    def test_mostra_espaco_e_avisa_disco_cheio(self):
        _, pagina = self.ler("/sistema")
        self.assertIn("livres de", pagina)
        self.assertNotIn("quase cheio", pagina)
        self.app.config["AVISO_DISCO_PERCENTUAL"] = 0
        self.assertIn("quase cheio", self.ler("/")[1])
        self.assertIn("quase cheio", self.ler("/sistema")[1])

    def test_pastas_so_no_computador_servidor(self):
        _, pagina = self.ler("/sistema")
        self.assertIn("Onde os dados ficam", pagina)
        self.assertEqual(self.ler("/sistema/pasta-dados")[0], 200)

        outro = {"REMOTE_ADDR": "192.168.0.50"}
        _, pagina = self.ler("/sistema", environ_base=outro)
        self.assertNotIn("Onde os dados ficam", pagina)
        self.assertNotIn(self.tmp, pagina)
        self.assertEqual(self.ler("/sistema/pasta-dados", environ_base=outro)[0], 403)
        for tipo in ("dados", "backup"):
            codigo, _ = self.enviar("/sistema/pasta-" + tipo,
                                    {"caminho": os.path.join(self.tmp, "x")}, environ_base=outro)
            self.assertEqual(codigo, 403)
        self.assertEqual(self.app.config["PASTA_DADOS"], self.dados)
        # outro site apontando um nome para 127.0.0.1 também não entra
        codigo, _ = self.ler("/sistema/pasta-dados", base_url="http://atacante.example:5000")
        self.assertEqual(codigo, 403)

    def test_mudar_a_pasta_dos_dados(self):
        eid, ana = self.modelo(), self.tecnico()
        self.problema(eid, ana, fotos=(io.BytesIO(FOTO), "antes.png"))
        nova = os.path.join(self.tmp, "outro disco", "registros")
        _, pagina = self.enviar("/sistema/pasta-dados", {"caminho": nova})
        self.assertIn("Agora os dados ficam em", pagina)
        self.assertEqual(self.app.config["PASTA_DADOS"], nova)
        self.assertTrue(os.path.exists(os.path.join(self.dados, "sistema.db")), "não apaga")
        with self.cliente.get("/fotos/1") as foto:
            self.assertEqual(foto.data, FOTO)
        with open(self.ajustes, encoding="utf-8") as arquivo:
            self.assertEqual(json.load(arquivo)["pasta_dados"], nova)

        # voltar para uma pasta que já tem dados pede confirmação
        _, pagina = self.enviar("/sistema/pasta-dados", {"caminho": self.dados})
        self.assertIn("já tem dados", pagina)
        self.assertEqual(self.app.config["PASTA_DADOS"], nova)
        self.enviar("/sistema/pasta-dados",
                    {"caminho": self.dados, "usar_existente": self.dados})
        self.assertEqual(self.app.config["PASTA_DADOS"], self.dados)

    def test_pastas_recusadas(self):
        for caminho in ("relativa", os.path.join(self.dados, "dentro"), self.tmp,
                        "\\\\servidor\\pasta", self.app.config["PASTA_BACKUP"]):
            _, pagina = self.enviar("/sistema/pasta-dados", {"caminho": caminho})
            self.assertIn('class="aviso erro" role="alert"', pagina, caminho)
            self.assertEqual(self.app.config["PASTA_DADOS"], self.dados, caminho)

    def test_pasta_escolhida_que_sumiu_nao_cria_banco_vazio(self):
        sumida = os.path.join(self.tmp, "pendrive")
        armazenamento.gravar_ajuste(self.ajustes, "pasta_dados", sumida)
        with self.assertRaises(armazenamento.PastaIndisponivel):
            sistema.preparar_app(ARQUIVO_DE_AJUSTES=self.ajustes)
        self.assertFalse(os.path.exists(sumida))


class Backup(Base):
    def test_backup_do_banco_e_das_fotos(self):
        eid, ana = self.modelo(), self.tecnico()
        self.problema(eid, ana, fotos=(io.BytesIO(FOTO), "antes.png"))
        _, pagina = self.enviar("/sistema/backup")
        self.assertIn("Backup concluído", pagina)
        destino = self.app.config["PASTA_BACKUP"]
        self.assertEqual(len(backup.copias_do_banco(self.app.config)), 1)
        self.assertEqual(len(os.listdir(os.path.join(destino, "arquivos", "fotos"))), 1)

    def test_escolher_a_pasta_do_backup(self):
        nova = os.path.join(self.tmp, "pendrive")
        _, pagina = self.enviar("/sistema/pasta-backup", {"caminho": nova})
        self.assertIn("Backup concluído", pagina)
        self.assertEqual(len(os.listdir(os.path.join(nova, "banco"))), 1)

    def test_falha_avisa_em_todas_as_telas(self):
        arquivo = os.path.join(self.tmp, "nao_e_pasta")
        open(arquivo, "w").close()
        self.app.config["PASTA_BACKUP"] = arquivo
        with self.assertLogs(level="ERROR"):  # o erro é esperado
            self.assertFalse(backup.executar(self.app.config)["ok"])
        self.assertIn("o último backup falhou", self.ler("/")[1])


class LigarSozinho(unittest.TestCase):
    """Os comandos do Windows são simulados: nada é criado de verdade."""

    def setUp(self):
        self.pasta = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.pasta, "venv", "Scripts"))
        open(os.path.join(self.pasta, "venv", "Scripts", "pythonw.exe"), "w").close()
        self.comandos, self.tarefas = [], []

    def tearDown(self):
        shutil.rmtree(self.pasta, ignore_errors=True)

    def rodar(self, *comando):
        self.comandos.append(comando)
        if comando[:2] == ("schtasks", "/create"):
            with open(comando[comando.index("/xml") + 1], encoding="utf-16") as arquivo:
                self.tarefas.append(arquivo.read())
        return True, ""

    def ativar(self, respostas, porta_ocupada=False):
        saida = io.StringIO()
        with mock.patch.object(inicio_automatico, "rodar", self.rodar), \
                mock.patch.object(inicio_automatico.config, "PASTA_DO_SISTEMA", self.pasta), \
                mock.patch.object(inicio_automatico, "porta_ocupada", return_value=porta_ocupada), \
                mock.patch.object(inicio_automatico, "servidor_respondendo",
                                  side_effect=respostas), \
                mock.patch.object(inicio_automatico.time, "sleep"), \
                mock.patch.object(inicio_automatico.time, "monotonic",
                                  side_effect=range(0, 10000, 20)), \
                mock.patch("builtins.input", return_value=""), \
                contextlib.redirect_stdout(saida):
            return inicio_automatico.ativar("S-1-5-21-1"), saida.getvalue()

    def verbos(self):
        return [c[1] for c in self.comandos if c[0] == "schtasks"]

    def ler_tarefa(self, xml):
        raiz = ET.fromstring(xml.encode("utf-16"))
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        texto = lambda caminho: raiz.findtext(caminho.replace("/", "/t:"), namespaces=ns)
        gatilhos = [g.tag.split("}")[1] for g in raiz.find("t:Triggers", ns)]
        return texto, gatilhos

    def test_liga_com_o_computador_sem_guardar_senha(self):
        pasta = r"C:\Users\João & Maria\registros da at"
        texto, gatilhos = self.ler_tarefa(
            inicio_automatico.montar_tarefa("S-1-5-21-1", True, pasta))
        self.assertEqual(gatilhos, ["BootTrigger", "LogonTrigger"])
        self.assertEqual(texto("./Principals/Principal/LogonType"), "S4U")
        self.assertEqual(texto("./Principals/Principal/RunLevel"), "LeastPrivilege")
        self.assertEqual(texto("./Settings/ExecutionTimeLimit"), "PT0S")
        self.assertEqual(texto("./Settings/StopIfGoingOnBatteries"), "false")
        self.assertEqual(texto("./Actions/Exec/WorkingDirectory"), pasta)
        self.assertTrue(texto("./Actions/Exec/Command").endswith("pythonw.exe"))
        self.assertIn("iniciar.py\" --segundo-plano", texto("./Actions/Exec/Arguments"))

    def test_ativar(self):
        deu_certo, saida = self.ativar([True])
        self.assertTrue(deu_certo)
        self.assertEqual(self.verbos(), ["/end", "/create", "/run"])
        self.assertIn("<LogonType>S4U</LogonType>", self.tarefas[0])
        self.assertIn("sem precisar entrar no Windows", saida)
        regras = [c for c in self.comandos if c[0] == "netsh" and c[3] == "add"]
        self.assertEqual(len(regras), 2)
        self.assertIn("remoteip=localsubnet", regras[1])

    def test_conta_que_nao_deixa_liga_ao_entrar(self):
        deu_certo, saida = self.ativar([False, True])
        self.assertTrue(deu_certo)
        self.assertEqual(self.verbos(), ["/end", "/create", "/run", "/end", "/delete",
                                         "/create", "/run"])
        self.assertNotIn("BootTrigger", self.tarefas[1])
        self.assertIn("<LogonType>InteractiveToken</LogonType>", self.tarefas[1])
        self.assertIn("ressalva", saida)

    def test_se_nada_funcionar_nao_deixa_tarefa(self):
        deu_certo, saida = self.ativar([False, False])
        self.assertFalse(deu_certo)
        self.assertEqual(self.verbos()[-1], "/delete")
        self.assertIn("NÃO FOI POSSÍVEL", saida)

    def test_desliga_mesmo_se_o_windows_nao_encerrar(self):
        with open(os.path.join(self.pasta, "servidor.pid"), "w") as arquivo:
            arquivo.write("4321")
        with mock.patch.object(inicio_automatico, "rodar", self.rodar), \
                mock.patch.object(inicio_automatico.config, "PASTA_DO_SISTEMA", self.pasta), \
                mock.patch.object(inicio_automatico, "porta_liberada",
                                  side_effect=[False, True]):
            self.assertTrue(inicio_automatico.desligar_servidor(5000))
        self.assertEqual(self.comandos[-1][0], "taskkill")
        self.assertIn("PID eq 4321", self.comandos[-1])
        self.assertIn("pythonw.exe", self.comandos[-1])

    def test_nao_pede_administrador_em_circulo(self):
        with mock.patch.object(inicio_automatico.os, "name", "nt"), \
                mock.patch.object(inicio_automatico, "eh_administrador", return_value=False), \
                mock.patch.object(inicio_automatico, "pedir_administrador") as pedir, \
                mock.patch("builtins.input", return_value=""), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(inicio_automatico.principal(["ativar", "S-1-5-21-7"]), 1)
        pedir.assert_not_called()

    def test_janela_do_sistema_aberta(self):
        deu_certo, saida = self.ativar([True], porta_ocupada=True)
        self.assertFalse(deu_certo)
        self.assertEqual(self.verbos(), ["/end"])
        self.assertIn("continua em uso", saida)

    def test_desativar(self):
        with mock.patch.object(inicio_automatico, "rodar", self.rodar), \
                mock.patch.object(inicio_automatico, "porta_ocupada", return_value=False), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(inicio_automatico.desativar())
        self.assertEqual(self.verbos(), ["/end", "/query", "/delete"])
        self.assertEqual(self.comandos[-1][3], "delete")

    def test_pede_administrador_levando_a_conta_de_quem_abriu(self):
        with mock.patch.object(inicio_automatico.os, "name", "nt"), \
                mock.patch.object(inicio_automatico, "usuario_atual", return_value="S-1-5-21-7"), \
                mock.patch.object(inicio_automatico, "eh_administrador", return_value=False), \
                mock.patch.object(inicio_automatico, "pedir_administrador",
                                  return_value=True) as pedir:
            self.assertEqual(inicio_automatico.principal(["ativar"]), 0)
        pedir.assert_called_once_with("ativar", "S-1-5-21-7")

    def test_porta_ocupada(self):
        servidor = socket.socket()
        servidor.bind(("127.0.0.1", 0))
        servidor.listen()
        porta = servidor.getsockname()[1]
        self.assertTrue(rede.porta_ocupada(porta))
        servidor.close()
        self.assertFalse(rede.porta_ocupada(porta))


class SegundoPlano(Base):
    def ligar(self, preparar):
        with mock.patch.object(iniciar, "anotar_no_registro"), \
                mock.patch.object(iniciar, "porta_ocupada", return_value=False), \
                mock.patch.object(iniciar, "anotar_processo"), \
                mock.patch.object(iniciar, "preparar_app", side_effect=preparar), \
                mock.patch.object(iniciar.backup, "iniciar_agendador") as agendador, \
                mock.patch.object(iniciar, "servir") as servir, \
                mock.patch.object(iniciar.time, "sleep") as esperar:
            iniciar.principal(["--segundo-plano"])
        return agendador, servir, esperar

    def test_espera_o_disco_aparecer_e_liga(self):
        sumiu = armazenamento.PastaIndisponivel("disco desligado")
        with self.assertLogs(level="INFO") as registro:
            agendador, servir, esperar = self.ligar([sumiu, sumiu, self.app])
        self.assertEqual(esperar.call_count, 2)
        servir.assert_called_once_with(self.app)
        agendador.assert_called_once()
        self.assertEqual(sum("disco desligado" in linha for linha in registro.output), 1)

    def test_janela_avisa_que_ja_esta_ligado(self):
        saida = io.StringIO()
        with mock.patch.object(iniciar, "porta_ocupada", return_value=True), \
                mock.patch.object(iniciar, "preparar_app") as preparar, \
                mock.patch.object(iniciar.logging, "basicConfig"), \
                contextlib.redirect_stdout(saida), self.assertRaises(SystemExit):
            iniciar.principal([])
        preparar.assert_not_called()
        self.assertIn("JÁ ESTÁ LIGADO", saida.getvalue())


# Formato do banco da primeira versão (tinha nome, número de série e status)
VERSAO_1 = """
CREATE TABLE tecnicos (id INTEGER PRIMARY KEY, nome TEXT NOT NULL, ativo INTEGER NOT NULL DEFAULT 1);
CREATE TABLE equipamentos (id INTEGER PRIMARY KEY, nome TEXT NOT NULL, modelo TEXT NOT NULL DEFAULT '',
  serie TEXT NOT NULL DEFAULT '', setor TEXT NOT NULL DEFAULT '', garantia TEXT,
  criado_em TEXT NOT NULL, atualizado_em TEXT NOT NULL);
CREATE TABLE manuais (id INTEGER PRIMARY KEY, equipamento_id INTEGER NOT NULL REFERENCES equipamentos(id),
  titulo TEXT NOT NULL, arquivo TEXT NOT NULL, nome_original TEXT NOT NULL,
  tecnico_id INTEGER NOT NULL REFERENCES tecnicos(id), criado_em TEXT NOT NULL, removido_em TEXT);
CREATE TABLE problemas (id INTEGER PRIMARY KEY, equipamento_id INTEGER NOT NULL REFERENCES equipamentos(id),
  descricao TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'aberto',
  tecnico_id INTEGER NOT NULL REFERENCES tecnicos(id), criado_em TEXT NOT NULL, atualizado_em TEXT NOT NULL);
CREATE TABLE solucoes (id INTEGER PRIMARY KEY, problema_id INTEGER NOT NULL REFERENCES problemas(id),
  descricao TEXT NOT NULL, status TEXT NOT NULL,
  tecnico_id INTEGER NOT NULL REFERENCES tecnicos(id), criado_em TEXT NOT NULL);
CREATE TABLE fotos (id INTEGER PRIMARY KEY, problema_id INTEGER NOT NULL REFERENCES problemas(id),
  solucao_id INTEGER REFERENCES solucoes(id), arquivo TEXT NOT NULL, nome_original TEXT NOT NULL,
  tecnico_id INTEGER NOT NULL REFERENCES tecnicos(id), criado_em TEXT NOT NULL);
CREATE TABLE historico (id INTEGER PRIMARY KEY, equipamento_id INTEGER NOT NULL REFERENCES equipamentos(id),
  problema_id INTEGER REFERENCES problemas(id), tecnico_id INTEGER REFERENCES tecnicos(id),
  descricao TEXT NOT NULL, criado_em TEXT NOT NULL);
INSERT INTO tecnicos VALUES (1, 'Ana', 1);
INSERT INTO equipamentos VALUES (1,'Impressora da portaria','ZT230','SN1','Portaria',NULL,'2026-01-01 08:00:00','2026-01-01 08:00:00');
INSERT INTO equipamentos VALUES (2,'Impressora do estoque','zt-230','','Estoque',NULL,'2026-01-02 08:00:00','2026-01-02 08:00:00');
INSERT INTO equipamentos VALUES (3,'Nobreak da sala','','','',NULL,'2026-01-03 08:00:00','2026-01-03 08:00:00');
INSERT INTO problemas VALUES (1,1,'Não imprime','resolvido',1,'2026-02-01 08:00:00','2026-02-01 09:00:00');
INSERT INTO problemas VALUES (2,2,'Papel enrosca','aberto',1,'2026-02-02 08:00:00','2026-02-02 08:00:00');
INSERT INTO solucoes VALUES (1,1,'Limpar a cabeça','resolvido',1,'2026-02-01 09:00:00');
INSERT INTO solucoes VALUES (2,1,'','resolvido',1,'2026-02-01 09:30:00');
INSERT INTO fotos VALUES (1,1,2,'arquivos/fotos/a.png','a.png',1,'2026-02-01 09:30:00');
INSERT INTO manuais VALUES (1,2,'Guia','arquivos/manuais/g.pdf','g.pdf',1,'2026-02-03 08:00:00',NULL);
INSERT INTO historico VALUES (1,2,2,1,'Problema #2 aberto','2026-02-02 08:00:00');
"""


class AtualizacaoDaPrimeiraVersao(Base):
    def test_dados_antigos_continuam(self):
        os.remove(os.path.join(self.dados, "sistema.db"))
        antigo = sqlite3.connect(os.path.join(self.dados, "sistema.db"))
        antigo.executescript(VERSAO_1)
        antigo.close()
        banco.preparar(self.dados)
        banco.preparar(self.dados)  # rodar de novo não muda nada

        self.assertEqual([tuple(x) for x in self.consultar(
            "SELECT id, modelo FROM equipamentos ORDER BY id")],
            [(1, "ZT230"), (3, "Nobreak da sala")])
        self.assertEqual({x["equipamento_id"] for x in self.consultar("SELECT * FROM problemas")}, {1})
        self.assertEqual(len(self.consultar("SELECT * FROM manuais WHERE equipamento_id = 1")), 1)
        self.assertEqual(len(self.consultar("SELECT * FROM solucoes")), 1)
        self.assertIsNone(self.consultar("SELECT solucao_id FROM fotos")[0]["solucao_id"])
        self.assertEqual(self.consultar("PRAGMA foreign_key_check"), [])
        self.assertTrue(os.path.exists(
            os.path.join(self.dados, "sistema_antes_da_atualizacao.db")))

        _, pagina = self.ler("/equipamentos/1")
        self.assertIn("Limpar a cabeça", pagina)
        self.assertIn("Impressora da portaria (série/patrimônio SN1)", pagina)
        self.assertIn("Problemas resolvidos (1)", pagina)  # o sem solução não aparece
        _, pagina = self.ler("/problemas/2")
        self.assertIn("ainda não tem solução", pagina)


if __name__ == "__main__":
    unittest.main()
