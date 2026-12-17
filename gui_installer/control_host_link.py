"""Write path from the Control Host's Control Center to the Control Center of its PiFinder Client (#834, step 4).

Until now one Control Center could only read another (server._cc_proxy_get). Writing needs its own rule on the client: its normal
rule (server.Handler._require_host) lets only the page that holds control change anything, and nobody holds it from the Control
Host. The new rule lives in its own URL space, /api/control_host/<action>:
  - the same login as for reading (the stellarmate password),
  - only when this computer is a PiFinder Client (its role choice is "client"),
  - only actions listed in server._CONTROL_HOST_ACTIONS.
Every other URL keeps the old rule. A PiFinder Host or a PiFinder Client alone never calls this; nothing there changes.

This module holds the parts without I/O: what a failed call means for the user, in words.
"""

PREFIX = "/api/control_host/"

# problem codes of a failed call
UNREACHABLE = "unreachable"       # nothing answers on the Control Center ports
PASSWORD = "password"             # the client refuses this login (and the fleet default "smate")
OLD_VERSION = "old_version"       # the client answers, but does not know this URL: it has not been updated
NOT_CLIENT = "not_client"         # the client's Control Center is not in the role PiFinder Client
REFUSED = "refused"               # the client knows the action and said no (its text is in "error")
FAILED = "failed"                 # anything else


def classify(status, body):
    """(problem code or None, message from the client or '') for an HTTP answer. status None = no answer at all."""
    if status is None:
        return UNREACHABLE, ""
    if status == 200 and isinstance(body, dict) and body.get("success", True) is not False:
        return None, ""
    message = body.get("error", "") if isinstance(body, dict) else ""
    if status == 401:
        return PASSWORD, message
    # A client without this feature answers a POST under the new prefix with its old rules: 404, or 428/409 from the page-lease rule
    # ("missing client id", measured on a Pi 4 on dev 51e1b47). Every refusal of the new rule carries a "code".
    if status in (404, 409, 428) and not (isinstance(body, dict) and body.get("code")):
        return OLD_VERSION, message
    if isinstance(body, dict) and body.get("code") == NOT_CLIENT:
        return NOT_CLIENT, message
    if status in (409, 400, 200):
        return REFUSED, message
    return FAILED, message


def describe(problem, host, message=""):
    """One sentence for the page: what is wrong with the PiFinder Client at `host` and what the user does about it."""
    texts = {
        UNREACHABLE: "The Control Center of the PiFinder Client (%s) does not answer. Is the computer on and in the network?",
        PASSWORD: "The PiFinder Client (%s) does not accept this login. Both computers need the same password for the account "
                  "stellarmate. Change it on one of them.",
        OLD_VERSION: "The PiFinder Client (%s) runs an older version of PiFinder_Stellarmate and cannot take this from the Control "
                     "Host. Update it, then try again.",
        NOT_CLIENT: "The computer at %s is not set to the role PiFinder Client, so it does not take changes from the Control Host.",
    }
    if problem in texts:
        return texts[problem] % host
    return ("The PiFinder Client (%s) did not do it: %s" % (host, message)) if message else (
        "The PiFinder Client (%s) did not do it." % host)
