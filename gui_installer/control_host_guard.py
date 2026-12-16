"""Control host: let go of a PiFinder that has become a PiFinder host again (#834).

A Control host imports the INDI devices of its PiFinder client ("Remote:" field, "@host:port") and the Mount Bridge reads that
PiFinder over HTTP. When the user switches that PiFinder back to "PiFinder host", it drives its own mount: the Control host must
neither keep its devices (measured 2026-12-14: its indiserver stops answering) nor forward anything to its own mount.

The guard acts only on an explicit answer "PiFinder host" from the Control Center of a PiFinder that is in use from here. It
takes the remote entry out of the running indiserver and stops the Mount Bridge, and puts both back when that PiFinder is a
PiFinder Client again. Profiles, Ekos settings and the coupling are not changed. A device that is itself a PiFinder host or
client, a stock PiFinder and an unreachable PiFinder are left alone.
"""
import os
import re
import socket
import subprocess
import threading
import time

BRIDGE_DRIVER = 'indi_pifinder_mount_bridge "PiFinder Mount Bridge"'


def _split_address(address):
    host, _, port = address.rpartition(":")
    return host.strip("[]").removeprefix("::ffff:"), int(port)


def is_local(host):
    """Whether `host` is this computer (only a local address can be bound to)."""
    if host in ("", "localhost", "::1") or host.startswith("127."):
        return True
    try:
        info = socket.getaddrinfo(host, 0, type=socket.SOCK_DGRAM)[0]
        with socket.socket(info[0], socket.SOCK_DGRAM) as probe:
            probe.bind(info[4])
        return True
    except OSError:
        return False


def _server_args(pid, proc="/proc"):
    try:
        with open(os.path.join(proc, str(pid), "cmdline"), "rb") as f:
            args = f.read().decode(errors="replace").split("\0")
    except OSError:
        return None
    if not args or os.path.basename(args[0]) != "indiserver":
        return None
    values = dict(zip(args, args[1:]))
    return {"port": int(values.get("-p", 7624)), "fifo": values.get("-f")}


def parse_links(ss_output, server_args=_server_args):
    """The TCP connections of the local indiservers, from `ss -tnpH state established` (columns: Recv-Q, Send-Q, local, peer,
    process): (outgoing, incoming). Outgoing: to another indiserver, with the FIFO of the server that holds it. Incoming:
    clients of a local indiserver."""
    outgoing, incoming = [], []
    for line in ss_output.splitlines():
        fields = line.split()
        pids = re.findall(r'\("indiserver",pid=(\d+)', line)
        if len(fields) < 5 or not pids:
            continue
        server = server_args(pids[0])
        if not server:
            continue
        try:
            (_, local_port), (peer, peer_port) = _split_address(fields[-3]), _split_address(fields[-2])
        except ValueError:
            continue
        if local_port == server["port"]:
            incoming.append({"host": peer, "server_port": server["port"]})
        else:
            outgoing.append({"host": peer, "port": peer_port, "fifo": server["fifo"]})
    return outgoing, incoming


def links():
    try:
        out = subprocess.run(["ss", "-tnpH", "state", "established"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return [], []
    return parse_links(out.stdout)


def send(fifo, command):
    """One command to an indiserver's FIFO; never blocks when nothing reads it."""
    fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
    try:
        os.write(fd, (command + "\n").encode())
    finally:
        os.close(fd)


class Guard:
    """One tick() every few seconds. `state` is None, or what was taken away: {"host", "port", "fifo", "bridge_fifo",
    "ekos_was_connected", "since"}. It is saved with the Control Center's state, so a restart does not forget it."""

    def __init__(self, *, role_choice, bridge_host, peer_role, bridge_fifo, bridge_running, ekos_connected, ekos_connect,
                 save, log, links=links, send=send, is_local=is_local, sleep=time.sleep):
        self.state = None
        self._role_choice, self._bridge_host, self._peer_role = role_choice, bridge_host, peer_role
        self._bridge_fifo, self._bridge_running = bridge_fifo, bridge_running
        self._ekos_connected, self._ekos_connect = ekos_connected, ekos_connect
        self._save, self._log, self._links, self._send = save, log, links, send
        self._is_local, self._sleep = is_local, sleep
        self._lock = threading.Lock()

    def active(self):
        return self.state is not None

    def tick(self):
        with self._lock:
            if self._role_choice() in ("host", "client"):   # this device has its own PiFinder, or is one: nothing to guard
                if self.state:
                    self._drop("this device is now a PiFinder " + self._role_choice())
                return
            outgoing = [link for link in self._links()[0] if not self._is_local(link["host"])]
            if self.state:
                self._while_detached(outgoing)
                return
            candidates = {link["host"]: link for link in outgoing}
            host = self._bridge_host()
            if host and not self._is_local(host):
                candidates.setdefault(host, None)
            for host, link in candidates.items():
                if self._peer_role(host) == "host":
                    self._detach(host, link)
                    return

    def _detach(self, host, link):
        self._log(f"The PiFinder at {host} is a PiFinder host now and drives its own mount: disconnecting it and stopping "
                  "the Mount Bridge here.")
        was_connected = self._ekos_connected()
        self.state = {"host": host, "port": link and link["port"], "fifo": link and link["fifo"], "bridge_fifo": None,
                      "ekos_was_connected": was_connected, "since": time.time()}
        self._stop_bridge()   # first: it reads the PiFinder over HTTP and must not forward anything any more
        if link:
            self._command(link["fifo"], f'stop "@{host}:{link["port"]}"')
        self._save()
        if was_connected:
            self._sleep(5)
            if not self._ekos_connected():
                self._ekos_connect()

    def _while_detached(self, outgoing):
        state = self.state
        host = state["host"]
        configured = self._bridge_host()   # None while the Bridge is stopped
        if configured and configured != host and not self._is_local(configured):
            self._drop(f"the Mount Bridge now points to {configured}")
            return
        role = self._peer_role(host)
        link = next((link for link in outgoing if link["host"] == host), None)
        if role == "client":
            self._reattach(link)
            return
        if self._bridge_running():   # Ekos or the page started it again
            self._stop_bridge()
            self._save()
        if link and role == "host":   # Ekos was restarted and brought the remote entry back
            self._log(f"The PiFinder at {host} is connected again but is still a PiFinder host: disconnecting it.")
            state.update(port=link["port"], fifo=link["fifo"])
            self._command(link["fifo"], f'stop "@{host}:{link["port"]}"')
            self._save()

    def _reattach(self, link):
        state = self.state
        self._log(f"The PiFinder at {state['host']} is a PiFinder Client again: connecting it and starting the Mount Bridge.")
        if state["fifo"] and not link and os.path.exists(state["fifo"]):
            self._command(state["fifo"], f'start "@{state["host"]}:{state["port"]}"')
        if state["bridge_fifo"] and not self._bridge_running() and os.path.exists(state["bridge_fifo"]):
            self._command(state["bridge_fifo"], "start " + BRIDGE_DRIVER)
        self.state = None
        self._save()
        if state["ekos_was_connected"]:
            self._sleep(8)
            self._ekos_connect()

    def _stop_bridge(self):
        if not self._bridge_running():
            return
        fifo = self._bridge_fifo()   # before stopping: afterwards there is no process left to ask
        self._command(fifo, "stop " + BRIDGE_DRIVER)
        self.state["bridge_fifo"] = fifo

    def _drop(self, why):
        self._log(f"No longer holding back the PiFinder at {self.state['host']}: {why}.")
        self.state = None
        self._save()

    def _command(self, fifo, command):
        try:
            self._send(fifo, command)
        except (OSError, TypeError) as e:   # no FIFO, or no indiserver reading it
            self._log(f"Could not send '{command}' to indiserver ({fifo}): {e}")
