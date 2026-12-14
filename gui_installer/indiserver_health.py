"""Does an indiserver still answer (#834)? A hung one accepts connections but sends nothing back, and the page then only showed
"The Bridge is not running", which sends the user the wrong way.

Read only: one short question per check, nothing is restarted here.
"""
import socket
import time

ASK = b'<getProperties version="1.7"/>\n'
# Several failed checks in a row, not one: an indiserver can be silent for half a minute and recover (#385).
FAILURES_UNTIL_HUNG = 3


def probe(host, port, timeout=6.0):
    """"ok" (it answered), "silent" (connected, no answer) or "down" (nothing to connect to)."""
    try:
        sock = socket.create_connection((host, port), timeout=3)
    except OSError:
        return "down"
    with sock:
        try:
            sock.settimeout(timeout)
            sock.sendall(ASK)
            return "ok" if sock.recv(1) else "silent"
        except socket.timeout:
            return "silent"
        except OSError:
            return "down"


class Monitor:
    """check() asks every server in `servers()` once; hung() lists those that were silent FAILURES_UNTIL_HUNG times in a row.
    A server is (where, host, port), `where` being "local" or "pifinder"."""

    def __init__(self, servers, log, probe=probe):
        self._servers, self._log, self._probe = servers, log, probe
        self._silent = {}

    def check(self):
        servers = self._servers()
        for server in list(self._silent):
            if server not in servers:
                del self._silent[server]
        for server in servers:
            where, host, port = server
            answer = self._probe(host, port)
            count = self._silent.get(server, (0, None))[0]
            if answer == "silent":
                count += 1
                since = self._silent[server][1] if server in self._silent else time.time()
                self._silent[server] = (count, since)
                if count == FAILURES_UNTIL_HUNG:
                    self._log(f"indiserver at {host}:{port} does not answer.")
            elif server in self._silent:
                # "down" ends it too: the hung server is gone (stopped or restarted)
                del self._silent[server]
                if count >= FAILURES_UNTIL_HUNG:
                    self._log(f"indiserver at {host}:{port} is no longer hung.")

    def hung(self):
        return [{"where": where, "host": host, "port": port}
                for (where, host, port), (count, _) in list(self._silent.items()) if count >= FAILURES_UNTIL_HUNG]
