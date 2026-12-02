"""Production entry point (Render, any WSGI host):

    gunicorn wsgi:app --workers 1 --threads 8 --timeout 120

Keep --workers 1: running campaigns live in this process.
"""
import logging

from wa_sender.web import create_app

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
app = create_app()
