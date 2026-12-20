#!/usr/bin/env python3
"""Control Host: what a PiFinder Client without a Control Center is (#834, stock PiFinder).

    python3 test_tools/stock_client_status_test.py

_stock_client_status() asks the PiFinder's own web server. A stand-in answers /api/status: once like PiFinder's own software
(no PFSM fields) -> "stock"; once with PFSM's fields -> "pfsm_without_control_center"; nothing listening -> None.
"""
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "gui_installer"))
import server  # noqa: E402

BODY = {"stock": {"solve_state": True, "location": {"lat": 49.5, "lon": 8.4, "lock": True},
                  "solution": {"RA": 10.0, "Dec": 40.0, "solve_source": "CAM", "last_solve_success": 1.0}}}
BODY["pfsm"] = dict(BODY["stock"], fake_solve_active=False)


def serve(kind):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            data = json.dumps(BODY[kind]).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


class StockClientTest(unittest.TestCase):
    def test_kinds(self):
        for kind, expect in (("stock", "stock"), ("pfsm", "pfsm_without_control_center")):
            httpd = serve(kind)
            try:
                answer = server._stock_client_status("127.0.0.1", ports=(str(httpd.server_address[1]),))
            finally:
                httpd.shutdown()
            self.assertEqual(answer["kind"], expect)
            self.assertTrue(answer["success"] and answer["reachable"])
            self.assertIsNone(answer["mode"])
            self.assertEqual(answer["position"]["ra"], 10.0)

    def test_nothing_answers(self):
        self.assertIsNone(server._stock_client_status("127.0.0.1", ports=("1",)))


if __name__ == "__main__":
    unittest.main()
