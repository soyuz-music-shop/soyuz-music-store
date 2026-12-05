"""Bind integration ASGI only to an explicitly provisioned IPv4 address."""
import ipaddress, os, socket
ALIAS='soyuz-store-integration'
PORT=8080

def verified_socket(address):
    ip=ipaddress.IPv4Address(address)
    if not ip.is_private or ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_link_local:
        raise ValueError('invalid_private_bind')
    resolved={x[4][0] for x in socket.getaddrinfo(ALIAS,PORT,socket.AF_INET,socket.SOCK_STREAM)}
    if resolved!={str(ip)}: raise ValueError('integration_dns_mismatch')
    sock=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
    try:
        sock.bind((str(ip),PORT));sock.listen(128)
        return sock
    except BaseException:
        sock.close();raise

def main():
    import uvicorn
    from app.private_shadow_app import factory
    with verified_socket(os.environ['SOYUZ_INTEGRATION_BIND_IP']) as sock:
        config=uvicorn.Config(factory(),host=os.environ['SOYUZ_INTEGRATION_BIND_IP'],port=PORT,access_log=False,proxy_headers=False,log_level='warning')
        uvicorn.Server(config).run(sockets=[sock])

if __name__=='__main__':main()
