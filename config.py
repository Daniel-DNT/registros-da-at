"""Configurações do sistema. Altere aqui e depois reinicie o servidor.

As pastas de dados e de backup também podem ser escolhidas na tela Sistema,
abrindo o sistema no próprio servidor (http://localhost:5000). A escolha feita
na tela vale mais que a deste arquivo.
"""
import os

PASTA_DO_SISTEMA = os.path.dirname(os.path.abspath(__file__))

# Banco de dados e arquivos enviados (PDFs e fotos)
PASTA_DADOS = os.path.join(PASTA_DO_SISTEMA, "dados")
PASTA_BACKUP = os.path.join(PASTA_DO_SISTEMA, "backups")

BACKUP_A_CADA_HORAS = 24
DIAS_DE_BACKUP_GUARDADOS = 30  # quantas cópias diárias do banco manter

# Aviso de disco quase cheio no computador servidor
AVISO_DISCO_PERCENTUAL = 90  # avisa quando o uso passa disto...
AVISO_DISCO_GB_LIVRES = 2    # ...ou quando sobra menos que isto

PORTA = 5000
TAMANHO_MAXIMO_ENVIO_MB = 100

EXTENSOES_MANUAL = {"pdf", "jpg", "jpeg", "png", "webp", "gif"}
EXTENSOES_FOTO = {"jpg", "jpeg", "png", "webp", "gif"}
