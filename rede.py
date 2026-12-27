"""Endereços e porta deste computador na rede local."""
import socket


def porta_ocupada(porta):
    """Já tem um servidor atendendo nesta porta, neste computador?"""
    try:
        socket.create_connection(("127.0.0.1", porta), timeout=1).close()
        return True
    except OSError:
        return False


def enderecos_na_rede():
    ips = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # não envia nada, só descobre o IP
            ips.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        ips.extend(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    return list(dict.fromkeys(ip for ip in ips if not ip.startswith("127.")))
