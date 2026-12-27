"""Liga o servidor. Deixe a janela aberta enquanto o sistema estiver em uso."""
import logging
import sys

from waitress import serve

import armazenamento
import backup
from app import preparar_app
from rede import enderecos_na_rede


def principal():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s")
    try:
        app = preparar_app()
    except armazenamento.PastaIndisponivel as erro:
        print("\n%s\n" % erro)
        sys.exit(1)
    porta = app.config["PORTA"]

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
        serve(app, host="0.0.0.0", port=porta, threads=8)
    except OSError as erro:
        print("\nNão foi possível ligar o servidor: %s" % erro)
        print("Talvez ele já esteja aberto em outra janela (porta %d em uso)." % porta)
        sys.exit(1)


if __name__ == "__main__":
    principal()
