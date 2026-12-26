"""Imported as sitecustomize only in the verifier's temporary test processes."""
import sys


def local_network_only(event, args):
    if event in ("socket.connect", "socket.sendto"):
        address = args[-1]
        if not isinstance(address, tuple):  # Local Unix domain sockets.
            return
        host = address[0]
    elif event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"):
        host = args[0]
    else:
        return
    if host not in ("127.0.0.1", "::1", "localhost", None):
        raise OSError("External network disabled for offline tests")


sys.addaudithook(local_network_only)
