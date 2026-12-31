"""Self-heal after the indiserver was restarted or a remote driver was dropped (#891, #892). Pure decisions, no I/O: server.py
gathers the state and carries out the action.

EkosHeal: the indiserver ended itself and Ekos is Idle (its log then ends with "good bye"; a Stop by the user kills the server
without that line). Or the indiserver answers, but Ekos sits in "Error", or in "Idle" while still reporting a connected INDI session. Ekos does
not leave either state on its own; Stop and Start in Ekos repair both (measured 2026-12-29).

RemoteHeal: the profile has the PiFinder Client as remote driver, the client answers again, but the local indiserver has no PiFinder
driver: the Web Manager gives up after three restarts and nothing else adds it again.
"""
EKOS_IDLE, EKOS_PENDING, EKOS_SUCCESS, EKOS_ERROR = 0, 1, 2, 3


class _Heal:
    AFTER_S = 30.0      # the state has to last: a profile start passes through all of these states
    COOLDOWN_S = 90.0
    MAX_ATTEMPTS = 3    # in a row; a healthy state starts over

    def __init__(self):
        self.since = None
        self.last = None
        self.attempts = 0

    def _due(self, broken, now):
        if not broken:
            self.since = None
            return False
        if self.since is None:
            self.since = now
        if now - self.since < self.AFTER_S or self.attempts >= self.MAX_ATTEMPTS:
            return False
        if self.last is not None and now - self.last < self.COOLDOWN_S:
            return False
        self.attempts += 1
        self.last = now
        self.since = None
        return True

    def _healthy(self):
        self.attempts = 0
        self.last = None
        self.since = None


class EkosHeal(_Heal):
    def __init__(self):
        super().__init__()
        self.was_connected = False
        self.server_died = False

    def tick(self, ekos, indi, server_ok, server_died, now):
        """True when Ekos is to be stopped and started now."""
        if ekos == EKOS_SUCCESS and indi == EKOS_SUCCESS:
            self.was_connected = True
            self.server_died = False
            self._healthy()
            return False
        self.server_died = self.server_died or server_died
        stopped = ekos == EKOS_IDLE and indi == EKOS_IDLE
        if stopped and not self.server_died:            # the user pressed Stop
            self.was_connected = False
            self._healthy()
            return False
        stuck = ekos == EKOS_ERROR or stopped or (ekos == EKOS_IDLE and indi == EKOS_SUCCESS)
        return self._due(self.was_connected and server_ok and stuck, now)


class RemoteHeal(_Heal):
    def tick(self, has_remote, linked, client_answers, server_ok, now):
        """True when the remote driver is to be started again now. linked: the local indiserver has the PiFinder driver."""
        if linked:
            self._healthy()
            return False
        return self._due(has_remote and server_ok and client_answers, now)
