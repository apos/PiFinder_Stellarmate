"""Does an indiserver still answer (#834)? A hung one accepts connections but sends nothing back, and the page then only showed
"The Bridge is not running", which sends the user the wrong way.

Read only: one short question per check, nothing is restarted here.
"""
import socket
import time

# indiserver answers a ping itself. getProperties would make every driver define all its properties again, to every connected
# client: a client that does not read then has megabytes queued per check, until the server hangs (seen on a Pi 5 after 12 h).
ASK = b'<pingRequest uid="pfsm-health"/>\n'
# Several failed checks in a row, not one: an indiserver can be silent for half a minute and recover (#385).
FAILURES_UNTIL_HUNG = 3


def _machine_is_up(host, port):
    """Whether the computer of a server answers, asked on the Control Center's port."""
    if host.startswith("127."):
        return True
    try:
        socket.create_connection((host, port), timeout=3).close()
        return True
    except ConnectionRefusedError:
        return True
    except OSError:
        return False


def probe(host, port, timeout=6.0, machine_is_up=lambda host: _machine_is_up(host, 8777), connect=socket.create_connection):
    """"ok" (it answered), "silent" (hung) or "down" (not running, or its computer cannot be reached)."""
    try:
        sock = connect((host, port), timeout=3)
    except socket.timeout:
        # A hung server soon takes no new connections either (measured 2026-12-14). A computer that is off looks the same.
        return "silent" if machine_is_up(host) else "down"
    except OSError:
        return "down"
    with sock:
        try:
            sock.settimeout(timeout)
            sock.sendall(ASK)
            return "ok" if sock.recv(1) else "down"   # closed on us: stopping, not hung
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
