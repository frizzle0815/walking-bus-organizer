"""Registrierungsdienst mit lokaler Bereinigung, auch ohne Seitenaufrufe."""

from threading import Thread
from time import sleep

worker_class = "gthread"
threads = 4
workers = 1
timeout = 40
accesslog = None
errorlog = "-"


def post_worker_init(worker):
    from mitlaufen.mail import dispatch
    from mitlaufen.maintenance import cleanup

    def send_mail():
        while True:
            try:
                with worker.wsgi.app_context():
                    dispatch()
            except Exception as exc:
                worker.log.error("Mailversand fehlgeschlagen (%s)", type(exc).__name__)
            sleep(10)

    Thread(target=send_mail, daemon=True, name="Benachrichtigungen").start()

    def maintain():
        while True:
            try:
                with worker.wsgi.app_context():
                    cleanup()
            except Exception as exc:
                worker.log.error("Bereinigung fehlgeschlagen (%s)", type(exc).__name__)
            sleep(60)

    Thread(target=maintain, daemon=True, name="Aufbewahrungsfristen").start()
