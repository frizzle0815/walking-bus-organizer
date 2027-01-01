"""Lokaler TLS-Integrationstest ohne externe Zustellung oder produktive Zugangsdaten."""

import socket
import socketserver
import ssl
import tempfile
from email import message_from_bytes
from email.policy import default
from threading import Thread
from unittest.mock import patch

from werkzeug.serving import make_ssl_devcert
from mitlaufen import mail


class Receiver(socketserver.StreamRequestHandler):
    def secure(self):
        self.connection = self.server.context.wrap_socket(self.connection, server_side=True)
        self.rfile = self.connection.makefile("rb")

    def reply(self, line):
        self.connection.sendall(line + b"\r\n")

    def handle(self):
        self.connection.settimeout(4)
        if self.server.implicit:
            self.secure()
        self.reply(b"220 localhost")
        authenticated = False
        while line := self.rfile.readline():
            command = line.split()[0].upper()
            if command == b"EHLO":
                feature = b"AUTH PLAIN" if isinstance(self.connection, ssl.SSLSocket) else b"STARTTLS"
                self.reply(b"250-localhost\r\n250 " + feature)
            elif command == b"STARTTLS":
                self.reply(b"220 Ready")
                self.secure()
            elif command == b"AUTH":
                assert isinstance(self.connection, ssl.SSLSocket)
                authenticated = True
                self.reply(b"235 OK")
            elif command == b"DATA":
                assert authenticated
                self.reply(b"354 Data")
                content = []
                while part := self.rfile.readline():
                    if part == b".\r\n":
                        break
                    content.append(part)
                self.server.received.append(message_from_bytes(b"".join(content), policy=default))
                self.reply(b"250 OK")
            elif command in (b"MAIL", b"RCPT"):
                self.reply(b"250 OK")
            else:
                self.reply(b"500 Unknown")
        self.connection.close()


def exercise():
    with tempfile.TemporaryDirectory() as folder, socketserver.TCPServer(
        ("127.0.0.1", 0), Receiver
    ) as server:
        cert, key = make_ssl_devcert(folder + "/cert", host="localhost")
        server.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.context.load_cert_chain(cert, key)
        client = ssl.create_default_context(cafile=cert)
        server.received = []
        for port in (465, 587):
            server.implicit = port == 465
            worker = Thread(target=server.handle_request, daemon=True)
            worker.start()
            config = dict(
                name="Laufgruppe",
                sender="team@example.org",
                host="localhost",
                port=port,
                username="test",
                password="test",
            )
            with patch.object(
                mail,
                "public_socket",
                side_effect=lambda *_: socket.create_connection(server.server_address),
            ), patch.object(mail.ssl, "create_default_context", return_value=client):
                mail.send(config, "admin@example.org", "Grüße", "Testinhalt", str(port))
            worker.join(5)
            message = server.received.pop()
            assert message["Subject"] == "Grüße" and message["To"] == "admin@example.org"
            assert message["Message-ID"] == f"<{port}@example.org>"
            assert message.get_content().strip() == "Testinhalt"
            print(f"TLS {port} OK")


if __name__ == "__main__":
    exercise()
