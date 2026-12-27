"""Liga o servidor.

Pelo iniciar.bat ele abre com uma janela, que precisa ficar aberta.
Com --segundo-plano é como o Windows liga sozinho (ver inicio_automatico.py):
sem janela, anotando o que acontece no arquivo registro.log.
"""
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler

from waitress import serve

import armazenamento
import backup
import config
from app import preparar_app
from rede import enderecos_na_rede, porta_ocupada

REGISTRO = os.path.join(config.PASTA_DO_SISTEMA, "registro.log")
# usado para desligar o servidor que foi ligado sem janela
NUMERO_DO_PROCESSO = os.path.join(config.PASTA_DO_SISTEMA, "servidor.pid")
SEGUNDOS_ENTRE_TENTATIVAS = 30
FORMATO_DO_REGISTRO = "%(asctime)s  %(message)s"


def servir(app):
    serve(app, host="0.0.0.0", port=app.config["PORTA"], threads=8)


def ligar_com_janela():
    logging.basicConfig(level=logging.INFO, format=FORMATO_DO_REGISTRO)
    porta = config.PORTA
    if porta_ocupada(porta):
        print("\nO sistema provavelmente JÁ ESTÁ LIGADO (em outra janela, ou sozinho,")
        print("pelo início automático): a porta %d está em uso." % porta)
        print("Abra no navegador:  http://localhost:%d\n" % porta)
        sys.exit(1)
    try:
        app = preparar_app()
    except armazenamento.PastaIndisponivel as erro:
        print("\n%s\n" % erro)
        sys.exit(1)

    print("=" * 60)
    print("Registros da AT ligado. NÃO FECHE ESTA JANELA.")
    print()
    print("Neste computador:   http://localhost:%d" % porta)
    for ip in enderecos_na_rede():
        print("Na rede (celular):  http://%s:%d" % (ip, porta))
    print("=" * 60)
    sys.stdout.flush()

    backup.iniciar_agendador(app.config)
    try:
        servir(app)
    except OSError as erro:
        print("\nNão foi possível ligar o servidor: %s" % erro)
        print("Talvez ele já esteja aberto em outra janela (porta %d em uso)." % porta)
        sys.exit(1)


def anotar_no_registro():
    """Sem janela não há onde mostrar mensagens: vai tudo para o registro.log."""
    if sys.stdout is None or sys.stderr is None:  # é assim no pythonw
        sys.stdout = sys.stderr = open(os.devnull, "w")
    try:
        destino = RotatingFileHandler(REGISTRO, maxBytes=500000, backupCount=2,
                                      encoding="utf-8")
    except OSError:
        destino = logging.NullHandler()
    logging.basicConfig(level=logging.INFO, format=FORMATO_DO_REGISTRO, handlers=[destino])


def anotar_processo():
    try:
        with open(NUMERO_DO_PROCESSO, "w") as arquivo:
            arquivo.write(str(os.getpid()))
    except OSError:
        logging.exception("Não consegui gravar %s", NUMERO_DO_PROCESSO)


def ligar_em_segundo_plano():
    """Sem janela e sem ninguém olhando: se algo falhar, continua tentando.

    Logo depois de ligar o computador, um disco externo ou a rede podem
    demorar a aparecer.
    """
    anotar_no_registro()
    porta = config.PORTA
    agendador_ligado = False
    ultimo_problema = None
    while True:
        try:
            if porta_ocupada(porta):
                raise RuntimeError("a porta %d já está em uso" % porta)
            app = preparar_app()
            if not agendador_ligado:
                backup.iniciar_agendador(app.config)
                agendador_ligado = True
            logging.info("Registros da AT ligado: http://localhost:%d", porta)
            for ip in enderecos_na_rede():
                logging.info("Na rede: http://%s:%d", ip, porta)
            anotar_processo()
            servir(app)
            return
        except Exception as erro:
            if str(erro) != ultimo_problema:  # não enche o registro com o mesmo aviso
                ultimo_problema = str(erro)
                logging.error("Ainda não consegui ligar (%s). Vou continuar tentando.", erro,
                              exc_info=not isinstance(erro, (armazenamento.PastaIndisponivel,
                                                             RuntimeError)))
        time.sleep(SEGUNDOS_ENTRE_TENTATIVAS)


def principal(argumentos):
    if "--segundo-plano" in argumentos:
        ligar_em_segundo_plano()
    else:
        ligar_com_janela()


if __name__ == "__main__":
    principal(sys.argv[1:])
