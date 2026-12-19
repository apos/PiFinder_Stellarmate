#include "pifinder_mount_bridge.h"
#include "pifinder_bridge_client.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <sstream>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <memory>
#include <string>

#include <fcntl.h>
#include <sys/file.h>
#include <unistd.h>

#include <curl/curl.h>
#include <nlohmann/json.hpp>
#include <libastro.h>
#include <libnova/julian_day.h>
#include <libnova/transform.h>

static std::unique_ptr<PiFinderMountBridge> pifinder_bridge(new PiFinderMountBridge());

namespace
{
// An IText filled with "" holds nullptr, not an empty string (libindi's IUFillText only copies a non-empty initial text). ACTIVE_MOUNT
// starts that way, and std::string(nullptr) throws std::logic_error: Connect() aborted the whole driver on a device without a saved
// Bridge config (found 2026-12-05 on stellarmate-lk, SMOS 2.5.0, where the Control Center connects before any mount is set).
std::string textOf(const IText &t)
{
    return t.text != nullptr ? t.text : "";
}

// Every request MUST say where the response goes. Without a write function libcurl prints it to stdout, and an INDI driver's stdout
// is its protocol stream to indiserver. PiFinder's port 80 answers these POSTs with an HTML error page (404); its unclosed <meta>
// made indiserver's XML parser deliver nothing from this driver for about 51 s at a time (issue #385).
size_t discardResponse(char *, size_t size, size_t nmemb, void *)
{
    return size * nmemb;
}

// libcurl's verdict on the last request to PiFinder. Port 80 is only tried when nothing at all listens on 8080: on StellarMate port
// 80 is nginx/EkosLive, so asking it whenever PiFinder had no answer yet (no solve, an unpatched endpoint) only reached the wrong
// service. A PiFinder on its own operating system has nothing on 8080 - the connection is refused - and is reached on 80.
static CURLcode g_lastPiFinderResult = CURLE_OK;
static CURLcode performPiFinderRequest(CURL *curl)
{
    g_lastPiFinderResult = curl_easy_perform(curl);
    return g_lastPiFinderResult;
}

// J2000 <-> JNow (2026-12-05): libnova's precession does not fold its result back into the sky's range. Near the celestial pole it
// returned Dec 90.0048 / RA -0.93 h for a point held at Dec 89.85 (J2000) - "not a possible position", refused by
// sendMountCoordsSafe(), found when "Telescope points here" set the pole. Past a pole the point is the one on the other side:
// Dec 180 - Dec, RA + 12 h; RA always 0 to 24 h.
static void foldEquatorial(INDI::IEquatorialCoordinates &p)
{
    if (p.declination > 90.0)
    {
        p.declination = 180.0 - p.declination;
        p.rightascension += 12.0;
    }
    else if (p.declination < -90.0)
    {
        p.declination = -180.0 - p.declination;
        p.rightascension += 12.0;
    }
    p.rightascension = std::fmod(p.rightascension, 24.0);
    if (p.rightascension < 0.0)
        p.rightascension += 24.0;
}

static void toJNow(INDI::IEquatorialCoordinates *j2000, double jd, INDI::IEquatorialCoordinates *jnow)
{
    INDI::J2000toObserved(j2000, jd, jnow);
    foldEquatorial(*jnow);
}

static void toJ2000(INDI::IEquatorialCoordinates *jnow, double jd, INDI::IEquatorialCoordinates *j2000)
{
    INDI::ObservedToJ2000(jnow, jd, j2000);
    foldEquatorial(*j2000);
}

static bool nothingOn8080()
{
    return g_lastPiFinderResult == CURLE_COULDNT_CONNECT;
}

// Control Host (#834 step 7): the PiFinder Client answers on port 8081 while it runs in Fake Mode (its own PiFinder instance with
// fake hardware; the real service on 8080 is stopped then). That port is tried last, only after 8080 refused the connection and
// port 80 gave no answer, and only for a PiFinder on ANOTHER computer. A PiFinder Host or a PiFinder Client alone talks to
// 127.0.0.1, never reaches this and behaves exactly as before.
static bool piFinderHostIsRemote(const std::string &host)
{
    for (const char *local : {"127.", "localhost", "::1", "[::1]"})
        if (host.rfind(local, 0) == 0)
            return false;
    return !host.empty();
}

// Single-threaded INDI driver (TimerHit callback style) - no explicit
// curl_global_init() needed, curl_easy_init() does it lazily on first use.
bool httpPostMountType(const std::string &url, const std::string &mountType)
{
    CURL *curl = curl_easy_init();
    if (curl == nullptr)
        return false;

    const std::string body = R"({"mount_type":")" + mountType + R"("})";

    struct curl_slist *headers = nullptr;
    headers = curl_slist_append(headers, "Content-Type: application/json");

    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_HTTPHEADER, headers);
    curl_easy_setopt(curl, CURLOPT_POSTFIELDS, body.c_str());
    curl_easy_setopt(curl, CURLOPT_TIMEOUT_MS, 1500L);
    curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L);
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, discardResponse);

    const CURLcode res = performPiFinderRequest(curl);
    long httpCode = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &httpCode);

    curl_slist_free_all(headers);
    curl_easy_cleanup(curl);

    return res == CURLE_OK && httpCode == 200;
}

// #665: tell PiFinder what the Bridge is doing about getting the scope onto the target, for its title bar ("HANDS OFF" while the
// Bridge moves the mount or verifies the arrival). POST /api/bridge_positioning (PFSM patch of PiFinder's api_extensions). Best
// effort: a PiFinder without the patch answers 404 and simply shows nothing.
bool httpPostPositioning(const std::string &url, const std::string &phase, int attempt, int attemptsMax, double residualArcmin,
                         double toGoDeg)
{
    CURL *curl = curl_easy_init();
    if (curl == nullptr)
        return false;

    char body[256];
    snprintf(body, sizeof(body),
             R"({"phase":"%s","attempt":%d,"attempts_max":%d,"residual_arcmin":%.2f,"to_go_deg":%.2f})", phase.c_str(),
             attempt, attemptsMax, residualArcmin, toGoDeg);

    struct curl_slist *headers = nullptr;
    headers = curl_slist_append(headers, "Content-Type: application/json");

    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_HTTPHEADER, headers);
    curl_easy_setopt(curl, CURLOPT_POSTFIELDS, body);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT_MS, 500L);
    curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L);
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, discardResponse);

    const CURLcode res = performPiFinderRequest(curl);
    long httpCode = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &httpCode);

    curl_slist_free_all(headers);
    curl_easy_cleanup(curl);

    return res == CURLE_OK && httpCode == 200;
}

// #227 follow-up (2026-08-19): Goto-Forward needs full-cadence, fresh
// PiFinder solves throughout (to Sync from before every Goto, and to verify
// arrival), but PiFinder's own battery-friendly sleep (keypad/IMU activity
// only) has no way to know this driver needs it awake - a real live deadlock
// otherwise (PiFinder sleeps from inactivity, sleep throttles its solve
// cadence, Goto-Forward can never get a fresh enough solve to act, so
// nothing ever moves to generate real activity either). Called every tick
// while MODE_GOTO_FORWARD is active - see PiFinder's /api/keep_awake and
// state.py's register_external_activity() for the other side of this.
bool httpPostKeepAwake(const std::string &url)
{
    CURL *curl = curl_easy_init();
    if (curl == nullptr)
        return false;

    struct curl_slist *headers = nullptr;
    headers = curl_slist_append(headers, "Content-Type: application/json");

    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_HTTPHEADER, headers);
    curl_easy_setopt(curl, CURLOPT_POSTFIELDS, "{}");
    curl_easy_setopt(curl, CURLOPT_TIMEOUT_MS, 1500L);
    curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L);
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, discardResponse);

    const CURLcode res = performPiFinderRequest(curl);
    long httpCode = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &httpCode);

    curl_slist_free_all(headers);
    curl_easy_cleanup(curl);

    return res == CURLE_OK && httpCode == 200;
}

size_t appendToString(char *ptr, size_t size, size_t nmemb, void *userdata)
{
    static_cast<std::string *>(userdata)->append(ptr, size * nmemb);
    return size * nmemb;
}

// ROOT CAUSE (found live 2026-09-19, "no fresh solve"/stale-drift
// investigation, confirmed via the freshCamPosition() DEBUG instrumentation
// added earlier the same night): every ageSeconds computation in this file
// used `static_cast<double>(time(nullptr))` - whole seconds only, truncated
// - against `last_solve_success`, a sub-second-precision epoch float from
// Python's time.time() on PiFinder's side. Whenever a solve is injected
// LESS THAN ONE SECOND before Mount Bridge checks it (exactly the case
// GoTo-Forward/reposition-detection cares about most - a solve just landed,
// is it fresh enough to act on?), the truncated integer "now" can be
// SMALLER than the untruncated float last_solve_success from the very same
// real instant, making ageSeconds spuriously NEGATIVE and failing the
// `ageSeconds >= 0.0` guard - live-confirmed: "ageSeconds=-0.551 (now=
// 1789845225, last_solve_success=1789845225.551)", a solve rejected as
// "not fresh" that was in fact under 1 second old. Intermittent by nature
// (only bites when the solve is very fresh, which is exactly when it's
// most likely to fall in the "same second, later fraction" case) - this is
// the "mal geht's, mal nicht" pattern this project has chased on and off
// all session. Fix: a proper sub-second-precision wall clock, matching
// what last_solve_success itself already is.
double nowEpochSeconds()
{
    using namespace std::chrono;
    return duration<double>(system_clock::now().time_since_epoch()).count();
}

// A plate solve PiFinder accepted is not necessarily right: tetra3 accepts a pattern match up to a false-positive probability of
// 1e-4 and more or less. Found 2026-11-28 on the simulated sky (#697): one field gave 362 of 362 solves 150 degrees off with 26
// stars at a probability of 7e-06, while a right solve next to it had 108 stars at 2e-148. The Bridge therefore takes a solve only
// with a probability of 1e-g or less (g = SOLVE_CERTAINTY, 0 = take everything). A reply without "Prob" (injected positions, older
// PiFinder) is taken as before. Set by the one driver instance, read by the free functions below.
double g_minSolveCertaintyDigits = 8.0;

bool solveTooWeak(const nlohmann::json &solution)
{
    const auto prob = solution.find("Prob");
    if (g_minSolveCertaintyDigits <= 0.0 || prob == solution.end() || !prob->is_number() ||
        prob->get<double>() <= std::pow(10.0, -g_minSolveCertaintyDigits))
        return false;
    static double s_lastWarning = 0.0;
    const double now = nowEpochSeconds();
    if (now - s_lastWarning >= 45.0)
    {
        s_lastWarning = now;
        const auto matches = solution.find("Matches");
        DEBUGFDEVICE("PiFinder Mount Bridge", INDI::Logger::DBG_WARNING,
                     "PiFinder's plate solve is not used: too uncertain (%d stars matched, false-positive probability %.0e, "
                     "limit 1e-%.0f - setting \"Solve certainty\").",
                     matches != solution.end() && matches->is_number() ? matches->get<int>() : 0, prob->get<double>(),
                     g_minSolveCertaintyDigits);
    }
    return true;
}

// Fetches PiFinder's own /api/status and extracts solve_source +
// last_solve_success - the position/status distinction from #107's
// root-cause writeup applies here too: LX200 (:GR#/:GD# - what
// getPiFinderRADE() reads) carries position only, no freshness/validity
// info at all, so this is fetched separately over HTTP instead of
// extending the LX200 wire protocol with a bespoke status command.
// Returns false on any request/parse failure - callers must treat that as
// "unknown", never as "fresh".
bool httpGetPiFinderSolveStatus(const std::string &url, std::string &solveSource, double &lastSolveSuccess)
{
    CURL *curl = curl_easy_init();
    if (curl == nullptr)
        return false;

    std::string body;
    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, appendToString);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &body);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT_MS, 1500L);
    curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L);

    const CURLcode res = performPiFinderRequest(curl);
    long httpCode = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &httpCode);
    curl_easy_cleanup(curl);

    if (res != CURLE_OK || httpCode != 200)
        return false;

    try
    {
        const auto parsed = nlohmann::json::parse(body);
        const auto &solution = parsed.at("solution");
        solveSource = solution.value("solve_source", std::string());
        const auto &lastSolveField = solution.at("last_solve_success");
        lastSolveSuccess = lastSolveField.is_null() ? 0.0 : lastSolveField.get<double>();
        if (solveSource == "CAM" && solveTooWeak(solution))
            solveSource = "CAM_WEAK";
        return true;
    }
    catch (const nlohmann::json::exception &)
    {
        return false;
    }
}

// Same /api/status endpoint again - reads the "last confirmed PiFinder
// Align" fields (see PiFinder state.SharedStateObj.set_last_align and
// docs/concepts/mount_bridge_sync_on_pifinder_align.md). last_align_time is
// an epoch float the caller dedups on; last_align_ra/dec are where the user
// centred the object in the eyepiece - the position the mount should be
// Synced to.
//
// UNIT + EPOCH: /api/status reports these in DEGREES, J2000 - exactly like
// solution.RA/Dec (see httpGetPiFinderFreshCamPosition()'s own CRITICAL
// comments). Callers Sync/compare against the mount's EQUATORIAL_EOD_COORD,
// which is HOURS, JNow. Convert here, once, at the source: RA /15 to hours,
// then precess both to epoch-of-date - identical to that function.
//
// Returns false (leaving all outputs untouched) on any request/parse
// failure or a null/absent last_align_time (no Align yet this PiFinder
// session, or an older PiFinder without the field).
bool httpGetPiFinderAlignEvent(const std::string &url, double &alignTime, double &alignRA, double &alignDec)
{
    CURL *curl = curl_easy_init();
    if (curl == nullptr)
        return false;

    std::string body;
    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, appendToString);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &body);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT_MS, 1500L);
    curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L);

    const CURLcode res = performPiFinderRequest(curl);
    long httpCode = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &httpCode);
    curl_easy_cleanup(curl);

    if (res != CURLE_OK || httpCode != 200)
        return false;

    try
    {
        const auto parsed = nlohmann::json::parse(body);
        const auto timeIt = parsed.find("last_align_time");
        if (timeIt == parsed.end() || timeIt->is_null())
            return false;
        const auto raIt = parsed.find("last_align_ra");
        const auto decIt = parsed.find("last_align_dec");
        if (raIt == parsed.end() || raIt->is_null() || decIt == parsed.end() || decIt->is_null())
            return false;

        const double raJ2000Hours = raIt->get<double>() / 15.0;
        const double decJ2000Deg = decIt->get<double>();
        INDI::IEquatorialCoordinates j2000 { raJ2000Hours, decJ2000Deg };
        INDI::IEquatorialCoordinates jnow { 0.0, 0.0 };
        const double jd = static_cast<double>(time(nullptr)) / 86400.0 + 2440587.5;
        toJNow(&j2000, jd, &jnow);

        alignTime = timeIt->get<double>();
        alignRA = jnow.rightascension;
        alignDec = jnow.declination;
        return true;
    }
    catch (const nlohmann::json::exception &)
    {
        return false;
    }
}

// Same /api/status endpoint as httpGetPiFinderSolveStatus() above, but also
// extracts RA/Dec from the *same* JSON response instead of leaving the
// caller to fetch position separately (e.g. via the LX200 EQUATORIAL_EOD_COORD
// property, as getPiFinderRADE() does). That separate-channel approach is
// fine for read-only display, but for anything that's about to Sync the
// mount it has a real timing gap: confirming "the last solve was CAM and
// fresh" via this endpoint, then fetching the position value via a totally
// different call moments later, can pick up a position PiFinder has since
// advanced past that confirmed solve via IMU interpolation - syncing the
// mount to a position that was never actually verified. Found live
// (2026-08-19, #227 follow-up): PiFinder "overshooting" past a target the
// mount had genuinely reached correctly. Returns false (and leaves ra/dec
// untouched) unless solve_source is exactly "CAM", the solve is within
// maxAgeSeconds, and RA/Dec both parsed - the position and the freshness/
// source guarantee always come from one atomic snapshot.
bool httpGetPiFinderFreshCamPosition(const std::string &url, double maxAgeSeconds, double &ra, double &dec,
                                      bool *httpLevelFailure = nullptr, double *solveEpochOut = nullptr)
{
    if (httpLevelFailure != nullptr)
        *httpLevelFailure = false;

    CURL *curl = curl_easy_init();
    if (curl == nullptr)
    {
        if (httpLevelFailure != nullptr)
            *httpLevelFailure = true;
        return false;
    }

    std::string body;
    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, appendToString);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &body);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT_MS, 800L);
    curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L);

    const CURLcode res = performPiFinderRequest(curl);
    long httpCode = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &httpCode);
    curl_easy_cleanup(curl);

    // DEBUG-level instrumentation (2026-09-19, "no fresh solve" stall
    // investigation - see basic-memory pifinder-stellarmate for the full
    // writeup). Only ever visible with this driver's own Debug switch
    // enabled (KStars: Configure -> Logging -> Drivers -> Mount, or the
    // matching INDI Control Panel Options-tab Debug toggle) - INDI's own
    // DEBUGFDEVICE()/LOGF_DEBUG() machinery suppresses DBG_DEBUG entirely
    // otherwise, same tiered convention as every other INDI driver, so this
    // never runs at any cost in normal operation. Logs the exact reason
    // for every "not fresh" verdict, not just the one final WARN the caller
    // already prints - the four checks below can each fail independently
    // and the existing log line alone can't tell them apart.
    if (res != CURLE_OK || httpCode != 200)
    {
        DEBUGFDEVICE("PiFinder Mount Bridge", INDI::Logger::DBG_DEBUG,
                     "freshCamPosition(%s): HTTP failed - curl result=%d ('%s'), httpCode=%ld",
                     url.c_str(), static_cast<int>(res), curl_easy_strerror(res), httpCode);
        if (httpLevelFailure != nullptr)
            *httpLevelFailure = true;
        return false;
    }

    try
    {
        const auto parsed = nlohmann::json::parse(body);
        const auto &solution = parsed.at("solution");
        const std::string solveSource = solution.value("solve_source", std::string());
        const auto &lastSolveField = solution.at("last_solve_success");
        const double lastSolveSuccess = lastSolveField.is_null() ? 0.0 : lastSolveField.get<double>();

        if (solveSource != "CAM" || lastSolveSuccess <= 0.0)
        {
            DEBUGFDEVICE("PiFinder Mount Bridge", INDI::Logger::DBG_DEBUG,
                         "freshCamPosition(%s): rejected - solve_source='%s' (need 'CAM'), "
                         "last_solve_success=%.3f (need >0)",
                         url.c_str(), solveSource.c_str(), lastSolveSuccess);
            return false;
        }
        if (solveTooWeak(solution))
            return false;
        const double ageSeconds = nowEpochSeconds() - lastSolveSuccess;
        if (!(ageSeconds >= 0.0 && ageSeconds <= maxAgeSeconds))
        {
            DEBUGFDEVICE("PiFinder Mount Bridge", INDI::Logger::DBG_DEBUG,
                         "freshCamPosition(%s): rejected - ageSeconds=%.3f, maxAgeSeconds=%.3f "
                         "(now=%.3f, last_solve_success=%.3f)",
                         url.c_str(), ageSeconds, maxAgeSeconds,
                         nowEpochSeconds(), lastSolveSuccess);
            return false;
        }

        const auto &raField = solution.at("RA");
        const auto &decField = solution.at("Dec");
        if (raField.is_null() || decField.is_null())
        {
            DEBUGFDEVICE("PiFinder Mount Bridge", INDI::Logger::DBG_DEBUG,
                         "freshCamPosition(%s): rejected - RA and/or Dec null in an otherwise fresh CAM solve",
                         url.c_str());
            return false;
        }

        // Found live (2026-09-03), root-caused via LOGF_WARN instrumentation
        // at the one place that actually USES an adopted target
        // (handleRepositionDetection()'s Fall-4 revert): a plain, non-null,
        // numerically valid RA=0/Dec=0 reading from PiFinder passed every
        // check above (fresh, CAM-sourced, non-null) and got silently
        // adopted as a real held target by an ordinary adoption site (Fall-2
        // confirm, or HOLDING's own periodic re-sync - neither validates
        // what it adopts). It then sat there, unremarkable-looking (0.0 is
        // not NaN), until a LATER, unrelated Fall-4 timeout used it to
        // revert the mount for real - the actual entry point for this
        // project's whole run of RA0/Dec0 incidents was HERE, not at any of
        // the several revert/adoption sites already patched one at a time.
        // Reject at the source instead: PiFinder's actual solved position is
        // never genuinely this close to 0/0 in any of this project's test
        // scenarios, and a real observer targeting that exact point would
        // cross it in seconds, not sit there - a solve landing within a
        // couple of arcminutes of it this reliably is far more likely a
        // transient bad read (e.g. during the periodic indiserver/PiFinder
        // slowness this project has already documented) than a genuine
        // position.
        if (std::abs(raField.get<double>()) < 0.05 && std::abs(decField.get<double>()) < 0.05)
        {
            // Free function, no getDeviceName() in scope - DEBUGFDEVICE takes
            // the device name explicitly instead (see LOGF_WARN's own
            // definition in indilogger.h).
            DEBUGFDEVICE("PiFinder Mount Bridge", INDI::Logger::DBG_WARNING,
                         "PiFinder reported a solve suspiciously close to RA0/Dec0 (RA=%.4f, DEC=%.4f deg) - "
                         "treating as untrustworthy rather than adopting it as a real position.",
                         raField.get<double>(), decField.get<double>());
            return false;
        }

        // CRITICAL UNIT MISMATCH (found live 2026-08-19, caused a real
        // runaway slew): PiFinder's /api/status reports "solution.RA" in
        // DEGREES (0-360) - unlike the LX200 EQUATORIAL_EOD_COORD property
        // getPiFinderRADE() reads elsewhere in this driver, which is hours
        // (0-24) per INDI convention. Every caller of this function (Sync,
        // angularSeparationArcmin()) expects hours, matching getMountRADE()
        // and the rest of the driver. Must convert here, once, at the
        // source - never assume degrees-vs-hours from a bare number.
        const double raJ2000Hours = raField.get<double>() / 15.0;
        const double decJ2000Deg  = decField.get<double>();

        // EPOCH MISMATCH (found live 2026-09-01, issue #232): PiFinder's
        // /api/status solution is J2000 - PiFinder is J2000 throughout (see
        // /api/fake_solve's and /api/current_target's own docstrings). Every
        // caller of this function compares/syncs the value against the mount's
        // EQUATORIAL_EOD_COORD, which is epoch-of-date (JNow). Without
        // precessing here the bridge reads a fixed precession-sized offset
        // (~12' in 2026, growing) as perpetual "drift" and can never hold a
        // target within threshold. Precess once, at the source - mirrors
        // lx200_pifinder.cpp::pollCurrentTarget() doing the same for the other
        // PiFinder->mount coordinate path.
        INDI::IEquatorialCoordinates j2000 { raJ2000Hours, decJ2000Deg };
        INDI::IEquatorialCoordinates jnow { 0.0, 0.0 };
        const double jd = static_cast<double>(time(nullptr)) / 86400.0 + 2440587.5;
        toJNow(&j2000, jd, &jnow);

        ra = jnow.rightascension;
        dec = jnow.declination;
        // #659: last_solve_success is the END OF THE EXPOSURE of the frame this position was solved from, so a caller
        // can tell whether that frame was taken before or after the mount last moved.
        if (solveEpochOut != nullptr)
            *solveEpochOut = lastSolveSuccess;
        DEBUGFDEVICE("PiFinder Mount Bridge", INDI::Logger::DBG_DEBUG,
                     "freshCamPosition(%s): accepted - ageSeconds=%.3f, RA=%.4fh, DEC=%.4f deg (JNow)",
                     url.c_str(), nowEpochSeconds() - lastSolveSuccess, ra, dec);
        return true;
    }
    catch (const nlohmann::json::exception &e)
    {
        DEBUGFDEVICE("PiFinder Mount Bridge", INDI::Logger::DBG_DEBUG,
                     "freshCamPosition(%s): JSON parse failed - %s (body length %zu)",
                     url.c_str(), e.what(), body.size());
        return false;
    }
}

// Cooldown wrapper around httpGetPiFinderFreshCamPosition() (2026-09-11,
// issue #238): every caller tries PiFinder's port on StellarMate (:8080,
// port 80 there is nginx/EkosLive) and then :80 (PiFinder's own OS), and TimerHit() reaches this - via the
// drift computation, handleShadowSync(), and syncMountToPiFinderPosition() -
// unconditionally on every tick. Found live: when PiFinder's HTTP API is
// slow (same underlying condition as PiFinder LX200's pos_server.py reads
// timing out - see the #139 comment above), each blocking curl_easy_perform()
// pair could cost up to ~1.6s, and with no cooldown TimerHit() retried the
// full pair on the very next tick regardless - 30+ seconds of the driver's
// single event-loop thread being back-to-back blocked on a PiFinder that
// wasn't answering, indistinguishable from the driver itself being hung
// (issue #238's original gdb finding - a thread cleanly in select() - is
// exactly what a blocking curl call inside libcurl looks like from outside).
// After a full failed attempt (both URLs), skip trying again entirely for
// FRESH_POSITION_FAILURE_COOLDOWN_SEC - an already-known-slow PiFinder gets
// one bounded stall instead of one every tick, and recovers within one
// cooldown window once it's responsive again.
static constexpr double FRESH_POSITION_FAILURE_COOLDOWN_SEC = 5.0;

// piFinderHost (2026-09-14, Control Host topology): every HTTP call in this
// file used to hardcode "127.0.0.1", correct only when Mount Bridge and
// PiFinder's own Python web server run on the SAME machine. Once "Control
// Host" existed as its own role (Mount Bridge here, PiFinder's HTTP API on a
// REMOTE device), that assumption broke - the driver could never reach
// PiFinder's /api/status at all in that topology, so DRIFT_STATUS stayed
// permanently Idle/stale there (while the ALL-IN-ONE/local topology kept
// working fine, since 127.0.0.1 was always correct for it - this is why the
// bug was there "seit Wochen" for Control Host specifically, never for the
// local case). Callers now pass PIFINDER_HTTP_HOST (SettingsTP - defaults to
// "127.0.0.1", updated by the Control Center whenever it knows PiFinder is
// remote - see server.py's own comment on where that push happens).
bool fetchFreshPiFinderPosition(double maxAgeSeconds, const std::string &piFinderHost, double &ra, double &dec,
                                double *solveEpochOut = nullptr)
{
    static time_t s_lastFailureTime = 0;
    const time_t now = time(nullptr);
    if (s_lastFailureTime != 0 && difftime(now, s_lastFailureTime) < FRESH_POSITION_FAILURE_COOLDOWN_SEC)
        return false;

    // 2026-09-26: the cooldown above exists for one specific situation (see
    // its own comment, issue #238) - a PiFinder whose HTTP server itself is
    // genuinely slow/unresponsive, where retrying every tick would block
    // this driver's single event-loop thread back-to-back. It must NOT fire
    // for a normal, healthy HTTP response that simply isn't a fresh CAM
    // solve yet (an isolated CAM_FAILED frame - completely routine even on a
    // perfectly working real camera - or the position being a hair older
    // than maxAgeSeconds): live-caught on the Pi5 during a real-sky session,
    // the real solve cadence is a reliable ~0.5s, so one such ordinary
    // moment used to black out DRIFT_STATUS/auto-correct for a full 5s
    // afterward for no reason - the very next tick's solve would have been
    // fine. Track HTTP-level failure separately from a content-level
    // "not fresh yet" verdict, and only arm the cooldown when BOTH URLs
    // failed at the HTTP level (i.e. PiFinder's web server itself could not
    // be reached at all) - a successful, healthy response that just isn't
    // fresh yet gets re-checked on the very next tick with no penalty.
    bool primaryHttpFailed = false;
    bool fallbackHttpFailed = false;
    const bool ok =
        httpGetPiFinderFreshCamPosition("http://" + piFinderHost + ":8080/api/status", maxAgeSeconds, ra, dec,
                                         &primaryHttpFailed, solveEpochOut) ||
        (nothingOn8080() && (httpGetPiFinderFreshCamPosition("http://" + piFinderHost + "/api/status", maxAgeSeconds, ra, dec,
                                         &fallbackHttpFailed, solveEpochOut) ||
                                      (piFinderHostIsRemote(piFinderHost) && httpGetPiFinderFreshCamPosition("http://" + piFinderHost + ":8081/api/status", maxAgeSeconds, ra, dec,
                                         &fallbackHttpFailed, solveEpochOut))));

    s_lastFailureTime = (!ok && primaryHttpFailed && fallbackHttpFailed) ? now : 0;
    return ok;
}

// True only if PiFinder's currently-reported position came from a real
// camera solve (not IMU dead-reckoning, not a failed attempt) within
// maxAgeSeconds. Fails closed (false) on any HTTP/parse error - an
// automatic mount correction must never fire off data that couldn't be
// verified. See #79: Auto-correct previously corrected off a continuously
// IMU-interpolated position with no freshness check at all, chasing a
// target that kept moving between real solves.
// Fetches PiFinder's own /api/orientation_status (Mount Type +
// screen_direction/PiFinder Type, both read straight from config.json) -
// same request/response shape convention as httpGetPiFinderSolveStatus()
// above. Returns false on any request/parse failure.
bool httpGetPiFinderOrientation(const std::string &url, std::string &mountType, std::string &screenDirection)
{
    CURL *curl = curl_easy_init();
    if (curl == nullptr)
        return false;

    std::string body;
    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, appendToString);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &body);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT_MS, 1500L);
    curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L);

    const CURLcode res = performPiFinderRequest(curl);
    long httpCode = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &httpCode);
    curl_easy_cleanup(curl);

    if (res != CURLE_OK || httpCode != 200)
        return false;

    try
    {
        const auto parsed = nlohmann::json::parse(body);
        mountType = parsed.value("mount_type", std::string());
        screenDirection = parsed.value("screen_direction", std::string());
        return true;
    }
    catch (const nlohmann::json::exception &)
    {
        return false;
    }
}

// Fetches PiFinder's own GPS/site location (/api/status "location": lat/lon,
// degrees) - same JSON endpoint every other httpGetPiFinder*() function
// here already polls, just a different field. Used by the horizon-safety
// check below (see sendMountCoordsSafe()'s own comment for why that exists)
// - PiFinder already knows where it physically is (real GPS, or the sim
// rig's configured location), no separate site-location tracking needed in
// this driver. Returns false (leaving lat/lon untouched) on any request/
// parse failure or if PiFinder doesn't have a location lock yet.
bool httpGetPiFinderLocation(const std::string &url, double &lat, double &lon)
{
    CURL *curl = curl_easy_init();
    if (curl == nullptr)
        return false;

    std::string body;
    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, appendToString);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &body);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT_MS, 1500L);
    curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L);

    const CURLcode res = performPiFinderRequest(curl);
    long httpCode = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &httpCode);
    curl_easy_cleanup(curl);

    if (res != CURLE_OK || httpCode != 200)
        return false;

    try
    {
        const auto parsed = nlohmann::json::parse(body);
        const auto &location = parsed.at("location");
        if (!location.value("lock", false))
            return false;
        const auto &latField = location.at("lat");
        const auto &lonField = location.at("lon");
        if (latField.is_null() || lonField.is_null())
            return false;
        lat = latField.get<double>();
        lon = lonField.get<double>();
        return true;
    }
    catch (const nlohmann::json::exception &)
    {
        return false;
    }
}

// #191 - fetches candidate alignment points from PiFinder's own
// /api/nearby_bright_stars (its "Str" bright-named-star catalog, already
// altitude-filtered server-side using PiFinder's own GPS location/time -
// see docs/concepts/mount_bridge_multistar_alignment.md §4.2). No ra/dec
// query params are sent - the endpoint centers on PiFinder's own current
// solved position itself, matching §4.2's own decision to anchor on
// PiFinder's view rather than the mount's (possibly wrong) one. RA comes
// back in degrees (this endpoint's own convention, matching every other
// CompositeObject-shaped PiFinder API) - converted to hours here to match
// sendMountCoords()'s convention, same as everywhere else in this file.
// Returns false (with outError set) on any request/parse failure or a
// zero-candidate response.
bool httpGetNearbyBrightStars(const std::string &url, double radius, int count, double minAltitude,
                               const char *direction,
                               std::vector<std::pair<double, double>> &outPoints,
                               std::vector<std::string> &outNames, std::string &outError)
{
    CURL *curl = curl_easy_init();
    if (curl == nullptr)
    {
        outError = "curl_easy_init failed";
        return false;
    }

    char fullUrl[256];
    // direction is nullptr/"" for the previous, direction-agnostic
    // behavior - "" is skipped by PiFinder's own qs.get(...) or None
    // default, not sent as an empty query value.
    if (direction != nullptr && direction[0] != '\0')
        std::snprintf(fullUrl, sizeof(fullUrl), "%s?radius=%.1f&count=%d&min_altitude=%.1f&direction=%s",
                      url.c_str(), radius, count, minAltitude, direction);
    else
        std::snprintf(fullUrl, sizeof(fullUrl), "%s?radius=%.1f&count=%d&min_altitude=%.1f",
                      url.c_str(), radius, count, minAltitude);

    std::string body;
    curl_easy_setopt(curl, CURLOPT_URL, fullUrl);
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, appendToString);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &body);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT_MS, 3000L);
    curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L);

    const CURLcode res = performPiFinderRequest(curl);
    long httpCode = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &httpCode);
    curl_easy_cleanup(curl);

    if (res != CURLE_OK)
    {
        outError = curl_easy_strerror(res);
        return false;
    }
    if (httpCode != 200)
    {
        outError = "HTTP " + std::to_string(httpCode) + ": " + body;
        return false;
    }

    try
    {
        const auto parsed = nlohmann::json::parse(body);
        const auto &candidates = parsed.at("candidates");
        outPoints.clear();
        outNames.clear();
        // Precess J2000 -> JNow here, once, at the source - same reasoning
        // and same INDI::J2000toObserved() pattern already used for every
        // other PiFinder-sourced coordinate in this file (see
        // httpGetLastAlignFromPiFinder()/httpGetPiFinderFreshCamPosition()'s
        // own comments: "/api/status... is J2000 - PiFinder is J2000
        // throughout... without precessing here the bridge reads a fixed
        // precession-sized offset"). This endpoint's own docstring
        // ("ra, dec: degrees, J2000") confirms the same is true here, but
        // gotoAlignPoint() previously sent these straight to
        // sendMountCoordsSafe() unprecessed - a systematic pointing offset
        // on every Multi-Point Alignment point equal to the accumulated
        // precession since J2000 (tens of arcminutes by now), not random
        // noise. Live-reported (2026-09-27): "die Sterne werden nicht exakt
        // angefahren" - consistent with exactly this kind of fixed,
        // systematic offset rather than a GPS/time/catalog error.
        const double jd = static_cast<double>(time(nullptr)) / 86400.0 + 2440587.5;
        for (const auto &c : candidates)
        {
            const double raJ2000Hours = c.at("ra").get<double>() / 15.0;
            const double decJ2000Deg = c.at("dec").get<double>();
            INDI::IEquatorialCoordinates j2000 { raJ2000Hours, decJ2000Deg };
            INDI::IEquatorialCoordinates jnow { 0.0, 0.0 };
            toJNow(&j2000, jd, &jnow);
            outPoints.emplace_back(jnow.rightascension, jnow.declination);
            const auto &nameField = c.at("name");
            outNames.emplace_back(nameField.is_null() ? std::string() : nameField.get<std::string>());
        }
        if (outPoints.empty())
        {
            outError = "0 candidates returned";
            return false;
        }
        return true;
    }
    catch (const nlohmann::json::exception &e)
    {
        outError = std::string("JSON parse error: ") + e.what();
        return false;
    }
}

// See fetchFreshPiFinderPosition()'s own comment on piFinderHost.
bool isPiFinderSolveFresh(double maxAgeSeconds, const std::string &piFinderHost)
{
    std::string solveSource;
    double lastSolveSuccess = 0.0;
    const bool ok = httpGetPiFinderSolveStatus("http://" + piFinderHost + ":8080/api/status", solveSource, lastSolveSuccess) ||
                    (nothingOn8080() && (httpGetPiFinderSolveStatus("http://" + piFinderHost + "/api/status", solveSource, lastSolveSuccess) ||
                                      (piFinderHostIsRemote(piFinderHost) && httpGetPiFinderSolveStatus("http://" + piFinderHost + ":8081/api/status", solveSource, lastSolveSuccess))));
    if (!ok || solveSource != "CAM" || lastSolveSuccess <= 0.0)
        return false;

    // Same truncated-integer-vs-float-epoch bug as httpGetPiFinderFreshCamPosition()'s
    // own ageSeconds computation (see nowEpochSeconds()'s own comment) -
    // fixed here too, same root cause, same fix.
    const double ageSeconds = nowEpochSeconds() - lastSolveSuccess;
    return ageSeconds >= 0.0 && ageSeconds <= maxAgeSeconds;
}

// Singleton guard (2026-09-07, direct feedback: "Warum haben die Treiber
// keine Singleton???"). Found live: indiserver's FIFO `start` has no dedup
// of its own - something sent it twice for this same driver, and two
// genuinely separate processes both happily registered with the same
// indiserver as "PiFinder Mount Bridge" at once.
//
// flock() rather than a PID file, specifically to avoid the classic
// stale-lock problem: if this process is ever killed uncleanly (SIGKILL,
// a crash), a PID file would be left behind and could wrongly refuse a
// later, legitimate restart. flock() needs no such liveness-checking - the
// kernel releases it automatically the instant the holding process exits,
// crashes, or is killed, full stop.
//
// Scoped to this process's *parent* PID (indiserver's own PID) rather than
// one fixed path, so two genuinely separate indiserver instances (e.g. a
// real Full-Simulation profile and a separate Fake-Mode test instance on a
// different port) can each still run their own single Mount Bridge without
// falsely colliding with each other - only a second instance spawned by
// the SAME indiserver (today's actual bug) gets refused.
bool acquireSingletonLock()
{
    const std::string lockPath = "/tmp/.indi_pifinder_mount_bridge_" + std::to_string(getppid()) + ".lock";
    const int fd = open(lockPath.c_str(), O_CREAT | O_RDWR, 0600);
    if (fd < 0)
        return true; // can't even attempt the lock - fail open rather than refuse to start over a filesystem hiccup

    if (flock(fd, LOCK_EX | LOCK_NB) != 0)
    {
        close(fd);
        return false; // another instance already holds it
    }

    // Deliberately never closed - held for this process's entire lifetime
    // so the lock stays in effect. No leak in practice: the kernel reclaims
    // the fd (and releases the flock) on process exit regardless of how it
    // exits.
    return true;
}

} // namespace

PiFinderMountBridge::PiFinderMountBridge()
{
    // As early as possible - before any INDI property/network setup - so a
    // duplicate exits immediately and cleanly, never registering with
    // indiserver at all. See acquireSingletonLock()'s own comment.
    if (!acquireSingletonLock())
    {
        fprintf(stderr, "PiFinder Mount Bridge: another instance is already running under this "
                        "indiserver (parent pid %d) - exiting.\n", getppid());
        exit(1);
    }

    setVersion(1, 1);
    setDriverInterface(AUX_INTERFACE);

    m_client.reset(new PiFinderBridgeClient());
}

const char *PiFinderMountBridge::getDefaultName()
{
    return "PiFinder Mount Bridge";
}

bool PiFinderMountBridge::initProperties()
{
    INDI::DefaultDevice::initProperties();

    IUFillText(&SettingsT[INDISERVER_HOST], "INDISERVER_HOST", "indiserver host", "localhost");
    IUFillText(&SettingsT[INDISERVER_PORT], "INDISERVER_PORT", "indiserver port", "7624");
    // Control Host topology (2026-09-14): PiFinder's own HTTP API (solve
    // freshness, orientation, mount type, keep-awake, align events, nearby
    // bright stars) - separate from INDISERVER_HOST/PORT above, which is
    // only the INDI protocol connection to the LX200/mount devices. Defaults
    // to "127.0.0.1" (same as every hardcoded call site before this), so an
    // existing all-in-one setup with nothing setting this explicitly keeps
    // working unchanged. See fetchFreshPiFinderPosition()'s own comment.
    IUFillText(&SettingsT[PIFINDER_HTTP_HOST], "PIFINDER_HTTP_HOST", "PiFinder HTTP host", "127.0.0.1");
    IUFillTextVector(&SettingsTP, SettingsT, 3, getDeviceName(), "BRIDGE_SETTINGS", "Settings",
                     "Options", IP_RW, 60, IPS_IDLE);

    IUFillText(&ActiveDeviceT[ACTIVE_PIFINDER], "ACTIVE_PIFINDER", "PiFinder", "PiFinder LX200");
    IUFillText(&ActiveDeviceT[ACTIVE_MOUNT], "ACTIVE_MOUNT", "Mount", "");
    IUFillTextVector(&ActiveDeviceTP, ActiveDeviceT, 2, getDeviceName(), "ACTIVE_DEVICES", "Active devices",
                     "Options", IP_RW, 60, IPS_IDLE);
    // Seeded from the same literals just passed to IUFillText() above, not
    // read back from ActiveDeviceT[...].text - that crashed live
    // (2026-08-05), apparently not yet populated at this point in this
    // libindi build. Whatever the reason, there's no need to read it back:
    // we just set it.
    m_lastActivePiFinder = "PiFinder LX200";
    m_lastActiveMount = "";

    IUFillText(&ShadowDeviceT[SHADOW_DEVICE], "SHADOW_DEVICE", "Shadow device", "PiFinder Simulator");
    IUFillTextVector(&ShadowDeviceTP, ShadowDeviceT, 1, getDeviceName(), "SHADOW_DEVICE_NAME",
                     "Shadow device", "Shadow Sync", IP_RW, 60, IPS_IDLE);

    IUFillSwitch(&ShadowSyncS[SHADOW_SYNC_ENABLE], "SHADOW_SYNC_ENABLE", "Enable", ISS_OFF);
    IUFillSwitch(&ShadowSyncS[SHADOW_SYNC_DISABLE], "SHADOW_SYNC_DISABLE", "Disable", ISS_ON);
    IUFillSwitchVector(&ShadowSyncSP, ShadowSyncS, 2, getDeviceName(), "SHADOW_SYNC", "Mirror to shadow device",
                       "Shadow Sync", IP_RW, ISR_1OFMANY, 60, IPS_IDLE);

    // Default ISS_ON is Verify/Alert only, not Off (2026-09-07, direct
    // feedback) - only matters for a genuinely fresh install with no saved
    // config yet (loadConfig() overrides this immediately once a config
    // file exists), but that first-run moment is exactly what every new
    // user hits, and Coupling being silently Off with no visible reason is
    // a worse first impression than a passive, safe default (Verify/Alert
    // never touches the mount, just warns) that requires no setup step of
    // its own.
    IUFillSwitch(&BridgeModeS[MODE_OFF], "MODE_OFF", "Off", ISS_OFF);
    IUFillSwitch(&BridgeModeS[MODE_VERIFY_ALERT], "MODE_VERIFY_ALERT", "Verify/Alert only", ISS_ON);
    IUFillSwitch(&BridgeModeS[MODE_AUTO_CORRECT], "MODE_AUTO_CORRECT", "Auto-correct on drift", ISS_OFF);
    IUFillSwitch(&BridgeModeS[MODE_GOTO_FORWARD], "MODE_GOTO_FORWARD", "Goto-Forward", ISS_OFF);
    IUFillSwitchVector(&BridgeModeSP, BridgeModeS, 4, getDeviceName(), "BRIDGE_MODE", "Coupling",
                       "Main Control", IP_RW, ISR_1OFMANY, 60, IPS_IDLE);

    IUFillSwitch(&CorrectionActionS[ACTION_SYNC], "ACTION_SYNC", "Sync", ISS_ON);
    IUFillSwitch(&CorrectionActionS[ACTION_GOTO], "ACTION_GOTO", "Goto/Track", ISS_OFF);
    IUFillSwitchVector(&CorrectionActionSP, CorrectionActionS, 2, getDeviceName(), "CORRECTION_ACTION",
                       "Auto-correct action", "Main Control", IP_RW, ISR_1OFMANY, 60, IPS_IDLE);

    IUFillSwitch(&ManualTriggerS[TRIGGER_SYNC_NOW], "TRIGGER_SYNC_NOW", "Sync Now", ISS_OFF);
    IUFillSwitch(&ManualTriggerS[TRIGGER_GOTO_NOW], "TRIGGER_GOTO_NOW", "Goto Now", ISS_OFF);
    // Goto Now (above) sends the mount to wherever PiFinder is CURRENTLY
    // pointed - useless for recovering from a physical disturbance (bumped
    // mount, slipped clutch, overbalance) since PiFinder is rigidly mounted
    // to the OTA and moves with it, so its live solve reflects the
    // disturbance too. This button instead re-precesses and re-sends the
    // held ORIGINAL_TARGET (the same value HOLDING's own automatic
    // correction tracks back to) - "go back to what I actually meant to
    // point at," independent of where the optical tube has since ended up.
    IUFillSwitch(&ManualTriggerS[TRIGGER_GOTO_HELD], "TRIGGER_GOTO_HELD", "Goto Push-To", ISS_OFF);
    // Goto Held Target (above) only corrects the mount - PiFinder's own
    // belief about "what am I pushed-to" (TARGET_EOD_COORD) is untouched,
    // so a later Mount Bridge restart can re-read PiFinder's still-wrong
    // target as its recovery baseline and slew the mount right back to it
    // - reproduced live (2026-09-05/06). This button re-sends the held
    // target to PiFinder itself too (via sendPiFinderCoords()), exactly
    // like an external LX200 client's push-to - PiFinder's own on-device
    // UI/arrows re-target to it, closing that gap. The mount side is left
    // to the existing automatic correction (HOLDING) rather than duplicated
    // here.
    IUFillSwitch(&ManualTriggerS[TRIGGER_ALIGN_HELD], "TRIGGER_ALIGN_HELD", "Send Push-To to PiFinder", ISS_OFF);
    IUFillSwitch(&ManualTriggerS[TRIGGER_SYNC_TO_COORDS], "TRIGGER_SYNC_TO_COORDS", "Sync To Coords", ISS_OFF);
    IUFillSwitch(&ManualTriggerS[TRIGGER_SET_POSITION], "TRIGGER_SET_POSITION", "Telescope points here", ISS_OFF);
    IUFillSwitchVector(&ManualTriggerSP, ManualTriggerS, 6, getDeviceName(), "MANUAL_TRIGGER",
                       "Manual (one-shot)", "Main Control", IP_RW, ISR_ATMOST1, 60, IPS_IDLE);

    // See the header comment - RA/Dec to sync the mount to on the next
    // TRIGGER_SYNC_TO_COORDS, no freshness judgment made here at all.
    IUFillNumber(&SyncToCoordsN[SYNC_TO_COORDS_RA], "RA", "RA (JNow, h)", "%.6f", 0, 24, 0, 0);
    IUFillNumber(&SyncToCoordsN[SYNC_TO_COORDS_DEC], "DEC", "DEC (JNow, deg)", "%.6f", -90, 90, 0, 0);
    IUFillNumberVector(&SyncToCoordsNP, SyncToCoordsN, 2, getDeviceName(), "SYNC_TO_COORDS",
                       "Sync to coords", "Main Control", IP_RW, 60, IPS_IDLE);

    IUFillSwitch(&AbortMountS[0], "ABORT_MOUNT_NOW", "Stop movement", ISS_OFF);
    IUFillSwitchVector(&AbortMountSP, AbortMountS, 1, getDeviceName(), "ABORT_MOUNT",
                       "Emergency stop", "Main Control", IP_RW, ISR_ATMOST1, 0, IPS_IDLE);

    IUFillSwitch(&MultiPointAlignS[ALIGN_START], "ALIGN_START", "Start", ISS_OFF);
    IUFillSwitch(&MultiPointAlignS[ALIGN_STOP], "ALIGN_STOP", "Stop", ISS_OFF);
    IUFillSwitchVector(&MultiPointAlignSP, MultiPointAlignS, 2, getDeviceName(), "MULTI_POINT_ALIGN",
                       "Multi-Point Alignment (#191)", "Main Control", IP_RW, ISR_ATMOST1, 0, IPS_IDLE);

    IUFillNumber(&AlignConfigN[ALIGN_RADIUS], "RADIUS_DEG", "Search radius (deg)", "%.0f", 5, 180, 5, 60);
    IUFillNumber(&AlignConfigN[ALIGN_COUNT], "POINT_COUNT", "Number of points", "%.0f", 1, 10, 1, 4);
    IUFillNumber(&AlignConfigN[ALIGN_MIN_ALTITUDE], "MIN_ALTITUDE_DEG", "Min altitude (deg)", "%.0f", 0, 80, 5, 20);
    IUFillNumberVector(&AlignConfigNP, AlignConfigN, 3, getDeviceName(), "ALIGN_CONFIG",
                       "Alignment point selection", "Main Control", IP_RW, 60, IPS_IDLE);

    IUFillSwitch(&AlignDirectionS[ALIGN_DIR_ANY], "ALIGN_DIR_ANY", "Any", ISS_ON);
    IUFillSwitch(&AlignDirectionS[ALIGN_DIR_N], "ALIGN_DIR_N", "N", ISS_OFF);
    IUFillSwitch(&AlignDirectionS[ALIGN_DIR_E], "ALIGN_DIR_E", "E", ISS_OFF);
    IUFillSwitch(&AlignDirectionS[ALIGN_DIR_S], "ALIGN_DIR_S", "S", ISS_OFF);
    IUFillSwitch(&AlignDirectionS[ALIGN_DIR_W], "ALIGN_DIR_W", "W", ISS_OFF);
    IUFillSwitchVector(&AlignDirectionSP, AlignDirectionS, 5, getDeviceName(), "ALIGN_DIRECTION",
                       "Preferred direction", "Main Control", IP_RW, ISR_1OFMANY, 60, IPS_IDLE);

    IUFillNumber(&AlignProgressN[ALIGN_POINT_INDEX], "POINT_INDEX", "Current point (1-based)", "%.0f", 0, 10, 1, 0);
    IUFillNumber(&AlignProgressN[ALIGN_POINT_COUNT], "POINT_COUNT", "Total points", "%.0f", 0, 10, 1, 0);
    IUFillNumber(&AlignProgressN[ALIGN_POINT_SYNCED], "POINT_SYNCED", "Points verified/synced", "%.0f", 0, 10, 1, 0);
    IUFillNumberVector(&AlignProgressNP, AlignProgressN, 3, getDeviceName(), "ALIGN_PROGRESS",
                       "Alignment progress", "Main Control", IP_RO, 60, IPS_IDLE);

    IUFillSwitch(&AlignSaveS[0], "SAVE", "Save to OnStep", ISS_OFF);
    IUFillSwitchVector(&AlignSaveSP, AlignSaveS, 1, getDeviceName(), "ALIGN_SAVE", "OnStep alignment model", "Main Control",
                       IP_RW, ISR_ATMOST1, 60, IPS_IDLE);
    IUFillNumber(&OnStepAlignN[0], "MAX_STARS", "Most stars the controller takes", "%.0f", 0, 99, 0, 0);
    IUFillNumber(&OnStepAlignN[1], "STAR", "Star it waits for", "%.0f", 0, 99, 0, 0);
    IUFillNumber(&OnStepAlignN[2], "STARS", "Stars of the alignment", "%.0f", 0, 99, 0, 0);
    IUFillNumberVector(&OnStepAlignNP, OnStepAlignN, 3, getDeviceName(), "ONSTEP_ALIGNMENT", "OnStep alignment", "Main Control",
                       IP_RO, 60, IPS_IDLE);

    IUFillText(&AlignProgressT[ALIGN_CURRENT_NAME], "CURRENT_NAME", "Current point's star name", "");
    IUFillText(&AlignProgressT[ALIGN_SYNCED_NAMES], "SYNCED_NAMES", "Synced star names (this sequence)", "");
    IUFillTextVector(&AlignProgressTP, AlignProgressT, 2, getDeviceName(), "ALIGN_PROGRESS_NAMES",
                       "Alignment progress (names)", "Main Control", IP_RO, 60, IPS_IDLE);

    IUFillSwitch(&ArmSyncBelowHorizonS[0], "ARM_SYNC_BELOW_HORIZON", "Allow one Sync below the horizon", ISS_OFF);
    IUFillSwitchVector(&ArmSyncBelowHorizonSP, ArmSyncBelowHorizonS, 1, getDeviceName(), "ARM_SYNC_BELOW_HORIZON_P",
                       "Sync below the horizon (one time)", "Main Control", IP_RW, ISR_NOFMANY, 0, IPS_IDLE);

    IUFillSwitch(&RepositionConfirmS[REPOSITION_CONFIRM_YES], "REPOSITION_CONFIRM_YES", "Adopt new position", ISS_OFF);
    IUFillSwitch(&RepositionConfirmS[REPOSITION_CONFIRM_NO], "REPOSITION_CONFIRM_NO", "Revert to Push-To", ISS_OFF);
    IUFillSwitchVector(&RepositionConfirmSP, RepositionConfirmS, 2, getDeviceName(), "REPOSITION_CONFIRM",
                       "Unexplained reposition", "Main Control", IP_RW, ISR_ATMOST1, 0, IPS_IDLE);

    IUFillSwitch(&ExternalHoldS[EXTERNAL_HOLD_ON], "HOLD_ON", "Hold", ISS_OFF);
    IUFillSwitch(&ExternalHoldS[EXTERNAL_HOLD_OFF], "HOLD_OFF", "Release", ISS_ON);
    IUFillSwitchVector(&ExternalHoldSP, ExternalHoldS, 2, getDeviceName(), "EXTERNAL_HOLD",
                       "External hold", "Main Control", IP_RW, ISR_1OFMANY, 60, IPS_IDLE);
    IUFillText(&ExternalHoldReasonT[0], "REASON", "Reason", "");
    IUFillTextVector(&ExternalHoldReasonTP, ExternalHoldReasonT, 1, getDeviceName(), "EXTERNAL_HOLD_REASON",
                     "External hold reason", "Main Control", IP_RW, 60, IPS_IDLE);

    IUFillText(&BindingT[0], "MISSING", "Devices not read", "");
    IUFillTextVector(&BindingTP, BindingT, 1, getDeviceName(), "BRIDGE_BINDING", "Reads its devices", "Main Control", IP_RO, 60,
                     IPS_IDLE);

    IUFillSwitch(&OwnAlignmentS[OWN_ALIGNMENT_ON], "OWN_ALIGNMENT_ON", "Own alignment: never sync on its own", ISS_OFF);
    IUFillSwitch(&OwnAlignmentS[OWN_ALIGNMENT_OFF], "OWN_ALIGNMENT_OFF", "Bridge keeps it synced", ISS_ON);
    IUFillSwitchVector(&OwnAlignmentSP, OwnAlignmentS, 2, getDeviceName(), "MOUNT_OWN_ALIGNMENT", "This mount's alignment",
                       "Main Control", IP_RW, ISR_1OFMANY, 60, IPS_IDLE);
    IUFillText(&OwnAlignmentMountsT[0], "MOUNTS", "Mounts with their own alignment", "");
    IUFillTextVector(&OwnAlignmentMountsTP, OwnAlignmentMountsT, 1, getDeviceName(), "OWN_ALIGNMENT_MOUNTS",
                     "Own alignment (saved)", "Options", IP_RW, 60, IPS_IDLE);
    IUFillNumber(&SyncOfferN[0], "DRIFT_ARCMIN", "Difference not synced (arcmin)", "%.1f", 0, 100000, 0, 0);
    IUFillNumberVector(&SyncOfferNP, SyncOfferN, 1, getDeviceName(), "MOUNT_SYNC_OFFER", "Sync on request", "Main Control",
                       IP_RO, 60, IPS_IDLE);

    IUFillText(&OnStepWatchT[0], "STATUS", "OnStep controller", "");
    IUFillTextVector(&OnStepWatchTP, OnStepWatchT, 1, getDeviceName(), "ONSTEP_WATCH", "Hand controller GoTos", "Main Control",
                     IP_RO, 60, IPS_IDLE);

    IUFillNumber(&ExternalHoldSeenN[0], "MOUNT_SYNCS", "Syncs by other clients during the hold", "%.0f", 0, 100000, 0, 0);
    IUFillNumberVector(&ExternalHoldSeenNP, ExternalHoldSeenN, 1, getDeviceName(), "EXTERNAL_HOLD_SEEN",
                       "During the hold", "Main Control", IP_RO, 60, IPS_IDLE);

    IUFillSwitch(&TargetSourceS[TARGET_SOURCE_PIFINDER], "TARGET_SOURCE_PIFINDER", "PiFinder", ISS_ON);
    IUFillSwitch(&TargetSourceS[TARGET_SOURCE_MOUNT], "TARGET_SOURCE_MOUNT", "Mount", ISS_OFF);
    IUFillSwitchVector(&TargetSourceSP, TargetSourceS, 2, getDeviceName(), "TARGET_SOURCE",
                       "Following", "Main Control", IP_RO, ISR_1OFMANY, 0, IPS_IDLE);

    // See the header comment - starts at a large/"ancient" value; only ever
    // reset to 0 by an actual TargetSourceSP change in setTargetSource().
    IUFillNumber(&TargetSourceAgeN[0], "AGE_SEC", "Seconds since Following changed", "%.0f", 0, 1e9, 0, 1e9);
    IUFillNumberVector(&TargetSourceAgeNP, TargetSourceAgeN, 1, getDeviceName(), "TARGET_SOURCE_AGE",
                       "Following age", "Main Control", IP_RO, 60, IPS_IDLE);

    // See the header comment.
    IUFillNumber(&CorrectionAgeN[0], "AGE_SEC", "Seconds since last self-sent mount command", "%.0f", 0, 1e9, 0, 1e9);
    IUFillNumberVector(&CorrectionAgeNP, CorrectionAgeN, 1, getDeviceName(), "CORRECTION_AGE",
                       "Correction age", "Main Control", IP_RO, 60, IPS_IDLE);

    IUFillNumber(&DriftThresholdN[0], "THRESHOLD_ARCMIN", "Threshold (arcmin)", "%.1f", 0.1, 600, 0.5, 5);
    IUFillNumberVector(&DriftThresholdNP, DriftThresholdN, 1, getDeviceName(), "DRIFT_THRESHOLD",
                       "Drift Threshold", "Main Control", IP_RW, 60, IPS_IDLE);

    IUFillNumber(&MaxSyncDriftN[0], "MAX_SYNC_DRIFT_ARCMIN", "Max auto-Sync drift (arcmin)", "%.0f", 10, 10000, 10, 120);
    IUFillNumberVector(&MaxSyncDriftNP, MaxSyncDriftN, 1, getDeviceName(), "MAX_SYNC_DRIFT",
                       "Auto-Sync sanity limit", "Main Control", IP_RW, 60, IPS_IDLE);

    IUFillNumber(&SolveCertaintyN[0], "MIN_DIGITS", "False-positive probability at most 1e-N (0 = take all)", "%.0f", 0, 100, 1,
                 g_minSolveCertaintyDigits);
    IUFillNumberVector(&SolveCertaintyNP, SolveCertaintyN, 1, getDeviceName(), "SOLVE_CERTAINTY", "Solve certainty",
                       "Main Control", IP_RW, 60, IPS_IDLE);

    IUFillNumber(&SolveFreshnessMaxAgeN[0], "MAX_AGE_SEC", "Max solve age (s)", "%.1f", 0.5, 60, 0.5, 5);
    IUFillNumberVector(&SolveFreshnessMaxAgeNP, SolveFreshnessMaxAgeN, 1, getDeviceName(), "SOLVE_FRESHNESS",
                       "Auto-correct solve freshness", "Main Control", IP_RW, 60, IPS_IDLE);

    IUFillNumber(&DriftStatusN[0], "DRIFT_ARCMIN", "Current drift (arcmin)", "%.2f", 0, 10000, 0, 0);
    IUFillNumberVector(&DriftStatusNP, DriftStatusN, 1, getDeviceName(), "DRIFT_STATUS", "Status",
                       "Main Control", IP_RO, 60, IPS_IDLE);

    // §8.8: see the header comment. Range/step match isAboveHorizon()'s own
    // libnova output (degrees, -90..90); IPS_IDLE until the first real
    // reading, same convention as most other status properties here.
    IUFillNumber(&MountHorizonStatusN[0], "ALTITUDE_DEG", "Mount altitude (deg)", "%.1f", -90, 90, 0, 0);
    IUFillNumber(&MountHorizonStatusN[1], "AZIMUTH_DEG", "Mount azimuth (deg, from north)", "%.1f", 0, 360, 0, 0);
    IUFillNumberVector(&MountHorizonStatusNP, MountHorizonStatusN, 2, getDeviceName(), "MOUNT_HORIZON_STATUS",
                       "Mount horizon status", "Main Control", IP_RO, 60, IPS_IDLE);

    IUFillNumber(&PiFinderHorizonStatusN[0], "ALTITUDE_DEG", "PiFinder altitude (deg)", "%.1f", -90, 90, 0, 0);
    IUFillNumber(&PiFinderHorizonStatusN[1], "AZIMUTH_DEG", "PiFinder azimuth (deg, from north)", "%.1f", 0, 360, 0, 0);
    IUFillNumberVector(&PiFinderHorizonStatusNP, PiFinderHorizonStatusN, 2, getDeviceName(), "PIFINDER_HORIZON_STATUS",
                       "PiFinder horizon status", "Main Control", IP_RO, 60, IPS_IDLE);

    // Sky Position Panel (issue #600): see the header comment.
    IUFillNumber(&GotoTargetHorizonStatusN[0], "ALTITUDE_DEG", "Goto target altitude (deg)", "%.1f", -90, 90, 0, 0);
    IUFillNumber(&GotoTargetHorizonStatusN[1], "AZIMUTH_DEG", "Goto target azimuth (deg, from north)", "%.1f", 0, 360, 0, 0);
    IUFillNumberVector(&GotoTargetHorizonStatusNP, GotoTargetHorizonStatusN, 2, getDeviceName(), "GOTO_TARGET_HORIZON_STATUS",
                       "Goto target horizon status", "Main Control", IP_RO, 60, IPS_IDLE);
    IUFillNumber(&HeldTargetHorizonStatusN[0], "ALTITUDE_DEG", "Push-To altitude (deg)", "%.1f", -90, 90, 0, 0);
    IUFillNumber(&HeldTargetHorizonStatusN[1], "AZIMUTH_DEG", "Push-To azimuth (deg, from north)", "%.1f", 0, 360, 0, 0);
    IUFillNumberVector(&HeldTargetHorizonStatusNP, HeldTargetHorizonStatusN, 2, getDeviceName(), "HELD_TARGET_HORIZON_STATUS",
                       "Push-To horizon status", "Main Control", IP_RO, 60, IPS_IDLE);
    IUFillNumber(&TargetStatusN[TARGET_STATUS_RA], "RA", "Target RA (JNow, h)", "%.6f", 0, 24, 0, 0);
    IUFillNumber(&TargetStatusN[TARGET_STATUS_DEC], "DEC", "Target DEC (JNow, deg)", "%.6f", -90, 90, 0, 0);
    IUFillNumber(&TargetStatusN[TARGET_STATUS_OFFSET], "OFFSET_ARCMIN", "PiFinder offset from the target (arcmin)", "%.2f", 0, 10800, 0, 0);
    IUFillNumber(&TargetStatusN[TARGET_STATUS_AGE], "AGE_SEC", "Age of the target request (s)", "%.0f", 0, 1e9, 0, 0);
    IUFillNumberVector(&TargetStatusNP, TargetStatusN, 4, getDeviceName(), "TARGET_STATUS",
                       "Target (as requested)", "Main Control", IP_RO, 60, IPS_IDLE);
    IUFillText(&TargetStatusSourceT[0], "SOURCE", "Requested on", "");
    IUFillTextVector(&TargetStatusSourceTP, TargetStatusSourceT, 1, getDeviceName(), "TARGET_STATUS_SOURCE",
                     "Target source", "Main Control", IP_RO, 60, IPS_IDLE);
    IUFillNumber(&PositioningStatusN[POSITIONING_ATTEMPT], "ATTEMPT", "Refine attempts used", "%.0f", 0, 10, 0, 0);
    IUFillNumber(&PositioningStatusN[POSITIONING_ATTEMPTS_MAX], "ATTEMPTS_MAX", "Refine attempts allowed", "%.0f", 0, 10, 0, MAX_SETTLE_RETRIES);
    IUFillNumber(&PositioningStatusN[POSITIONING_RESIDUAL], "RESIDUAL_ARCMIN", "Residual at the last check (arcmin)", "%.1f", 0, 10800, 0, 0);
    IUFillNumber(&PositioningStatusN[POSITIONING_ELAPSED], "ELAPSED_SEC", "Time since the move began (s)", "%.0f", 0, 1e6, 0, 0);
    IUFillNumber(&PositioningStatusN[POSITIONING_TO_GO], "TO_GO_DEG", "Distance still to slew (deg)", "%.1f", 0, 180, 0, 0);
    IUFillNumber(&PositioningStatusN[POSITIONING_SOLVE_AGE], "SOLVE_AGE_SEC", "Age of PiFinder's last solve (s, -1 unknown)", "%.0f", -1, 1e6, 0, -1);
    IUFillNumber(&PositioningStatusN[POSITIONING_HANDS_OFF], "HANDS_OFF", "Hands off the hand controller (0/1)", "%.0f", 0, 1, 1, 0);
    IUFillNumberVector(&PositioningStatusNP, PositioningStatusN, 7, getDeviceName(), "POSITIONING_STATUS",
                       "Positioning status", "Main Control", IP_RO, 60, IPS_IDLE);
    IUFillText(&PositioningPhaseT[0], "PHASE", "Phase", "IDLE");
    IUFillText(&PositioningPhaseT[1], "REASON", "Why not correcting", "");
    IUFillTextVector(&PositioningPhaseTP, PositioningPhaseT, 2, getDeviceName(), "POSITIONING_PHASE",
                     "Positioning phase", "Main Control", IP_RO, 60, IPS_IDLE);
    IUFillNumber(&ObserverLocationN[0], "LAT", "Latitude (deg, north)", "%.4f", -90, 90, 0, 0);
    IUFillNumber(&ObserverLocationN[1], "LONG", "Longitude (deg, east)", "%.4f", -180, 180, 0, 0);
    IUFillNumberVector(&ObserverLocationNP, ObserverLocationN, 2, getDeviceName(), "OBSERVER_LOCATION",
                       "Observer location", "Main Control", IP_RO, 60, IPS_IDLE);

    // See the header comment - durable (config-file) record of the mount's
    // last-seen position, read back at Connect()-time to tell a Bridge-only
    // restart apart from a genuine fresh mount connection.
    IUFillNumber(&LastKnownMountPosN[LAST_KNOWN_MOUNT_RA], "RA", "RA (JNow, h)", "%.6f", 0, 24, 0, 0);
    IUFillNumber(&LastKnownMountPosN[LAST_KNOWN_MOUNT_DE], "DEC", "DEC (JNow, deg)", "%.6f", -90, 90, 0, 0);
    IUFillNumberVector(&LastKnownMountPosNP, LastKnownMountPosN, 2, getDeviceName(), "LAST_KNOWN_MOUNT_POS",
                       "Last known mount position", "Main Control", IP_RO, 60, IPS_IDLE);

    // See the header comment - the fixed J2000 coordinate of the last
    // genuinely new target, distinct from the tactical (JNow) held target.
    IUFillNumber(&OriginalTargetN[ORIGINAL_TARGET_RA], "RA", "RA (J2000, h)", "%.6f", 0, 24, 0, 0);
    IUFillNumber(&OriginalTargetN[ORIGINAL_TARGET_DE], "DEC", "DEC (J2000, deg)", "%.6f", -90, 90, 0, 0);
    IUFillNumberVector(&OriginalTargetNP, OriginalTargetN, 2, getDeviceName(), "ORIGINAL_TARGET",
                       "Held position (J2000)", "Main Control", IP_RO, 60, IPS_IDLE);
    IUFillNumber(&PushToTargetN[ORIGINAL_TARGET_RA], "RA", "RA (J2000, h)", "%.6f", 0, 24, 0, 0);
    IUFillNumber(&PushToTargetN[ORIGINAL_TARGET_DE], "DEC", "DEC (J2000, deg)", "%.6f", -90, 90, 0, 0);
    IUFillNumberVector(&PushToTargetNP, PushToTargetN, 2, getDeviceName(), "PUSH_TO_TARGET",
                       "Push-To (J2000)", "Main Control", IP_RO, 60, IPS_IDLE);

    IUFillNumber(&OriginalTargetDriftN[0], "DRIFT_ARCMIN", "Drift from original target (arcmin)", "%.2f", 0, 10000, 0, 0);
    IUFillNumberVector(&OriginalTargetDriftNP, OriginalTargetDriftN, 1, getDeviceName(), "ORIGINAL_TARGET_DRIFT",
                       "Original target drift", "Main Control", IP_RO, 60, IPS_IDLE);

    // Distinct from DriftStatusNP - that one means "the mount is tracking a
    // bit imprecisely, will self-correct". This means the mount refused a
    // Goto/Sync outright (e.g. an elevation or cable-wrap/axis limit), which
    // is what led to the balcony-wall incident: the software silently
    // accepted the refusal instead of telling the user. IPS_ALERT while a
    // refusal is active, IPS_OK once a subsequent attempt succeeds.
    IUFillText(&MountRejectT[0], "MESSAGE", "Message", "");
    IUFillTextVector(&MountRejectTP, MountRejectT, 1, getDeviceName(), "MOUNT_REJECT",
                       "Mount refused Goto/Sync", "Main Control", IP_RO, 60, IPS_IDLE);

    IUFillText(&PiFinderOrientationT[ORIENTATION_MOUNT_TYPE], "MOUNT_TYPE", "PiFinder's Mount Type", "");
    IUFillText(&PiFinderOrientationT[ORIENTATION_SCREEN_DIRECTION], "SCREEN_DIRECTION", "PiFinder Type", "");
    IUFillTextVector(&PiFinderOrientationTP, PiFinderOrientationT, 2, getDeviceName(), "PIFINDER_ORIENTATION",
                       "PiFinder Orientation", "Main Control", IP_RO, 60, IPS_IDLE);

    addDebugControl();
    setDefaultPollingPeriod(2000);

    return true;
}

void PiFinderMountBridge::ISGetProperties(const char *dev)
{
    DefaultDevice::ISGetProperties(dev);

    defineProperty(&SettingsTP);
    defineProperty(&ActiveDeviceTP);
    defineProperty(&ShadowDeviceTP);

    if (!m_configLoaded)
    {
        loadConfig(true);
        m_configLoaded = true;
    }
}

bool PiFinderMountBridge::updateProperties()
{
    DefaultDevice::updateProperties();

    if (isConnected())
    {
        defineProperty(&BridgeModeSP);
        defineProperty(&CorrectionActionSP);
        defineProperty(&ManualTriggerSP);
        defineProperty(&SyncToCoordsNP);
        defineProperty(&AbortMountSP);
        defineProperty(&MultiPointAlignSP);
        defineProperty(&AlignConfigNP);
        defineProperty(&AlignDirectionSP);
        defineProperty(&AlignProgressNP);
        defineProperty(&AlignProgressTP);
        defineProperty(&DriftThresholdNP);
        defineProperty(&MaxSyncDriftNP);
        defineProperty(&SolveFreshnessMaxAgeNP);
        defineProperty(&DriftStatusNP);
        defineProperty(&MountHorizonStatusNP);
        defineProperty(&PiFinderHorizonStatusNP);
        defineProperty(&GotoTargetHorizonStatusNP);
        defineProperty(&HeldTargetHorizonStatusNP);
        defineProperty(&TargetStatusNP);
        defineProperty(&PositioningStatusNP);
        defineProperty(&PositioningPhaseTP);
        defineProperty(&TargetStatusSourceTP);
        defineProperty(&ObserverLocationNP);
        defineProperty(&LastKnownMountPosNP);
        defineProperty(&OriginalTargetNP);
        defineProperty(&PushToTargetNP);
        defineProperty(&OriginalTargetDriftNP);
        defineProperty(&MountRejectTP);
        defineProperty(&PiFinderOrientationTP);
        defineProperty(&ShadowSyncSP);
        defineProperty(&RepositionConfirmSP);
        defineProperty(&ArmSyncBelowHorizonSP);
        defineProperty(&ExternalHoldSP);
        defineProperty(&ExternalHoldReasonTP);
        defineProperty(&ExternalHoldSeenNP);
        defineProperty(&BindingTP);
        defineProperty(&OnStepWatchTP);
        defineProperty(&OwnAlignmentSP);
        defineProperty(&SolveCertaintyNP);
        defineProperty(&OwnAlignmentMountsTP);
        defineProperty(&SyncOfferNP);
        defineProperty(&AlignSaveSP);
        defineProperty(&OnStepAlignNP);
        defineProperty(&TargetSourceSP);
        defineProperty(&TargetSourceAgeNP);
        defineProperty(&CorrectionAgeNP);

        // Restore the saved Coupling mode/threshold/etc. now that their
        // properties actually exist - see m_connectedConfigLoaded's
        // comment. Applies via the normal IUUpdateSwitch path, same as a
        // client sending it, so BridgeModeSP.s/IDSetSwitch etc. still fire
        // correctly. Deliberately still a one-time-per-process bootstrap
        // (unlike the invariant check below): re-reading the saved config
        // file on every later reconnect within the same running process
        // would silently discard any in-session change (e.g. a Coupling
        // mode picked this session but not yet saved to disk for whatever
        // reason) the moment the device happens to disconnect/reconnect -
        // not the same "correct a bad hidden default" job as the check
        // below, which is safe to repeat because it only ever acts when
        // the invariant is already violated.
        if (!m_connectedConfigLoaded)
        {
            loadConfig(true);
            m_connectedConfigLoaded = true;
        }

        // Self-healing guarantee (2026-09-07, direct feedback): "some
        // Coupling mode is always active, defaulting to Verify/Alert if
        // none was ever explicitly chosen" must hold regardless of WHY
        // it might not - a stale/corrupted saved config with every
        // switch written Off, a partially-written config file, or any
        // other way BridgeModeSP could end up with none of its
        // ISR_1OFMANY switches actually On. Not something to diagnose
        // case-by-case - just verify the invariant directly and fix it
        // on the spot if it doesn't hold, exactly like the RA0/Dec0
        // guards elsewhere in this file don't ask why a bad value
        // arrived before rejecting it.
        //
        // Extended 2026-09-13 (direct feedback): moved out of the
        // m_connectedConfigLoaded gate above - as written, this only ever
        // ran on this driver PROCESS's very first connect, so a LATER
        // disconnect/reconnect within the same still-running process
        // skipped it entirely even though the exact same "no active
        // switch" state could in principle still occur by then (nothing
        // here resets BridgeModeSP's in-memory state on disconnect, but a
        // future code path doing so, or an explicit CONFIG_LOAD reloading
        // a corrupted file, wouldn't be caught until the whole driver
        // process itself restarted). Idempotent and cheap (a single
        // IUFindOnSwitch check, only acting when it's actually violated),
        // so running it on every connect costs nothing on the common,
        // already-healthy path.
        if (!IUFindOnSwitch(&BridgeModeSP))
        {
            LOG_WARN("BRIDGE_MODE had no active switch on connect - "
                     "defaulting to Verify/Alert only and re-saving.");
            IUResetSwitch(&BridgeModeSP);
            BridgeModeS[MODE_VERIFY_ALERT].s = ISS_ON;
            BridgeModeSP.s = IPS_OK;
            IDSetSwitch(&BridgeModeSP, nullptr);
            saveConfig(true, BridgeModeSP.name);
        }
    }
    else
    {
        deleteProperty(BridgeModeSP.name);
        deleteProperty(CorrectionActionSP.name);
        deleteProperty(ManualTriggerSP.name);
        deleteProperty(SyncToCoordsNP.name);
        deleteProperty(AbortMountSP.name);
        deleteProperty(MultiPointAlignSP.name);
        deleteProperty(AlignConfigNP.name);
        deleteProperty(AlignDirectionSP.name);
        deleteProperty(AlignProgressNP.name);
        deleteProperty(AlignProgressTP.name);
        deleteProperty(DriftThresholdNP.name);
        deleteProperty(MaxSyncDriftNP.name);
        deleteProperty(SolveFreshnessMaxAgeNP.name);
        deleteProperty(DriftStatusNP.name);
        deleteProperty(MountHorizonStatusNP.name);
        deleteProperty(PiFinderHorizonStatusNP.name);
        deleteProperty(GotoTargetHorizonStatusNP.name);
        deleteProperty(HeldTargetHorizonStatusNP.name);
        deleteProperty(TargetStatusNP.name);
        deleteProperty(PositioningStatusNP.name);
        deleteProperty(PositioningPhaseTP.name);
        deleteProperty(TargetStatusSourceTP.name);
        deleteProperty(ObserverLocationNP.name);
        deleteProperty(LastKnownMountPosNP.name);
        deleteProperty(OriginalTargetNP.name);
        deleteProperty(PushToTargetNP.name);
        deleteProperty(OriginalTargetDriftNP.name);
        deleteProperty(MountRejectTP.name);
        deleteProperty(PiFinderOrientationTP.name);
        deleteProperty(ShadowSyncSP.name);
        deleteProperty(RepositionConfirmSP.name);
        deleteProperty(ArmSyncBelowHorizonSP.name);
        deleteProperty(ExternalHoldSP.name);
        deleteProperty(ExternalHoldReasonTP.name);
        deleteProperty(ExternalHoldSeenNP.name);
        deleteProperty(BindingTP.name);
        deleteProperty(OnStepWatchTP.name);
        deleteProperty(OwnAlignmentSP.name);
        deleteProperty(SolveCertaintyNP.name);
        deleteProperty(OwnAlignmentMountsTP.name);
        deleteProperty(SyncOfferNP.name);
        deleteProperty(AlignSaveSP.name);
        deleteProperty(OnStepAlignNP.name);
        deleteProperty(TargetSourceSP.name);
        deleteProperty(TargetSourceAgeNP.name);
        deleteProperty(CorrectionAgeNP.name);
    }

    return true;
}

bool PiFinderMountBridge::Connect()
{
    const std::string piFinderName = textOf(ActiveDeviceT[ACTIVE_PIFINDER]);
    const std::string mountName = textOf(ActiveDeviceT[ACTIVE_MOUNT]);

    if (mountName.empty())
    {
        LOG_ERROR("No mount device configured - set Active devices -> Mount first.");
        return false;
    }

    const std::string serverHost = textOf(SettingsT[INDISERVER_HOST]);
    const std::string serverPort = textOf(SettingsT[INDISERVER_PORT]);
    int port = 0;
    try
    {
        port = std::stoi(serverPort);
    }
    catch (const std::exception &)
    {
        port = 0;
    }
    if (serverHost.empty() || port <= 0 || port > 65535)
    {
        LOGF_ERROR("indiserver host/port not usable ('%s':'%s') - set Settings -> indiserver host and port first.", serverHost.c_str(),
                   serverPort.c_str());
        return false;
    }

    m_client->setServer(serverHost.c_str(), port);
    m_client->setDevices(piFinderName, mountName);
    m_client->setShadowDevice(textOf(ShadowDeviceT[SHADOW_DEVICE]));

    if (!m_client->connectServer())
    {
        LOGF_ERROR("Failed to connect to indiserver at %s:%d", serverHost.c_str(), port);
        return false;
    }

    LOGF_INFO("Bridging %s -> %s.", piFinderName.c_str(), mountName.c_str());
    m_didInitialSync = false;

    // #372, docs/concepts/mount_bridge_external_hold.md §2.3: EXTERNAL_HOLD
    // is never persisted and always starts released on (re)connect - a
    // stale HOLD_ON surviving a manual Disconnect/Reconnect (e.g. the
    // Control Center's own watchdog crashed or was killed while holding)
    // would otherwise silently leave every acting behavior suppressed with
    // no obvious cause.
    if (ExternalHoldS[EXTERNAL_HOLD_ON].s == ISS_ON)
        LOG_WARN("External hold was still ON from before this (re)connect - releasing it now.");
    IUResetSwitch(&ExternalHoldSP);
    ExternalHoldS[EXTERNAL_HOLD_OFF].s = ISS_ON;
    ExternalHoldSP.s = IPS_IDLE;
    IUSaveText(&ExternalHoldReasonT[0], "");
    ExternalHoldReasonTP.s = IPS_IDLE;

    SetTimer(getCurrentPollingPeriod());
    return true;
}

bool PiFinderMountBridge::Disconnect()
{
    m_onstep.stop();
    m_onstepAligning = false;
    m_client->disconnectServer();
    return true;
}

void PiFinderMountBridge::syncMountTypeToPiFinder()
{
    std::string mountType;
    if (!m_client || !m_client->getMountType(mountType))
        return;

    if (mountType == m_lastSyncedMountType)
        return;

    // PiFinder's web server falls back to 8080 if port 80 is already taken
    // (e.g. StellarMate's own nginx/dashboard) - same probe order the
    // gui_installer status page already uses for its OLED mirror.
    const std::string piFinderHost = textOf(SettingsT[PIFINDER_HTTP_HOST]);
    if (httpPostMountType("http://" + piFinderHost + ":8080/api/set_mount_type", mountType) ||
        (nothingOn8080() && (httpPostMountType("http://" + piFinderHost + "/api/set_mount_type", mountType) ||
                                      (piFinderHostIsRemote(piFinderHost) && httpPostMountType("http://" + piFinderHost + ":8081/api/set_mount_type", mountType)))))
    {
        LOGF_INFO("Mount type '%s' pushed to PiFinder.", mountType.c_str());
        m_lastSyncedMountType = mountType;
    }
}

void PiFinderMountBridge::keepPiFinderAwake()
{
    // Same 80-then-8080 fallback order as syncMountTypeToPiFinder() above.
    // Best-effort - a failed keep-awake call isn't fatal to the Goto, it
    // just means PiFinder might go/stay asleep and the next sync-before-Goto
    // attempt waits for its own next fresh solve, same as before this
    // mechanism existed.
    const std::string piFinderHost = textOf(SettingsT[PIFINDER_HTTP_HOST]);
    httpPostKeepAwake("http://" + piFinderHost + ":8080/api/keep_awake") ||
        (nothingOn8080() && (httpPostKeepAwake("http://" + piFinderHost + "/api/keep_awake") ||
                                      (piFinderHostIsRemote(piFinderHost) && httpPostKeepAwake("http://" + piFinderHost + ":8081/api/keep_awake"))));
}

void PiFinderMountBridge::syncOrientationStatus()
{
    // Cooldown, same fix and same reasoning as fetchFreshPiFinderPosition()'s
    // own (issue #238): this runs unconditionally on EVERY TimerHit() tick
    // (see TimerHit() itself), with no early-return before its own blocking
    // 80-then-8080 curl pair (1500ms timeout each per httpGetPiFinderOrientation()).
    // fetchFreshPiFinderPosition() already had exactly this gap closed for
    // its own call sites, but this one was never given the same protection -
    // found live (2026-09-19) instrumenting the "no fresh solve" stall: a
    // slow/unresponsive PiFinder HTTP API would make THIS call re-block the
    // driver's single event-loop thread on every single tick, indefinitely,
    // with no backoff - the same "30+ seconds, indistinguishable from the
    // driver itself being hung" pattern #238 already diagnosed once, just at
    // an un-cooled-down call site instead of the one that got fixed.
    static time_t s_lastOrientationFailureTime = 0;
    const time_t nowOrientation = time(nullptr);
    if (s_lastOrientationFailureTime != 0 &&
        difftime(nowOrientation, s_lastOrientationFailureTime) < FRESH_POSITION_FAILURE_COOLDOWN_SEC)
        return;

    std::string piFinderMountType, screenDirection;
    const std::string piFinderHost = textOf(SettingsT[PIFINDER_HTTP_HOST]);
    const bool gotOrientation =
        httpGetPiFinderOrientation("http://" + piFinderHost + ":8080/api/orientation_status", piFinderMountType, screenDirection) ||
        (nothingOn8080() && (httpGetPiFinderOrientation("http://" + piFinderHost + "/api/orientation_status", piFinderMountType, screenDirection) ||
                                      (piFinderHostIsRemote(piFinderHost) && httpGetPiFinderOrientation("http://" + piFinderHost + ":8081/api/orientation_status", piFinderMountType, screenDirection))));
    s_lastOrientationFailureTime = gotOrientation ? 0 : nowOrientation;
    if (!gotOrientation)
        return; // PiFinder unreachable this tick - leave the last-known values/state showing rather than blank them

    std::string indiMountType;
    const bool haveIndiMountType = m_client && m_client->getMountType(indiMountType);

    // Both sides already use the exact same two-value vocabulary ("EQ"/
    // "Alt/Az") - see /api/set_mount_type's accepted values and
    // getMountType()'s own mapping - so this is a plain string compare, no
    // separate normalization needed.
    const bool mountTypeMatches = haveIndiMountType && indiMountType == piFinderMountType;

    const std::string key = piFinderMountType + "|" + screenDirection + "|" + (mountTypeMatches ? "1" : "0") +
                             "|" + (haveIndiMountType ? "1" : "0");
    if (key == m_lastOrientationStatusKey)
        return; // nothing changed since last publish - avoid redundant INDI traffic every tick

    m_lastOrientationStatusKey = key;
    IUSaveText(&PiFinderOrientationT[ORIENTATION_MOUNT_TYPE], piFinderMountType.c_str());
    IUSaveText(&PiFinderOrientationT[ORIENTATION_SCREEN_DIRECTION], screenDirection.c_str());
    // No INDI mount type known yet (not connected, or a driver that doesn't
    // report it) - IPS_IDLE rather than a false-positive IPS_ALERT, since
    // there's nothing to actually disagree with yet.
    PiFinderOrientationTP.s = !haveIndiMountType ? IPS_IDLE : (mountTypeMatches ? IPS_OK : IPS_ALERT);
    IDSetText(&PiFinderOrientationTP, nullptr);
}

bool PiFinderMountBridge::isShadowDeviceSafe() const
{
    const std::string shadowName = textOf(ShadowDeviceT[SHADOW_DEVICE]);
    if (shadowName.empty())
        return false;

    // Must never fire if the shadow name happens to coincide with a real,
    // load-bearing device (typo, profile mixup, future reconfiguration) -
    // otherwise Shadow Sync would start Sync-ing the REAL mount or
    // PiFinder straight from PiFinder's raw live position, completely
    // bypassing Coupling's threshold/freshness/MaxSyncDrift gates. Found
    // via user pushback (2026-08-08) while designing the auto-arm below -
    // auto-arming removes the one manual "did I really mean to point this
    // there" pause a human had before, so this check has to stand in for
    // it unconditionally.
    if (shadowName == textOf(ActiveDeviceT[ACTIVE_MOUNT]))
        return false;
    if (shadowName == textOf(ActiveDeviceT[ACTIVE_PIFINDER]))
        return false;

    return true;
}

void PiFinderMountBridge::autoArmShadowSyncIfDevicePresent()
{
    // Auto-enables ShadowSyncSP the moment its target device is actually
    // present and safe to use - User decision (2026-08-08): keep the
    // manual switch (discoverable, real off-switch) rather than removing
    // it, but make sure nobody has to remember to (re-)flip it after every
    // driver restart. Fires once per device (re)appearance, not every
    // tick - m_shadowAutoArmed resets below once the device drops out
    // again, so reconnecting re-triggers auto-arm rather than leaving a
    // stale "already armed" flag across a device swap.
    if (!m_client->isShadowReady() || !isShadowDeviceSafe())
    {
        m_shadowAutoArmed = false;
        m_shadowSyncCheckedSavedDisable = false;
        return;
    }

    if (m_shadowAutoArmed || ShadowSyncS[SHADOW_SYNC_ENABLE].s == ISS_ON)
    {
        m_shadowAutoArmed = true;
        return;
    }

    // Found live (2026-08-28): reaching here on a plain driver restart
    // (device was present the whole time, only this process restarted)
    // looks identical to a genuine first-ever appearance - m_shadowAutoArmed
    // is always false right after construction either way. Without this
    // check, an explicit "Disable" the user saved to config right before
    // the restart got silently overridden back to enabled every time.
    // IUGetConfigSwitch reads the on-disk config directly rather than the
    // in-memory switch, since the latter's current value doesn't carry the
    // "was this ever actually saved" distinction on its own. Checked once
    // per device (re)appearance (see m_shadowSyncCheckedSavedDisable), not
    // every tick - it's a file read, not free.
    if (!m_shadowSyncCheckedSavedDisable)
    {
        m_shadowSyncCheckedSavedDisable = true;
        ISState savedDisable;
        if (IUGetConfigSwitch(getDeviceName(), ShadowSyncSP.name, ShadowSyncS[SHADOW_SYNC_DISABLE].name, &savedDisable) == 0
            && savedDisable == ISS_ON)
        {
            LOG_INFO("Shadow Sync was explicitly disabled and saved before this restart - leaving it off "
                      "(re-enable it manually if that's no longer wanted).");
            m_shadowAutoArmed = true; // treat as settled - don't re-check every tick
            return;
        }
    }

    IUResetSwitch(&ShadowSyncSP);
    ShadowSyncS[SHADOW_SYNC_ENABLE].s = ISS_ON;
    ShadowSyncSP.s = IPS_OK;
    IDSetSwitch(&ShadowSyncSP, nullptr);
    saveConfig(true, ShadowSyncSP.name);
    m_shadowAutoArmed = true;
    LOGF_INFO("Shadow device '%s' detected - Shadow Sync auto-enabled.", ShadowDeviceT[SHADOW_DEVICE].text);
}

void PiFinderMountBridge::handleShadowSync()
{
    // Deliberately does not depend on m_client->isReady() (which requires
    // the real mount's properties too) - the shadow device (#181) must
    // work independent of ACTIVE_MOUNT/Coupling entirely, purely mirroring
    // PiFinder's own verified position for visualization. Also deliberately
    // never touches DriftStatusNP/exceeded/drift - those describe PiFinder
    // vs the *real* mount, unrelated to this.
    if (ShadowSyncS[SHADOW_SYNC_ENABLE].s != ISS_ON)
        return;

    if (!isShadowDeviceSafe())
        return;

    if (!m_client->isShadowReady())
        return;

    // Same freshness gate as every other automatic action here (#79) -
    // mirroring a stale/IMU-interpolated position would just teach the
    // shadow device to lie too, defeating the point of it being "truth".
    // #227 follow-up (2026-08-19/20): position now comes from the same
    // atomic snapshot as the freshness/source check (see
    // httpGetPiFinderFreshCamPosition()) - the old two-call pattern here
    // could mirror a position already advanced past the verified solve via
    // IMU interpolation, which is exactly the Shadow device visibly
    // drifting apart from PiFinder LX200 that was observed live.
    double piRA, piDec;
    if (!fetchFreshPiFinderPosition(SolveFreshnessMaxAgeN[0].value, textOf(SettingsT[PIFINDER_HTTP_HOST]), piRA, piDec))
        return;

    m_client->syncShadowCoords(piRA, piDec);
}

void PiFinderMountBridge::runModeReadinessCheck()
{
    if (BridgeModeS[MODE_OFF].s == ISS_ON)
        return; // nothing to verify - Coupling being Off is itself the "nothing needed" state

    if (!m_client->isReady())
    {
        // Not fixable here (needs the devices to actually connect) - just
        // make sure it's visible instead of silently doing nothing until
        // someone notices drift never updates. TimerHit()'s own isReady()
        // gate already handles this correctly once connected; this is
        // purely a heads-up at the moment the mode was chosen.
        LOG_WARN("Coupling mode enabled, but PiFinder and/or mount aren't both connected yet - "
                 "will start once ready.");
    }

    // A sanity limit smaller than the correction threshold would silently
    // block every correction whose drift falls between the two forever -
    // "exceeds threshold" but also "exceeds sanity cap", so it never syncs
    // and the GUI just shows a permanent, unexplained Alert. Safe to
    // auto-fix (raising a limit is strictly less restrictive, never a
    // safety regression) rather than just warn.
    if (MaxSyncDriftN[0].value < DriftThresholdN[0].value)
    {
        LOGF_WARN("Auto-Sync sanity limit (%.1f') was smaller than Threshold (%.1f') - corrections in "
                  "that gap could never fire. Raised the sanity limit to match.",
                  MaxSyncDriftN[0].value, DriftThresholdN[0].value);
        MaxSyncDriftN[0].value = DriftThresholdN[0].value;
        MaxSyncDriftNP.s = IPS_OK;
        IDSetNumber(&MaxSyncDriftNP, nullptr);
        saveConfig(true, MaxSyncDriftNP.name);
    }
}

void PiFinderMountBridge::setPositioningResult(PositioningResult result, double residualArcmin)
{
    m_positioningResult = result;
    m_positioningResidual = residualArcmin;
}

bool PiFinderMountBridge::mountArrivedWhereSent(double sentRA, double sentDec, double mountRA, double mountDec)
{
    if (std::isnan(sentRA) || std::isnan(sentDec))
        return true;
    const double missed = angularSeparationArcmin(mountRA, mountDec, sentRA, sentDec);
    if (missed <= MOUNT_ARRIVAL_LIMIT_ARCMIN)
        return true;
    char message[240];
    snprintf(message, sizeof(message),
             "The mount stopped %.1f deg from where it was sent (aborted slew, a limit, or a wrong alignment model - check or clear its alignment points)",
             missed / 60.0);
    LOGF_ERROR("%s. Not syncing.", message);
    setMountRejectWarning(true, message);
    setPositioningResult(PositioningResult::OFF_TARGET, missed);
    return false;
}

bool PiFinderMountBridge::landingCorrectionWithoutSync() const
{
    // Measured only on the Telescope Simulator (#747 §2 item 7). Other drivers publish the same point set (SkyWatcher Alt-Az,
    // AstroTrac, Digital Setting Circle - checked 2026-12-01 against INDI 2.2.5) but drive real mechanics: there a shifted GoTo
    // leaves the reported position off by the mechanical error (§5 question 6). They keep the Sync until that is measured.
    return m_client != nullptr && m_client->getMountAlignmentPoints() >= 0 &&
           m_client->getMountDriverExec() == "indi_simulator_telescope";
}

bool PiFinderMountBridge::sendShiftedGoto(double targetRA, double targetDec, double piRA, double piDec)
{
    double mountRA, mountDec;
    if (!m_client->getMountRADE(mountRA, mountDec))
        return false;
    double raShift = std::fmod(targetRA - piRA, 24.0);
    if (raShift > 12.0)
        raShift -= 24.0;
    else if (raShift < -12.0)
        raShift += 24.0;
    const double ra = std::fmod(mountRA + raShift + 24.0, 24.0);
    const double dec = std::max(-90.0, std::min(90.0, mountDec + (targetDec - piDec)));
    LOGF_INFO("Landing correction without Sync (the mount's driver keeps an alignment model): GoTo RA %.4fh, DEC %.4f deg, "
              "shifted %.1f arcmin from where the mount reports itself.",
              ra, dec, angularSeparationArcmin(ra, dec, mountRA, mountDec));
    // The shifted point is the Bridge's own correction, not a Target anybody asked for: the Target (TARGET_STATUS, the Control
    // Center, the distance to it) stays the user's. Without this the mount's newer target replaced it with the shifted point
    // and PiFinder's offset was measured from there. The run keeps the target and ignores the shifted point's echo.
    m_client->beginOwnRun();
    const bool sent = sendMountCoordsSafe(ra, dec, "TRACK");
    m_client->endOwnRun();
    return sent;
}

// Positioning status (#665): derived from the forward/correct state machines, changes none of them.
std::string PiFinderMountBridge::distanceText(double arcmin)
{
    char text[32];
    if (arcmin >= 60.0)
        snprintf(text, sizeof(text), "%.0f deg", arcmin / 60.0);
    else
        snprintf(text, sizeof(text), "%.1f'", arcmin);
    return text;
}

void PiFinderMountBridge::publishPositioningStatus()
{
    const double now = nowEpochSeconds();
    const char *phase = "IDLE";
    int attempt = 0;
    bool handsOff = false;
    double toGoDeg = 0.0, targetRA = 0.0, targetDec = 0.0;
    bool slewing = false;

    if (m_forwardState == ForwardState::SLEWING || m_forwardState == ForwardState::SETTLING)
    {
        attempt = MAX_SETTLE_RETRIES - m_settleRetriesRemaining;
        slewing = m_forwardState == ForwardState::SLEWING;
        targetRA = m_lastForwardedRA;
        targetDec = m_lastForwardedDec;
        handsOff = true;
    }
    else if (m_correctState == CorrectState::SLEWING || m_correctState == CorrectState::SETTLING)
    {
        attempt = MAX_SETTLE_RETRIES - m_correctSettleRetriesRemaining;
        slewing = m_correctState == CorrectState::SLEWING;
        targetRA = m_correctTargetRA;
        targetDec = m_correctTargetDec;
        handsOff = true;
    }

    double residual = m_positioningResidual;
    // A Multi-Point Alignment moves the mount from point to point: that comes before any verdict of an earlier GoTo (the screen
    // kept saying "On target" during the whole run, found 2026-11-27).
    const bool aligning = m_alignState != AlignState::IDLE && m_alignState != AlignState::DONE;
    if (aligning)
        handsOff = true;
    if (m_repositionConfirmPending)
    {
        phase = "CHECK_SCOPE"; // the open question comes before any older verdict
        residual = DriftStatusN[0].value;
    }
    else if (m_onstepAligning && !aligning)
    {
        phase = "ALIGNING"; // on the controller: the user is at work there, nothing to keep hands off
        handsOff = false;
        m_positioningResult = PositioningResult::NONE;
        m_positioningAttempts = 0;
        residual = 0.0;
    }
    else if (aligning)
    {
        phase = "ALIGNING";
        m_positioningResult = PositioningResult::NONE;
        m_positioningAttempts = 0;
        residual = 0.0;
    }
    else if (handsOff)
    {
        m_positioningAttempts = attempt;
        m_positioningResult = PositioningResult::NONE; // a new move began: the old verdict no longer applies
        phase = slewing ? (attempt == 0 ? "SLEWING" : "REFINING") : "VERIFYING";
        residual = attempt > 0 ? DriftStatusN[0].value : 0.0;
        double mountRA, mountDec;
        if (slewing && !std::isnan(targetRA) && !std::isnan(targetDec) && m_client != nullptr && m_client->getMountRADE(mountRA, mountDec))
            toGoDeg = angularSeparationArcmin(mountRA, mountDec, targetRA, targetDec) / 60.0;
    }
    else if (m_positioningResult == PositioningResult::ON_TARGET)
        phase = "ON_TARGET";
    else if (m_positioningResult == PositioningResult::GAVE_UP)
        phase = "GAVE_UP";
    else if (m_positioningResult == PositioningResult::OFF_TARGET)
        phase = "OFF_TARGET";
    else if (m_forwardState == ForwardState::HOLDING)
    {
        phase = "HOLDING";
        // After an alignment (and the like) the Bridge moves nothing until the next GoTo. If the scope is not at the Hold
        // position then, "holding" would be untrue.
        double holdRA, holdDec, mountRA, mountDec;
        if (m_waitForNextGoto && m_client != nullptr && getOriginalTargetJNow(holdRA, holdDec) && m_client->getMountRADE(mountRA, mountDec))
        {
            const double away = angularSeparationArcmin(mountRA, mountDec, holdRA, holdDec);
            if (away > DriftThresholdN[0].value)
            {
                phase = "WAITING";
                residual = away;
            }
        }
    }
    if (!handsOff)
        attempt = m_positioningAttempts; // after the move: how many refine attempts it needed

    if (handsOff && !m_positioningHandsOff)
        m_positioningStart = now;
    else if (!handsOff && m_positioningHandsOff)
        m_positioningElapsedFinal = std::max(0.0, now - m_positioningStart);
    m_positioningHandsOff = handsOff;
    const double elapsed = handsOff ? std::max(0.0, now - m_positioningStart) : m_positioningElapsedFinal;
    const double solveAge = m_lastKnownPiFinderPositionTime > 0 ? std::max(0.0, now - static_cast<double>(m_lastKnownPiFinderPositionTime)) : -1.0;

    IPState state = IPS_IDLE;
    if (m_repositionConfirmPending)
        state = IPS_ALERT;
    else if (handsOff)
        state = IPS_BUSY;
    else if (m_positioningResult == PositioningResult::GAVE_UP || m_positioningResult == PositioningResult::OFF_TARGET)
        state = IPS_ALERT;
    else if (std::strcmp(phase, "IDLE") != 0)
        state = IPS_OK;

    // Tell PiFinder (its title bar). On a change of phase, attempt or hands-off, and every few seconds while hands off so the
    // status stays fresh there (PiFinder ignores a hands-off status that is not renewed). After a failure wait a while: a
    // PiFinder without the patch or an unreachable one must not cost a timeout on every tick.
    {
        static double s_lastPost = 0.0, s_lastFailure = 0.0;
        static std::string s_lastPostedPhase;
        static int s_lastPostedAttempt = -1;
        const bool phaseChanged = s_lastPostedPhase != phase || s_lastPostedAttempt != attempt;
        const bool renew = (handsOff || m_repositionConfirmPending) && now - s_lastPost >= 3.0;
        const bool cooledDown = s_lastFailure == 0.0 || now - s_lastFailure >= 30.0;
        const bool somethingToTell = phaseChanged || renew;
        if (somethingToTell && cooledDown && std::strcmp(phase, "IDLE") != 0)
        {
            const std::string host = textOf(SettingsT[PIFINDER_HTTP_HOST]);
            const int attemptsMax = static_cast<int>(PositioningStatusN[POSITIONING_ATTEMPTS_MAX].value);
            // PiFinder's title bar has nothing to say about WAITING; to it that is the same as holding.
            const char *told = std::strcmp(phase, "WAITING") == 0 ? "HOLDING" : phase;
            const bool ok = httpPostPositioning("http://" + host + ":8080/api/bridge_positioning", told, attempt, attemptsMax, residual, toGoDeg) ||
                            (nothingOn8080() && (httpPostPositioning("http://" + host + "/api/bridge_positioning", told, attempt, attemptsMax, residual, toGoDeg) ||
                                      (piFinderHostIsRemote(host) && httpPostPositioning("http://" + host + ":8081/api/bridge_positioning", told, attempt, attemptsMax, residual, toGoDeg))));
            s_lastFailure = ok ? 0.0 : now;
            if (ok)
            {
                s_lastPost = now;
                s_lastPostedPhase = phase;
                s_lastPostedAttempt = attempt;
            }
        }
    }

    const std::string reason = std::strcmp(phase, "HOLDING") == 0 ? m_holdReason : std::string();
    const bool changed = std::strcmp(PositioningPhaseT[0].text != nullptr ? PositioningPhaseT[0].text : "", phase) != 0 ||
                         reason != (PositioningPhaseT[1].text != nullptr ? PositioningPhaseT[1].text : "") ||
                         PositioningStatusN[POSITIONING_ATTEMPT].value != attempt ||
                         std::fabs(PositioningStatusN[POSITIONING_RESIDUAL].value - residual) >= 0.05 ||
                         std::fabs(PositioningStatusN[POSITIONING_TO_GO].value - toGoDeg) >= 0.5 ||
                         std::fabs(PositioningStatusN[POSITIONING_ELAPSED].value - elapsed) >= 2.0 ||
                         std::fabs(PositioningStatusN[POSITIONING_SOLVE_AGE].value - solveAge) >= 2.0 ||
                         (PositioningStatusN[POSITIONING_HANDS_OFF].value != 0.0) != handsOff || PositioningStatusNP.s != state;
    if (!changed)
        return;
    PositioningStatusN[POSITIONING_ATTEMPT].value = attempt;
    PositioningStatusN[POSITIONING_RESIDUAL].value = residual;
    PositioningStatusN[POSITIONING_ELAPSED].value = elapsed;
    PositioningStatusN[POSITIONING_TO_GO].value = toGoDeg;
    PositioningStatusN[POSITIONING_SOLVE_AGE].value = solveAge;
    PositioningStatusN[POSITIONING_HANDS_OFF].value = handsOff ? 1.0 : 0.0;
    PositioningStatusNP.s = state;
    IDSetNumber(&PositioningStatusNP, nullptr);
    IUSaveText(&PositioningPhaseT[0], phase);
    IUSaveText(&PositioningPhaseT[1], reason.c_str());
    PositioningPhaseTP.s = state;
    IDSetText(&PositioningPhaseTP, nullptr);
}

// #659: remember when the mount last moved, whatever moved it (a slew by any client, the hand paddle, our own Sync).
// Moving = the INDI client reports a slew, or the reported position changed by more than passive sidereal drift
// (MAX_SIDEREAL_DRIFT_ARCMIN_PER_SEC, as reposition detection uses it) plus a small tolerance for readout jitter.
// Runs every tick, in every coupling mode: unlike reposition detection it must also work for Verify/Alert and Auto-correct.
void PiFinderMountBridge::updateMountMotionTracker()
{
    double ra = 0.0, dec = 0.0;
    if (m_client == nullptr || !m_client->getMountRADE(ra, dec))
        return;
    const double now = nowEpochSeconds();
    bool moving = m_client->isMountSlewing();
    if (!std::isnan(m_motionPrevRA))
    {
        const double deltaArcmin = angularSeparationArcmin(ra, dec, m_motionPrevRA, m_motionPrevDec);
        const double allowed = std::max(0.0, now - m_motionPrevEpoch) * MAX_SIDEREAL_DRIFT_ARCMIN_PER_SEC;
        if (deltaArcmin > allowed + MOUNT_MOTION_TOLERANCE_ARCMIN)
            moving = true;
    }
    m_motionPrevRA = ra;
    m_motionPrevDec = dec;
    m_motionPrevEpoch = now;
    if (moving)
        m_lastMountMotionEpoch = now;
}

bool PiFinderMountBridge::handleRepositionDetection(bool havePositions, double piRA, double piDec, double mountRA,
                                                     double mountDec, double drift)
{
    // A mount position of exactly RA 0 / Dec 0 is the INDI default of a property the mount driver has not published yet (just bound, e.g.
    // after a profile switch), never a real pointing. Taking it as "where the mount was" turned the first real position into a 5777'
    // "external move" and set the whole Goto machinery going (live, OnStep, 2026-11-26). Treated as unknown: no baseline, no decision.
    // Only a position that was actually read counts: without one there is nothing to judge here.
    if (havePositions && std::fabs(mountRA) < 1e-9 && std::fabs(mountDec) < 1e-9)
    {
        m_lastPolledMountRA = std::nan("");
        m_lastPolledMountDec = std::nan("");
        return true;
    }

    // --- A question about the position is open: nothing moves until it is answered or no longer applies. ---
    // (It used to time out after 45 s and drive the mount back - without the user ever having seen a question.)
    if (m_repositionConfirmPending)
    {
        double targetRA = 0.0, targetDec = 0.0;
        if (m_client->hasPiFinderTargetPending() && m_client->getPiFinderTargetRADE(targetRA, targetDec) &&
            consumeGenuinePiFinderTargetPending(targetRA, targetDec))
        {
            m_forwardAwaitingSync = true; // handleGotoForward() forwards it
            withdrawRepositionQuestion("a new push-to on PiFinder");
            return false;
        }
        if (!havePositions)
            return true;
        if (!std::isnan(m_lastPolledMountRA) &&
            angularSeparationArcmin(mountRA, mountDec, m_lastPolledMountRA, m_lastPolledMountDec) > DriftThresholdN[0].value)
            withdrawRepositionQuestion("the mount is being moved"); // falls through: handled as a movement
        else if (drift <= DriftThresholdN[0].value &&
                 isPiFinderSolveFresh(SolveFreshnessMaxAgeN[0].value, textOf(SettingsT[PIFINDER_HTTP_HOST])))
        {
            withdrawRepositionQuestion("mount and PiFinder agree again");
            m_lastConfirmedGoodTime = time(nullptr);
            return false;
        }
        else
            return true;
    }

    if (!havePositions)
        return false;

    // --- Fall 2: mount moved without either of our own state machines having commanded it. ---
    // A whole Multi-Point Alignment run (SLEWING through SETTLING, one point after another) is just
    // as much "commanded by us" as ForwardState/CorrectState::SLEWING - found live (2026-09-07, #309):
    // without this, an alignment run with Coupling=Goto-Forward active had its own GoTos misclassified
    // as external repositions, adopted as a "confirmed" new held target, and followed by a spurious
    // extra GoTo cycle after each point. Deliberately checking "anything other than IDLE/DONE" rather
    // than mirroring ForwardState/CorrectState's SLEWING-only check: handleMultiPointAlignment() runs
    // BEFORE this function each tick (unlike handleGotoForward()/handleAutoCorrectGoto(), which run
    // after), so on the exact tick a point's slew completes, m_alignState has already flipped to
    // SETTLING by the time weCommandedIt is evaluated here - a SLEWING-only check would still miss
    // precisely the arrival tick where the misclassification actually happens. Alignment's own
    // SETTLING already owns verifying arrival and syncing; reposition detection has nothing useful to
    // add for either of its states.
    //
    // Recent-command time window (2026-09-26): the SLEWING/alignment-state
    // checks above still miss one case - handleGotoForward()'s own #227 fix
    // Syncs the mount to PiFinder's position BEFORE computing/sending the
    // actual Goto (see its own comment), and a Sync is atomic, not a slew -
    // it can move the mount's reported position in a single tick with no
    // SLEWING state ever observed in between. Live-caught on the Pi5 (real
    // PiFinder against Telescope Simulator, Goto-Forward coupling):
    // REPOSITION_CONFIRM re-triggered many times per second, each of Mount
    // Bridge's own corrections apparently misread as an external reposition.
    // secondsSinceLastMountCommand() is already tracked for the CORRECTION_AGE
    // display but was never consulted here - a mount move within a couple of
    // ticks of a command we ourselves just sent is ours, whether or not a
    // state-machine flag happened to still say SLEWING at this exact instant.
    static constexpr double RECENT_SELF_COMMAND_WINDOW_SEC = 4.0; // ~2 ticks at the 2s polling period
    const bool weCommandedIt = m_forwardState == ForwardState::SLEWING || m_correctState == CorrectState::SLEWING ||
                                (m_alignState != AlignState::IDLE && m_alignState != AlignState::DONE) ||
                                m_client->secondsSinceLastMountCommand() < RECENT_SELF_COMMAND_WINDOW_SEC;

    // Onset/still-moving detection: compare the mount's own position against
    // the last tick's, rather than watching isMountSlewing() (see
    // m_lastPolledMountRA's own comment in the header - a real external move
    // can complete without ever reporting IPS_BUSY at all). Skipped while we
    // commanded the current motion ourselves (that's a real, large, expected
    // delta - not Fall 2) - but, unlike before, NOT skipped just because
    // m_externalSlewInProgress is already true, so a still-moving mount can
    // be recognized as such throughout the whole settle window, not just at
    // its very first tick.
    if (!std::isnan(m_lastPolledMountRA) && !weCommandedIt)
    {
        const double mountDeltaArcmin =
            angularSeparationArcmin(mountRA, mountDec, m_lastPolledMountRA, m_lastPolledMountDec);
        const double elapsedSec = std::max(0.0, static_cast<double>(time(nullptr) - m_lastPolledMountTime));
        const double maxPlausiblePassiveDrift = elapsedSec * MAX_SIDEREAL_DRIFT_ARCMIN_PER_SEC;

        if (mountDeltaArcmin > maxPlausiblePassiveDrift)
        {
            if (!m_externalSlewInProgress)
            {
                LOGF_INFO("Mount moved %.1f arcmin since the last check (~%.0fs ago, more than the %.1f' passive sky "
                          "motion could plausibly produce) without a command from Mount Bridge itself - external "
                          "control detected (hand-paddle, SkySafari, the OnStep app, or a mount-side GoTo). Will "
                          "adopt the new position once settled and confirmed by a fresh PiFinder solve.",
                          mountDeltaArcmin, elapsedSec, maxPlausiblePassiveDrift);
                m_externalSlewInProgress = true;
                m_externalMoveWasSync = m_client->secondsSinceForeignMountSync() < FOREIGN_SYNC_WINDOW_SEC;
                setPositioningResult(PositioningResult::NONE, 0.0); // "On target" was about the position before this movement
            }
            else
            {
                m_externalMoveWasSync = false; // still moving: a real movement
                // Found live (2026-09-07): a fixed SETTLE_TICKS countdown
                // alone doesn't verify the mount actually STOPPED - it just
                // waits N ticks and then trusts it's done. Any slew slower
                // than SETTLE_TICKS * the polling period (true for most real
                // GoTos of any real distance) let this adopt an intermediate,
                // still-in-flight position as if it were final, once per
                // settle window, repeatedly - each one visible externally
                // once notifyPiFinderOfReposition() started pushing it to
                // PiFinder (see docs/concepts/mount_bridge_reposition_notifies_pifinder.md).
                // Restarting the countdown here instead means it only
                // reaches zero after SETTLE_TICKS CONSECUTIVE ticks with no
                // further motion - a real "has it actually stopped" check,
                // not just elapsed time.
                LOGF_DEBUG("Mount still moving mid-slew (%.1f arcmin since last check) - resetting the settle wait.",
                           mountDeltaArcmin);
            }
            m_externalSettleTicksRemaining = SETTLE_TICKS;
        }
    }
    m_lastPolledMountRA = mountRA;
    m_lastPolledMountDec = mountDec;
    m_lastPolledMountTime = time(nullptr);

    if (m_externalSlewInProgress)
    {
        if (m_externalSettleTicksRemaining > 0)
        {
            --m_externalSettleTicksRemaining;
            return true; // give the mount a few ticks to physically finish settling - isMountSlewing() can't be trusted to tell us (see above)
        }
        if (!isPiFinderSolveFresh(SolveFreshnessMaxAgeN[0].value, textOf(SettingsT[PIFINDER_HTTP_HOST])))
            return true; // finished moving, but waiting for a fresh solve to confirm before trusting it (#79)
        if (m_lastPiSolveEpoch < m_lastMountMotionEpoch + MOUNT_STOP_SOLVE_MARGIN_SEC)
            return true; // that frame may have been exposed while the mount was still moving (#659)

        m_externalSlewInProgress = false;
        double adoptedAltitude = 90.0;
        if (!isAboveHorizon(piRA, piDec, adoptedAltitude))
        {
            // Nothing below the horizon can be what the user wants to look at: a wrong mount model or a bad position (found
            // 2026-11-27: such a position became the Push-To and stayed).
            LOGF_WARN("Position after the external move is %.1f deg below the horizon (RA %.4fh, DEC %.4f deg) - not taken as the Push-To.",
                      -adoptedAltitude, piRA, piDec);
            return true;
        }
        m_lastForwardedRA = piRA;
        m_lastForwardedDec = piDec;
        m_correctTargetRA = piRA;
        m_correctTargetDec = piDec;
        // The Bridge holds the new position from now on, but it is no chosen target: the Push-To stays what was chosen before,
        // so the three Push-To buttons still lead back to it (Axel 2026-12-03). A GoTo from a hand controller or an app the Bridge
        // sees arrives through followMountGoto() and does set the Push-To.
        setOriginalTarget(piRA, piDec, false);
        notifyPiFinderOfReposition(piRA, piDec);
        m_lastConfirmedGoodTime = time(nullptr);
        m_forwardState = ForwardState::HOLDING;
        m_correctState = CorrectState::IDLE;
        setTargetSource(TARGET_SOURCE_MOUNT);
        LOGF_INFO("External reposition confirmed by a fresh PiFinder solve (RA %.4fh, DEC %.4f deg) - held from now on; the "
                  "Push-To stays the target chosen before.",
                  piRA, piDec);
        // Nobody asked for coordinates here (hand move, direction buttons, a stop): what is off is the mount's own report. It
        // is set to where PiFinder sees the scope, at once. Without this the next tick read that very difference as a bumped
        // scope and asked the 45 s question (found live 2026-11-27). Another client's Sync is no movement and not undone here.
        if (!m_externalMoveWasSync && drift > DriftThresholdN[0].value && ownAlignment())
        {
            m_repositionBaselineTrusted = false;
            LOGF_INFO("Mount and PiFinder differ by %.1f arcmin after the movement - not synced: the mount has its own alignment "
                      "(\"Sync mount from PiFinder\" does it on request).", drift);
        }
        else if (!m_externalMoveWasSync && drift > DriftThresholdN[0].value)
        {
            if (drift <= MaxSyncDriftN[0].value && sendMountCoordsSafe(piRA, piDec, "SYNC"))
            {
                m_lastPolledMountRA = piRA;
                m_lastPolledMountDec = piDec;
                m_lastPolledMountTime = time(nullptr);
                LOGF_INFO("Mount and PiFinder differed by %.1f arcmin after the movement - mount synced to PiFinder.", drift);
            }
            else
            {
                m_repositionBaselineTrusted = false; // no question either: HOLDING reports it and leaves the mount alone
                LOGF_WARN("Mount and PiFinder differ by %.1f arcmin after the movement - not synced (limit %.1f arcmin, or "
                          "the Sync was refused).",
                          drift, MaxSyncDriftN[0].value);
            }
        }
        return true;
    }

    // Our own correction is already mid-flight (SLEWING/SETTLING) - let
    // handleGotoForward()/handleAutoCorrectGoto() manage it uninterrupted,
    // don't reclassify a transitional position as anything.
    //
    // weCommandedIt above only covers SLEWING (and our own alignment/recent-command cases). SETTLING - the arrival
    // verification that follows a slew, which owns the Sync + re-Goto refine of the landing error - was missing here
    // although this comment always said it was covered: found live 2026-11-26 in the sky simulation (landing error 7-11'),
    // Fall 4 read the ordinary landing error as a disturbance (drift above what passive sky motion allows since the last
    // confirmed-good moment), took over for the 45 s confirmation window and the verification never ran; the refine then only
    // happened as a "revert to the held target" after the timeout. Only this Fall-3/4 classification is gated, Fall 2
    // (the mount moving without our command) is unchanged. SETTLING is bounded (freshness wait + retry budget), after it
    // the state is HOLDING and this classification applies again.
    if (weCommandedIt || m_forwardState == ForwardState::SETTLING || m_correctState == CorrectState::SETTLING)
        return false;
    if (m_waitForNextGoto)
        return false; // the question ends in a movement back to the old target

    // --- Fall 3 vs Fall 4: no command signal seen, but PiFinder-vs-mount disagree past Threshold. ---
    // Never trust this drift number off a stale solve - same freshness gate
    // every other drift-consuming code path in this file already has
    // (SETTLING, HOLDING's own correction, CorrectState::SETTLING). Found
    // live (2026-08-08, #186 testing): right after Fall 1 forwards a
    // legitimate PushTo and the mount arrives, PiFinder's own reported
    // position hasn't necessarily been reconfirmed by a fresh solve yet -
    // without this gate, that transient (but real) mismatch got
    // misclassified as an implausible Fall-4 jump instead of just waiting
    // for the next solve like every other arrival-verification path does.
    if (!isPiFinderSolveFresh(SolveFreshnessMaxAgeN[0].value, textOf(SettingsT[PIFINDER_HTTP_HOST])))
        return false;

    if (drift <= DriftThresholdN[0].value)
    {
        m_lastConfirmedGoodTime = time(nullptr); // currently agreeing - this moment is confirmed-good
        m_repositionBaselineTrusted = true;
        return false;
    }

    if (!m_repositionBaselineTrusted)
    {
        // Haven't observed a genuine confirmed-good moment since the last
        // reset (restart/mode-switch) yet - any pre-existing drift here
        // could simply be a backlog from being offline, not a sudden
        // implausible jump. Defer entirely to the existing HOLDING/Auto-
        // correct logic (still backstopped by MaxSyncDriftNP) until a real
        // baseline has actually been established.
        //
        // Found live (2026-08-27): this silently returning false leaves a
        // large drift just sitting there - DriftStatusNP goes IPS_ALERT
        // (computed unconditionally above, in TimerHit), but nothing ever
        // explains *why* no automatic action is happening or what to do
        // about it. Deliberately not auto-correcting here (a large,
        // unbaselined drift is exactly the case Fall 4/MaxSyncDriftNP exist
        // to NOT act on blindly - see their own comments) - just make the
        // situation legible instead. Rate-limited to once per
        // REPEAT_WARNING_SEC so this doesn't spam every tick
        // while the condition persists.
        const long now = time(nullptr);
        if (now - m_lastUntrustedBaselineWarnTime >= REPEAT_WARNING_SEC)
        {
            m_lastUntrustedBaselineWarnTime = now;
            LOGF_WARN("PiFinder and mount disagree by %.1f arcmin, but no confirmed-good baseline has been "
                      "observed since the last restart/mode-switch - not auto-correcting a possibly-stale "
                      "backlog. Toggle this Coupling mode off and on to force an immediate re-sync from "
                      "PiFinder's current position, or send a fresh Goto/push-to.",
                      drift);
        }
        return false;
    }

    const double elapsedSec = static_cast<double>(time(nullptr) - m_lastConfirmedGoodTime);
    const double maxPlausibleDrift = elapsedSec * MAX_SIDEREAL_DRIFT_ARCMIN_PER_SEC;

    if (drift <= maxPlausibleDrift)
        return false; // Fall 3: physically plausible passive drift - let the existing HOLDING/Auto-correct logic handle it as before

    // Fall 4: exceeds what passive sky motion could produce in the elapsed
    // time - ask rather than guess (see docs/concepts/mount_bridge_reposition_detection.md UC4).
    m_repositionConfirmPending = true;
    RepositionConfirmSP.s = IPS_BUSY;
    IDSetSwitch(&RepositionConfirmSP, nullptr);
    LOGF_WARN("Mount and PiFinder suddenly differ by %.1f arcmin (the sky alone could do %.1f' in %.0fs) although the mount "
              "reported no movement - clutch open, scope bumped? Nothing moves until REPOSITION_CONFIRM is answered (the "
              "Control Center shows it), a new GoTo is given, or they agree again.",
              drift, maxPlausibleDrift, elapsedSec);
    return true;
}

// #313 - a confirmed solve-based PiFinder Align (the finder-to-scope optical
// calibration the user triggers from PiFinder's own on-device menu) means
// PiFinder's solved position now accurately reflects where the telescope is
// truly pointed - but the telescope has NOT moved, only PiFinder's own
// calibration improved. The correct mount reaction is a plain Sync, and it
// is cross-cutting: a stale mount self-belief silently corrupts every
// Coupling mode's own piRA-vs-mountRA drift math, so this belongs above the
// mode dispatch, not as a mode-specific behaviour or a fifth mode. See
// docs/concepts/mount_bridge_sync_on_pifinder_align.md.
//
// Runs unconditionally from TimerHit() (like handleMultiPointAlignment()),
// returns immediately when there is nothing to do.
void PiFinderMountBridge::handlePiFinderAlignSync()
{
    // Off is the ONLY Coupling mode excluded here (explicitly decoupled -
    // stay completely passive, same as everywhere else). Verify/Alert DOES
    // Sync on an Align (owner decision, 2026-09-08): the trigger is a
    // deliberate user calibration, not automation reacting to poll noise,
    // and a Sync corrects exactly the mount self-knowledge that mode's own
    // drift alerts depend on being accurate - but it is surfaced as a
    // visible INFO line there, matching that mode's "tell me, don't act
    // silently" character.
    if (BridgeModeS[MODE_OFF].s == ISS_ON || m_onstepAligning) // OnStep would count the Sync as an alignment star
        return;

    double alignTime = 0.0, alignRA = 0.0, alignDec = 0.0;
    const std::string piFinderHost = textOf(SettingsT[PIFINDER_HTTP_HOST]);
    const bool haveAlign =
        httpGetPiFinderAlignEvent("http://" + piFinderHost + ":8080/api/status", alignTime, alignRA, alignDec) ||
        (nothingOn8080() && (httpGetPiFinderAlignEvent("http://" + piFinderHost + "/api/status", alignTime, alignRA, alignDec) ||
                                      (piFinderHostIsRemote(piFinderHost) && httpGetPiFinderAlignEvent("http://" + piFinderHost + ":8081/api/status", alignTime, alignRA, alignDec))));
    if (!haveAlign)
        return;

    // Dedup on the timestamp, mirroring the "track what we last acted on"
    // pattern used throughout this file (m_lastForwardedRA/Dec etc.).
    if (!std::isnan(m_lastAlignSyncTime) && alignTime <= m_lastAlignSyncTime)
        return;

    // First sighting this connection: adopt silently so a pre-existing Align
    // from an earlier PiFinder session doesn't fire a Sync on every reconnect.
    if (std::isnan(m_lastAlignSyncTime))
    {
        m_lastAlignSyncTime = alignTime;
        return;
    }

    if (mountResting() || ownAlignment())
    {
        LOG_INFO(mountResting() ? "PiFinder Align seen - the parked mount is not synced."
                                : "PiFinder Align seen - not synced: the mount has its own alignment (\"Sync mount from PiFinder\" "
                                  "does it on request).");
        m_lastAlignSyncTime = alignTime;
        m_alignSyncPendingSince = 0;
        return;
    }

    // From here a genuinely new Align is pending. Track when we first saw it
    // so a persistently un-actionable one (mount stuck slewing, Sync keeps
    // failing) doesn't retry forever - give up with a warning after a bound.
    if (m_alignSyncPendingSince == 0)
        m_alignSyncPendingSince = static_cast<long>(time(nullptr));
    const bool giveUp =
        static_cast<long>(time(nullptr)) - m_alignSyncPendingSince > ALIGN_SYNC_RETRY_MAX_SEC;

    // Don't Sync mid-slew: a SYNC during motion is rejected or unsafe on many
    // mounts, and if the user Aligned then immediately slewed, the in-flight
    // GoTo establishes position anyway. Retry next tick (do NOT advance
    // m_lastAlignSyncTime) unless we've hit the give-up bound.
    if (m_client->isMountSlewing() && !giveUp)
    {
        LOG_DEBUG("PiFinder Align seen, but the mount is slewing - will retry next tick.");
        return;
    }

    // Don't interfere with the bridge's own Multi-Point Alignment run - it
    // manages its own per-point syncs, and an extra one mid-sequence could
    // inject a stray point into the mount's alignment model.
    if (m_alignState != AlignState::IDLE && m_alignState != AlignState::DONE && !giveUp)
    {
        LOG_DEBUG("PiFinder Align seen, but a Multi-Point Alignment run is active - deferring.");
        return;
    }

    if (giveUp)
    {
        LOGF_WARN("PiFinder Align was confirmed ~%lds ago but the mount could not be Synced (still "
                  "slewing, a Multi-Point Alignment run outlasted the wait, or the Sync kept failing) "
                  "- giving up on this one. Re-run the Align, or Sync manually.",
                  static_cast<long>(time(nullptr)) - m_alignSyncPendingSince);
        m_lastAlignSyncTime = alignTime;
        m_alignSyncPendingSince = 0;
        return;
    }

    // Sync to what the user asserted - the position they centred in the
    // eyepiece (httpGetPiFinderAlignEvent() already converted it to
    // hours/JNow) - not PiFinder's subsequent solved position: no dependence
    // on a fresh /api/status solve still being available now (a cloud right
    // after the Align), no sidereal drift across the poll gap.
    if (sendMountCoordsSafe(alignRA, alignDec, "SYNC"))
    {
        m_lastAlignSyncTime = alignTime;
        m_alignSyncPendingSince = 0;
        if (BridgeModeS[MODE_VERIFY_ALERT].s == ISS_ON)
            LOGF_INFO("PiFinder Align confirmed - Synced mount to %.5f / %.5f. (Verify/Alert normally "
                      "never writes the mount; a deliberate Align is the one exception.)",
                      alignRA, alignDec);
        else
            LOGF_INFO("PiFinder Align confirmed - Synced mount to %.5f / %.5f.", alignRA, alignDec);
    }
    else
    {
        LOG_ERROR("PiFinder Align confirmed, but sending SYNC to the mount failed - will retry next tick.");
    }
}

void PiFinderMountBridge::TimerHit()
{
    if (!isConnected())
        return;

    syncMountTypeToPiFinder();
    syncOrientationStatus();
    autoArmShadowSyncIfDevicePresent();
    handleShadowSync();

    publishBinding();

    if (!m_client->isReady())
    {
        // #159: cold-start race - a watched device/property that hadn't
        // registered with indiserver yet when Connect() first ran could
        // otherwise sit "not ready" forever, indistinguishable from a real
        // functional bug (isReady() gates most of the driver's own
        // behavior, and nothing here previously explained why).
        if (m_client->retryMissingPropertiesIfNeeded())
            LOG_INFO("PiFinder/mount device properties not all available yet - retrying subscription.");
        else if (m_client->bindingGaveUp() && !m_bindingGiveUpLogged)
        {
            LOG_ERROR("PiFinder/mount device properties never became available - check Active "
                      "devices names match running drivers, or that both are actually connected. "
                      "Reconnect once confirmed.");
            m_bindingGiveUpLogged = true;
        }
        SetTimer(getCurrentPollingPeriod());
        return;
    }
    m_bindingGiveUpLogged = false;

    publishOwnAlignment();
    handleOnStepController();
    handleParkAndHome();

    // #227 follow-up (2026-08-19): before trusting/using the mount's
    // position for anything, unconditionally Sync it once from PiFinder's
    // position - whatever the mount reports right after Connect() (leftover
    // from before this session, or a hardware default) is not assumed
    // accurate. Only for the modes actually allowed to move/Sync the mount;
    // Verify-Alert and Off must stay passive. Retries every tick (no fresh
    // solve yet just means try again next tick) until it succeeds once.
    //
    // Refined (2026-09-11, direct feedback): "unconditionally" used to mean
    // literally every Connect(), including a Bridge-only restart where the
    // mount driver itself never disconnected and its position was perfectly
    // good the whole time - see m_didInitialSync's own header comment for
    // the live incident this caused (a manually-injected test position
    // silently overwrote a real, good mount position after an unrelated
    // Bridge self-heal restart). Checked against LastKnownMountPosNP first -
    // durable across a Bridge restart, unlike m_didInitialSync itself: if
    // the mount's current position still matches what was last known-good
    // before this (re)start, the mount driver is the actual ground truth
    // and never lost track, so trust it instead of blindly overwriting it
    // from PiFinder's current position.
    if (!m_didInitialSync && !m_onstepAligning &&
        (BridgeModeS[MODE_AUTO_CORRECT].s == ISS_ON || BridgeModeS[MODE_GOTO_FORWARD].s == ISS_ON))
    {
        double mountRA, mountDec;
        if (mountResting() || ownAlignment())
        {
            LOG_INFO(mountResting() ? "The mount is parked or at home - not synced to PiFinder on start."
                                    : "The mount has its own alignment - not synced to PiFinder on start.");
            m_didInitialSync = true;
        }
        const bool haveSavedBaseline = LastKnownMountPosN[LAST_KNOWN_MOUNT_RA].value != 0.0 ||
                                        LastKnownMountPosN[LAST_KNOWN_MOUNT_DE].value != 0.0;
        if (m_didInitialSync)
        {
        }
        else if (haveSavedBaseline && m_client->getMountRADE(mountRA, mountDec) &&
            angularSeparationArcmin(mountRA, mountDec, LastKnownMountPosN[LAST_KNOWN_MOUNT_RA].value,
                                     LastKnownMountPosN[LAST_KNOWN_MOUNT_DE].value) < MOUNT_UNCHANGED_THRESHOLD_ARCMIN)
        {
            LOG_INFO("Mount position unchanged since before this (re)start - the mount driver itself never "
                      "lost track, trusting it instead of blindly re-Syncing from PiFinder's current position.");
            m_didInitialSync = true;
        }
        else if (syncMountToPiFinderPosition())
        {
            m_didInitialSync = true;
        }
    }

    // Keep LastKnownMountPosNP fresh as an ordinary, mode-independent
    // baseline (same "always-on, Coupling-mode-independent" philosophy as
    // DriftStatusNP below) - written to disk only when the mount actually
    // moved enough to matter, not every tick. Deliberately runs AFTER the
    // bootstrap check above, so a restart always compares against the
    // PRE-restart baseline first, before this overwrites it with the
    // (possibly just-changed) live position for the *next* restart.
    {
        double mountRA, mountDec;
        if (m_client->getMountRADE(mountRA, mountDec) &&
            angularSeparationArcmin(mountRA, mountDec, LastKnownMountPosN[LAST_KNOWN_MOUNT_RA].value,
                                     LastKnownMountPosN[LAST_KNOWN_MOUNT_DE].value) > MOUNT_UNCHANGED_THRESHOLD_ARCMIN)
        {
            LastKnownMountPosN[LAST_KNOWN_MOUNT_RA].value = mountRA;
            LastKnownMountPosN[LAST_KNOWN_MOUNT_DE].value = mountDec;
            LastKnownMountPosNP.s = IPS_OK;
            IDSetNumber(&LastKnownMountPosNP, nullptr);
            saveConfig(true, LastKnownMountPosNP.name);
        }
    }

    // #191 PoC - independent of Coupling mode entirely (a one-shot action,
    // not a standing coupling mode - see the concept doc's own "Abgrenzung
    // zu bestehenden Coupling-Modi"), so it ticks unconditionally here
    // rather than through the BridgeModeSP dispatch below. Own state
    // machine, no-ops immediately when IDLE/DONE.
    handleMultiPointAlignment();

    // #313 - Sync the mount on a confirmed PiFinder Align, independent of
    // Coupling mode (Off excluded). Cross-cutting, above the mode dispatch -
    // see the function's own header comment.
    //
    // #372, docs/concepts/mount_bridge_external_hold.md §2.2: gated behind
    // EXTERNAL_HOLD - this is exactly the gap a Control-Center-only
    // Coupling-mode override (the version of this feature that shipped
    // before the driver-side property existed) could not close on its own,
    // since handlePiFinderAlignSync() fires in every Coupling mode except
    // MODE_OFF, MODE_VERIFY_ALERT included.
    if (ExternalHoldS[EXTERNAL_HOLD_ON].s != ISS_ON)
        handlePiFinderAlignSync();

    // Drift is computed and published whenever the bridge is ready
    // (PiFinder solving, mount connected), regardless of Coupling mode -
    // including Off. Found live (2026-08-05): the GUI's drift readout froze
    // at its startup default while Coupling was Off, which looked like a
    // broken readout rather than the intended "nothing is being watched"
    // state - Verify/Alert's compute-and-report behavior is really the
    // mode-independent baseline every other mode builds on, not a feature
    // exclusive to that one preset. Coupling mode still gates the *action*
    // (warn log, correction, forwarding) - Off stays inert there, just not
    // blind.
    // 2026-09-01, docs/concepts/mount_bridge_reposition_detection.md §9: piRA/piDec must come from
    // the same HTTP-backed, freshness-checked source every other consequential read in this file
    // already uses (httpGetPiFinderFreshCamPosition()), not the separate, laggier INDI mirror
    // (getPiFinderRADE(), via "PiFinder LX200") - the two could silently disagree by double-digit
    // arcminutes whenever PiFinder's real position was actively changing, which this driver's own
    // top-level drift readout (the value everything else reacts to) was still exposed to.
    // NaN, not left unset: with no fresh PiFinder solve the && below never asks the mount, and whatever the stack held went on to
    // handleRepositionDetection() - a 0/0 there claimed every tick, so Goto-Forward never ran at all; anything else let it run
    // (found 2026-11-30, test_tools/bridge_origin_target_warning_test.py: the same build gave 0 or 24 RA0/Dec0 warnings).
    double piRA = std::nan(""), piDec = std::nan(""), mountRA = std::nan(""), mountDec = std::nan("");
    updateMountMotionTracker();
    if (!ownGotoRunning())
        m_ownGotoEpoch = 0.0; // arrived: a later movement is not this GoTo any more
    double piSolveEpoch = 0.0; // exposure end of the frame piRA/piDec came from (#659)
    const bool havePiFinderPosition = fetchFreshPiFinderPosition(SolveFreshnessMaxAgeN[0].value, textOf(SettingsT[PIFINDER_HTTP_HOST]), piRA, piDec, &piSolveEpoch);
    const bool havePositions = havePiFinderPosition && m_client->getMountRADE(mountRA, mountDec);
    if (havePiFinderPosition)
        m_lastPiSolveEpoch = piSolveEpoch;
    // Remember the last genuinely fresh PiFinder position (no extra HTTP call -
    // this is the same fetch every other consequential read this tick already
    // uses) so PIFINDER_HORIZON_STATUS below can fall back to "last known, N
    // seconds old" instead of freezing when the current tick has none - see
    // m_lastKnownPiFinderRA's own header comment. Never read by anything that
    // actually moves the mount.
    if (havePiFinderPosition)
    {
        m_lastKnownPiFinderRA = piRA;
        m_lastKnownPiFinderDec = piDec;
        m_lastKnownPiFinderPositionTime = time(nullptr);
    }
    double drift = 0.0;
    bool exceeded = false;
    if (havePositions)
    {
        drift = angularSeparationArcmin(piRA, piDec, mountRA, mountDec);
        DriftStatusN[0].value = drift;
        const double threshold = DriftThresholdN[0].value;
        exceeded = drift > threshold;
        DriftStatusNP.s = exceeded ? IPS_ALERT : IPS_OK;

        // See OriginalTargetNP's own header comment - this is the "did we
        // hold what the user actually asked for" metric, separate from
        // DriftStatusNP above ("does the mount currently agree with
        // PiFinder"). Re-precess the fixed J2000 original target to
        // CURRENT JNow every tick before comparing - JNow itself keeps
        // changing with time, so comparing a stale JNow snapshot against a
        // fresh one would show spurious drift that's really just
        // precession, not a real change in pointing.
        double originalTargetJNowRA, originalTargetJNowDec;
        if (getOriginalTargetJNow(originalTargetJNowRA, originalTargetJNowDec))
        {
            const double originalTargetDrift = angularSeparationArcmin(piRA, piDec, originalTargetJNowRA, originalTargetJNowDec);
            OriginalTargetDriftN[0].value = originalTargetDrift;
            const bool originalTargetExceeded = originalTargetDrift > threshold;
            OriginalTargetDriftNP.s = originalTargetExceeded ? IPS_ALERT : IPS_OK;
            IDSetNumber(&OriginalTargetDriftNP, nullptr);

            // Diagnostic only (see the header comment for why this doesn't
            // self-correct) - rate-limited the same way MaxSyncDriftNP's own
            // warning is, so a sustained wander doesn't spam the log every
            // tick without adding new information.
            // Not worth saying while the mount is meant to be elsewhere: during a GoTo and its verification, during a
            // Multi-Point Alignment, and while the Bridge waits for the next GoTo.
            const bool awayOnPurpose = m_waitForNextGoto || m_client->isMountSlewing() ||
                                       m_forwardState == ForwardState::SLEWING || m_forwardState == ForwardState::SETTLING ||
                                       (m_alignState != AlignState::IDLE && m_alignState != AlignState::DONE);
            if (originalTargetExceeded && !awayOnPurpose)
            {
                const long now = time(nullptr);
                if (now - m_lastOriginalTargetDriftWarnTime >= REPEAT_WARNING_SEC)
                {
                    m_lastOriginalTargetDriftWarnTime = now;
                    LOGF_WARN("PiFinder has drifted %.1f arcmin from the Push-To (threshold %.1f) - "
                              "mount and PiFinder still agree with each other, but both have wandered from what "
                              "was actually requested. Send a fresh Goto/push-to to re-anchor.",
                              originalTargetDrift, threshold);
                }
            }
        }
    }

    // Published every tick alongside drift, same reasoning as DriftStatusNP
    // just above - both describe the current moment, not just mode-specific
    // events. Left at its large initial default (never published as
    // "fresh") until the first real TargetSourceSP change this run.
    if (m_lastTargetSourceChangeTime > 0)
    {
        TargetSourceAgeN[0].value =
            static_cast<double>(static_cast<long>(time(nullptr)) - m_lastTargetSourceChangeTime);
        IDSetNumber(&TargetSourceAgeNP, nullptr);
    }

    // Reposition Detection (#178) only applies to the two "held target"
    // Goto-based modes (Goto-Forward, Auto-correct's Goto action) - it
    // needs a held-target concept to adopt into, which Verify/Alert (never
    // touches the mount) and Auto-correct's plain Sync action (no target,
    // just continuous re-sync) don't have. See
    // docs/concepts/mount_bridge_reposition_detection.md.
    // Was emergency-disabled live (2026-08-08) after a false-positive
    // Fall-4 loop (see git history) - re-enabled after two fixes: reverts
    // now route through the normal SLEWING state instead of declaring
    // success immediately (so convergence is actually verified), and the
    // rate-based classification only activates after a genuine
    // confirmed-good baseline, not immediately after every restart.
    // #372, docs/concepts/mount_bridge_external_hold.md §2.2: a dither must
    // not be read as an external reposition while held - excluded here
    // rather than inside handleRepositionDetection() itself, same "gate at
    // the call site, not inside the handler" shape as handlePiFinderAlignSync()
    // above.
    // Before reposition detection: a movement that belongs to a GoTo another client sent is no "movement without a command".
    handleMountClientEvents();

    const bool repositionDetectionApplies =
        ExternalHoldS[EXTERNAL_HOLD_ON].s != ISS_ON && !m_onstepAligning && !mountResting() &&
        (BridgeModeS[MODE_GOTO_FORWARD].s == ISS_ON ||
         (BridgeModeS[MODE_AUTO_CORRECT].s == ISS_ON && CorrectionActionS[ACTION_GOTO].s == ISS_ON));
    const bool repositionHandledThisTick =
        repositionDetectionApplies && handleRepositionDetection(havePositions, piRA, piDec, mountRA, mountDec, drift);
    m_holdReason.clear(); // said again below by whatever keeps the Bridge from correcting this time

    if (repositionHandledThisTick)
    {
        // Fully handled above (external slew in progress/just adopted, or
        // a Fall-4 confirmation pending/just resolved) - skip the normal
        // per-mode logic so it can't act on the same drift a moment ago.
    }
    else if (ExternalHoldS[EXTERNAL_HOLD_ON].s == ISS_ON)
    {
        // #372 §2.2: stay fully passive regardless of the selected Coupling
        // mode - same logging-only behavior as Verify/Alert, no Sync/Goto of
        // any kind while held. Positioned before the MODE_GOTO_FORWARD check
        // below so handleGotoForward() never runs at all while held - a
        // simplification versus the concept's own table, which wanted
        // Goto-Forward's held-target *tracking* to keep running even though
        // the actual forward is skipped; splitting that out of
        // handleGotoForward() itself was judged not worth the added
        // complexity for v1 (a released Goto-Forward re-baselines against
        // PiFinder's current target quickly regardless).
        m_holdReason = std::string("Paused (") + (ExternalHoldReasonT[0].text != nullptr ? ExternalHoldReasonT[0].text : "hold") +
                       "): the Bridge leaves the mount alone";
        if (havePositions && exceeded)
            LOGF_WARN("PiFinder and mount disagree by %.1f arcmin (threshold %.1f) - not acting (external hold: %s).",
                      drift, DriftThresholdN[0].value, ExternalHoldReasonT[0].text);
    }
    else if (m_onstepAligning || (m_alignState != AlignState::IDLE && m_alignState != AlignState::DONE))
    {
        // An alignment on the OnStep controller or a Multi-Point Alignment owns the mount. Without this branch the holding
        // check could slew back to the Push-To in the middle of the run, whenever a star was close enough to it.
        keepPiFinderAwake(); // a run needs fresh solves: a sleeping PiFinder takes a picture only every ~30 s
    }
    else if (BridgeModeS[MODE_GOTO_FORWARD].s == ISS_ON)
    {
        handleGotoForward();
    }
    else if (!havePositions)
    {
        // Nothing more to do this tick - PiFinder/mount coordinates aren't
        // available yet, same as before this changed to compute drift
        // unconditionally.
    }
    else if (BridgeModeS[MODE_VERIFY_ALERT].s == ISS_ON)
    {
        if (exceeded)
            LOGF_WARN("PiFinder and mount disagree by %.1f arcmin (threshold %.1f).", drift, DriftThresholdN[0].value);
    }
    else if (BridgeModeS[MODE_AUTO_CORRECT].s == ISS_ON && m_correctState == CorrectState::IDLE &&
             (mountResting() || ownAlignment()))
    {
        m_holdReason = mountResting() ? "The mount is parked or at home: the Bridge leaves it alone"
                                      : "The mount has its own alignment: not corrected on its own";
        if (exceeded)
            DriftStatusNP.s = IPS_ALERT;
    }
    else if (BridgeModeS[MODE_AUTO_CORRECT].s == ISS_ON)
    {
        if (CorrectionActionS[ACTION_GOTO].s == ISS_ON)
        {
            // Goto/Track correction: needs arrival-verify-and-refine, not a
            // one-shot fire-and-forget - see handleAutoCorrectGoto()'s
            // header comment for why (#170).
            if (!m_waitForNextGoto)
                handleAutoCorrectGoto(exceeded, piRA, piDec, drift, DriftThresholdN[0].value);
        }
        else if (exceeded && piSolveEpoch < m_lastMountMotionEpoch + MOUNT_STOP_SOLVE_MARGIN_SEC)
        {
            // #659 (found live 2026-11-26, simulator): after a slew the first PiFinder solve can still be of a frame
            // exposed DURING the slew, yet it is younger than SolveFreshnessMaxAgeN. Syncing to it moves the mount to a
            // position the scope was at moments earlier (24.5' instead of the real 9.4'). Wait for a frame whose
            // exposure ended at least MOUNT_STOP_SOLVE_MARGIN_SEC after the mount last moved. IPS_ALERT, like the other
            // "exceeded but gated" cases, so the GUI does not say "correcting" while this waits.
            DriftStatusNP.s = IPS_ALERT;
            LOGF_DEBUG("Drift %.1f arcmin exceeded threshold, but the newest PiFinder frame (exposure end %.1fs ago) "
                       "is not at least %.1fs newer than the mount's last movement (%.1fs ago) - waiting for a "
                       "frame taken after it stopped.",
                       drift, nowEpochSeconds() - piSolveEpoch, MOUNT_STOP_SOLVE_MARGIN_SEC,
                       nowEpochSeconds() - m_lastMountMotionEpoch);
        }
        else if (exceeded && !isPiFinderSolveFresh(SolveFreshnessMaxAgeN[0].value, textOf(SettingsT[PIFINDER_HTTP_HOST])))
        {
            // Found live (#79): correcting off a continuously
            // IMU-interpolated position (no real solve backing it, or one
            // older than SolveFreshnessMaxAgeN) chases a target that keeps
            // moving between real solves - the mount "oscillates" toward
            // wherever dead-reckoning currently thinks PiFinder points,
            // instead of a verified position. Skip the correction and wait
            // for the next tick's fresh-solve check instead.
            //
            // IPS_ALERT here (not IPS_OK) so the GUI can tell "exceeded but
            // gated" apart from "exceeded and actively correcting" - found
            // live (2026-08-05): the GUI's caption previously said
            // "Correcting the mount now" purely from drift > threshold, with
            // no way to know the driver was silently refusing underneath.
            DriftStatusNP.s = IPS_ALERT;
            LOGF_DEBUG(
                "Drift %.1f arcmin exceeded threshold, but PiFinder's position isn't backed by a solve "
                "within the last %.1fs - skipping correction.",
                drift, SolveFreshnessMaxAgeN[0].value);
        }
        else if (exceeded && drift > MaxSyncDriftN[0].value)
        {
            DriftStatusNP.s = IPS_ALERT;
            // Rate-limited - see m_lastMaxSyncDriftWarnTime's own comment;
            // this branch re-evaluates every fresh solve and would otherwise
            // spam the log for as long as the condition persists.
            const long now = time(nullptr);
            if (now - m_lastMaxSyncDriftWarnTime >= REPEAT_WARNING_SEC)
            {
                m_lastMaxSyncDriftWarnTime = now;
                LOGF_WARN("Drift %.1f arcmin exceeds the auto-Sync sanity limit (%.1f) - skipping Sync to "
                          "avoid corrupting the mount's model off a possibly bad solve.",
                          drift, MaxSyncDriftN[0].value);
            }
        }
        else if (exceeded && !m_waitForNextGoto)
        {
            // Sync path: instantaneous, no physical motion to verify/refine.
            DriftStatusNP.s = IPS_BUSY;
            if (sendMountCoordsSafe(piRA, piDec, "SYNC"))
                LOGF_INFO("Drift %.1f arcmin exceeded threshold - sent SYNC to mount.", drift);
            else
                LOG_ERROR("Failed to send correction to mount.");
        }
        // else: not exceeded - DriftStatusNP.s already set to IPS_OK by the
        // baseline computation above.
    }

    publishSyncOffer(havePositions, drift);

    if (havePositions)
    {
        IDSetNumber(&DriftStatusNP, nullptr);
    }
    else
    {
        // 2026-09-18, direct feedback (basic-memory pifinder-stellarmate/
        // 00169): a missing fresh solve used to leave DriftStatusNP silently
        // at whatever it last showed - e.g. a stale "Ok" from minutes ago,
        // indistinguishable from a genuinely current, agreeing readout. Same
        // IPS_IDLE-means-"can't verify right now" convention this file
        // already uses elsewhere (see the HOLDING/arrival-wait branches
        // above) - actively publish "unknown" instead of leaving a
        // possibly-stale-but-still-green state standing unremarked.
        DriftStatusNP.s = IPS_IDLE;
        IDSetNumber(&DriftStatusNP, nullptr);
    }

    // §8.8: independent of havePositions above - this only needs the
    // mount's own reported position, not a fresh PiFinder solve, so it
    // stays meaningful even with no solve active at all (the exact
    // situation that motivated this: a below-horizon mount with neither a
    // real nor synthetic solve, where havePositions is false the whole
    // time). isAboveHorizon() itself fails open (altitude=90, "above") if
    // no location lock exists yet - same deliberate defense-in-depth
    // semantics as every other caller of it, not changed here.
    {
        double mountRA, mountDec;
        if (m_client->getMountRADE(mountRA, mountDec))
        {
            double altitude = 90.0, azimuth = 0.0;
            const bool above = isAboveHorizon(mountRA, mountDec, altitude, &azimuth);
            MountHorizonStatusN[0].value = altitude;
            MountHorizonStatusN[1].value = azimuth;
            MountHorizonStatusNP.s = above ? IPS_OK : IPS_ALERT;
            IDSetNumber(&MountHorizonStatusNP, nullptr);
        }
    }

    // PiFinder's own altitude - same reasoning as MountHorizonStatusNP just
    // above, mirrored for the other side of a Sync. piRA/piDec were already
    // fetched for havePositions/the drift readout above (havePiFinderPosition
    // guards their validity) - no second HTTP round trip.
    //
    // 2026-09-18, direct feedback (basic-memory pifinder-stellarmate/00169):
    // this used to require havePiFinderPosition (a solve fresh within
    // SolveFreshnessMaxAgeN) exactly like the drift/Sync/Goto logic above -
    // but unlike those, this property never drives the mount, it's a pure
    // display value. Gating it on the SAME freshness requirement meant a
    // stale/missing solve froze it at whatever it last showed (often its 0
    // startup default) even though PiFinder's last known position is still
    // real information worth showing, same as MOUNT_HORIZON_STATUS just
    // above has no freshness gate at all. Falls back to the last genuinely
    // fresh position on record (m_lastKnownPiFinderRA/Dec) when this tick's
    // own fetch isn't fresh - IPS_BUSY marks "stale, shown anyway" so the
    // GUI/a future consumer can tell it apart from a currently-confirmed
    // IPS_OK/IPS_ALERT, without inventing a new property.
    if (havePiFinderPosition)
    {
        double altitude = 90.0, azimuth = 0.0;
        const bool above = isAboveHorizon(piRA, piDec, altitude, &azimuth);
        PiFinderHorizonStatusN[0].value = altitude;
        PiFinderHorizonStatusN[1].value = azimuth;
        PiFinderHorizonStatusNP.s = above ? IPS_OK : IPS_ALERT;
        IDSetNumber(&PiFinderHorizonStatusNP, nullptr);
    }
    else if (m_lastKnownPiFinderPositionTime > 0)
    {
        double altitude = 90.0, azimuth = 0.0;
        isAboveHorizon(m_lastKnownPiFinderRA, m_lastKnownPiFinderDec, altitude, &azimuth);
        PiFinderHorizonStatusN[0].value = altitude;
        PiFinderHorizonStatusN[1].value = azimuth;
        PiFinderHorizonStatusNP.s = IPS_BUSY; // stale - last known, not currently confirmed
        IDSetNumber(&PiFinderHorizonStatusNP, nullptr);
    }
    // else: never had a position at all this run - nothing to fall back to,
    // leave the property at its untouched startup default.

    publishPositioningStatus();
    publishSkyPanelExtras(havePiFinderPosition, piRA, piDec);
    checkPendingSyncVerification();

    // Deliberately published here, AFTER handleGotoForward()/
    // handleAutoCorrectGoto()/the plain-Sync branch above have all had a
    // chance to run and possibly call sendMountCoords() - found live
    // (2026-09-01): publishing this earlier in the tick (before dispatch)
    // meant a correction sent THIS tick wasn't reflected until the NEXT
    // tick, a real race indi_pifinder_simulator's mount-follow gate hit in
    // practice (it would briefly still follow a self-correction before the
    // fresh age caught up). See CorrectionAgeNP's own header comment.
    CorrectionAgeN[0].value = m_client->secondsSinceLastMountCommand();
    IDSetNumber(&CorrectionAgeNP, nullptr);

    SetTimer(getCurrentPollingPeriod());
}

void PiFinderMountBridge::setMountRejectWarning(bool active, const std::string &message)
{
    const IPState newState = active ? IPS_ALERT : IPS_OK;
    const char *newText = active ? message.c_str() : "";

    // Avoid redundant INDI traffic/log noise every poll tick when nothing
    // changed - same reasoning as setTargetSource() below.
    if (MountRejectTP.s == newState && std::string(MountRejectT[0].text ? MountRejectT[0].text : "") == newText)
        return;

    IUSaveText(&MountRejectT[0], newText);
    MountRejectTP.s = newState;
    IDSetText(&MountRejectTP, nullptr);
}

void PiFinderMountBridge::setTargetSource(int index)
{
    if (TargetSourceS[index].s == ISS_ON)
        return; // already showing this - avoid redundant INDI traffic every tick
    IUResetSwitch(&TargetSourceSP);
    TargetSourceS[index].s = ISS_ON;
    TargetSourceSP.s = IPS_OK;
    IDSetSwitch(&TargetSourceSP, nullptr);

    // See TargetSourceAgeNP's header comment - only an actual change resets
    // the clock, not every tick that happens to re-affirm the same source.
    m_lastTargetSourceChangeTime = static_cast<long>(time(nullptr));
}

void PiFinderMountBridge::applySlewRateForDrift(double driftArcmin)
{
    const int count = m_client->getSlewRateCount();
    if (count <= 0)
        return; // driver doesn't expose slew rates - optional enhancement, not fatal to the Goto

    const double clamped = std::clamp(driftArcmin, SLEW_RATE_LOG_MIN_ARCMIN, SLEW_RATE_LOG_MAX_ARCMIN);
    const double t = std::log(clamped / SLEW_RATE_LOG_MIN_ARCMIN) /
                      std::log(SLEW_RATE_LOG_MAX_ARCMIN / SLEW_RATE_LOG_MIN_ARCMIN); // 0..1
    int index = static_cast<int>(std::lround(t * (count - 1)));
    index = std::clamp(index, 0, count - 1);

    m_client->setSlewRateIndex(index);
}

void PiFinderMountBridge::setOriginalTarget(double jnowRA, double jnowDec, bool chosen)
{
    INDI::IEquatorialCoordinates jnow { jnowRA, jnowDec };
    INDI::IEquatorialCoordinates j2000 { 0.0, 0.0 };
    const double jd = static_cast<double>(time(nullptr)) / 86400.0 + 2440587.5;
    toJ2000(&jnow, jd, &j2000);

    m_originalTargetRA_J2000 = j2000.rightascension;
    m_originalTargetDec_J2000 = j2000.declination;
    m_haveOriginalTarget = true;

    OriginalTargetN[ORIGINAL_TARGET_RA].value = m_originalTargetRA_J2000;
    OriginalTargetN[ORIGINAL_TARGET_DE].value = m_originalTargetDec_J2000;
    OriginalTargetNP.s = IPS_OK;
    IDSetNumber(&OriginalTargetNP, nullptr);

    if (!chosen && m_havePushTo)
        return; // held only (a move by hand): the Push-To stays the target chosen before
    m_pushToRA_J2000 = j2000.rightascension;
    m_pushToDec_J2000 = j2000.declination;
    m_havePushTo = true;
    PushToTargetN[ORIGINAL_TARGET_RA].value = m_pushToRA_J2000;
    PushToTargetN[ORIGINAL_TARGET_DE].value = m_pushToDec_J2000;
    PushToTargetNP.s = IPS_OK;
    IDSetNumber(&PushToTargetNP, nullptr);
}

bool PiFinderMountBridge::getPushToJNow(double &ra, double &dec)
{
    if (!m_havePushTo)
        return false;
    INDI::IEquatorialCoordinates j2000 { m_pushToRA_J2000, m_pushToDec_J2000 };
    INDI::IEquatorialCoordinates jnow { 0.0, 0.0 };
    const double jd = static_cast<double>(time(nullptr)) / 86400.0 + 2440587.5;
    toJNow(&j2000, jd, &jnow);
    ra = jnow.rightascension;
    dec = jnow.declination;
    return true;
}

bool PiFinderMountBridge::getOriginalTargetJNow(double &ra, double &dec)
{
    if (!m_haveOriginalTarget)
        return false;
    INDI::IEquatorialCoordinates j2000 { m_originalTargetRA_J2000, m_originalTargetDec_J2000 };
    INDI::IEquatorialCoordinates jnow { 0.0, 0.0 };
    const double jd = static_cast<double>(time(nullptr)) / 86400.0 + 2440587.5;
    toJNow(&j2000, jd, &jnow);
    ra = jnow.rightascension;
    dec = jnow.declination;
    return true;
}

// Found live (2026-09-03): a corrupted/stale coordinate reaching this far -
// from any of several sources this project has already chased down one at
// a time (a NaN'd never-set held target, a rapid tracking on/off stress
// test racing Fall-2's external-reposition detection, or a not-yet-found
// cause still under investigation) - got forwarded as a real Sync+Track
// command and the mount genuinely slewed there. Rather than keep chasing
// each individual source of a bad value one at a time, this is a single,
// central safety net every mount-affecting command in this driver now
// passes through: refuse to send ANY coordinate whose altitude, right now,
// at this site, is below the safety margin - a real telescope slewing
// there risks a physical collision with its own mount/tripod. This is
// deliberately NOT a "reject exactly RA0/Dec0" special case (0h/0deg can be
// a perfectly legitimate real target close to the celestial equator/
// equinox) - altitude is the only thing that actually matters for mount
// safety, and it depends on time and site location like any other object's
// altitude does.
//
// -5 degrees, not 0: direct user feedback (2026-09-03) - a site at real
// elevation (e.g. on a mountain) can have a geometric horizon depressed
// somewhat below the ideal sea-level 0 degrees; -5 degrees is a
// conservative allowance for that without opening the door to a genuine
// below-local-horizon slew.
static constexpr double HORIZON_SAFETY_MARGIN_DEG = -5.0;

// Where the observer is. Order (issue #600, owner decision 2026-11-25: "der
// Standort kommt aus der StellarMate App oder von KStars"): the INDI
// GEOGRAPHIC_COORD of the PiFinder device / the mount, which is what those
// apps write; then PiFinder's own GPS lock (/api/status). Resolved at most
// once per LOCATION_CACHE_SEC - this used to be one or two HTTP requests on
// EVERY horizon check, several per tick.
bool PiFinderMountBridge::resolveObserverLocation(double &lat, double &lon)
{
    static constexpr long LOCATION_CACHE_SEC = 3;
    const long now = static_cast<long>(time(nullptr));
    if (m_locCacheTime != 0 && now - m_locCacheTime < LOCATION_CACHE_SEC)
    {
        lat = m_locCacheLat;
        lon = m_locCacheLon;
        return m_locCacheKnown;
    }

    double la = 0.0, lo = 0.0;
    std::string source;
    bool known = m_client != nullptr && m_client->getObserverLocation(la, lo, source);
    if (!known)
    {
        const std::string piFinderHost = textOf(SettingsT[PIFINDER_HTTP_HOST]);
        known = httpGetPiFinderLocation("http://" + piFinderHost + ":8080/api/status", la, lo) ||
                (nothingOn8080() && (httpGetPiFinderLocation("http://" + piFinderHost + "/api/status", la, lo) ||
                                      (piFinderHostIsRemote(piFinderHost) && httpGetPiFinderLocation("http://" + piFinderHost + ":8081/api/status", la, lo))));
        if (known)
            source = "PiFinder GPS";
    }

    m_locCacheTime = now;
    m_locCacheKnown = known;
    m_locCacheLat = la;
    m_locCacheLon = lo;
    if (known && source != m_locSource)
        LOGF_INFO("Observer location: %.4f N, %.4f E from %s.", la, lo, source.c_str());
    else if (!known && !m_locSource.empty())
        LOG_WARN("Observer location is no longer known - horizon checks fail open and the sky panel has no picture.");
    m_locSource = known ? source : std::string();

    lat = la;
    lon = lo;
    return known;
}

// Altitude and azimuth of a JNow position (RA in hours). Azimuth is in degrees
// from NORTH, east 90: libnova counts it from the SOUTH, westwards, so it is
// shifted by 180. False when the observer location is unknown.
bool PiFinderMountBridge::horizontalPosition(double ra, double dec, double &outAltitude, double &outAzimuth)
{
    double lat, lon;
    if (!resolveObserverLocation(lat, lon))
        return false;

    struct ln_lnlat_posn observer { lon, lat };
    struct ln_equ_posn object { ra * 15.0, dec }; // libnova wants RA in degrees
    struct ln_hrz_posn horizontal;
    const double jd = ln_get_julian_from_sys();
    ln_get_hrz_from_equ(&object, &observer, jd, &horizontal);

    outAltitude = horizontal.alt;
    double az = std::fmod(horizontal.az + 180.0, 360.0);
    if (az < 0.0)
        az += 360.0;
    outAzimuth = az;
    return true;
}

bool PiFinderMountBridge::isAboveHorizon(double ra, double dec, double &outAltitude, double *outAzimuth)
{
    double altitude = 90.0, azimuth = 0.0;
    if (!horizontalPosition(ra, dec, altitude, azimuth))
    {
        // No location known yet (e.g. very early startup) - nothing to
        // check against. Fail OPEN here deliberately: refusing every
        // command until a location exists would make the whole bridge
        // unusable before one is acquired, and every caller of
        // sendMountCoordsSafe() already has its own freshness/sanity gates
        // upstream of this - this is defense in depth, not the only check.
        outAltitude = 90.0;
        if (outAzimuth != nullptr)
            *outAzimuth = 0.0;
        return true;
    }

    outAltitude = altitude;
    if (outAzimuth != nullptr)
        *outAzimuth = azimuth;
    return altitude >= HORIZON_SAFETY_MARGIN_DEG;
}

// A target's place in the sky for the Sky Position Panel; IPS_IDLE when there
// is no such target or no location. Publishes only on change.
void PiFinderMountBridge::publishTargetHorizon(INumberVectorProperty &np, INumber *n, bool have, double ra, double dec)
{
    double altitude = n[0].value, azimuth = n[1].value;
    IPState state = IPS_IDLE;
    double alt = 90.0, az = 0.0;
    if (have && horizontalPosition(ra, dec, alt, az))
    {
        altitude = alt;
        azimuth = az;
        state = alt >= HORIZON_SAFETY_MARGIN_DEG ? IPS_OK : IPS_ALERT;
    }
    if (n[0].value == altitude && n[1].value == azimuth && np.s == state)
        return;
    n[0].value = altitude;
    n[1].value = azimuth;
    np.s = state;
    IDSetNumber(&np, nullptr);
}

void PiFinderMountBridge::startSyncVerification(double ra, double dec)
{
    m_syncVerify.active = true;
    m_syncVerify.holdWhenTaken = false;
    m_syncVerify.ra = ra;
    m_syncVerify.dec = dec;
    m_syncVerify.start = static_cast<long>(time(nullptr));
    m_syncVerify.lastOffArcmin = -1.0;
}

void PiFinderMountBridge::checkPendingSyncVerification()
{
    if (!m_syncVerify.active)
        return;
    if (m_client == nullptr || m_client->isMountSlewing())
    {
        // A Goto took over: the mount is moving on purpose, this is no longer a Sync result.
        m_syncVerify.active = false;
        return;
    }

    static constexpr double TOLERANCE_ARCMIN = 3.0; // a tracking mount drifts well under this in the window
    static constexpr long WINDOW_SEC = 6;

    double mountRA, mountDec;
    if (m_client->getMountRADE(mountRA, mountDec))
    {
        const double off = angularSeparationArcmin(mountRA, mountDec, m_syncVerify.ra, m_syncVerify.dec);
        m_syncVerify.lastOffArcmin = off;
        if (off <= TOLERANCE_ARCMIN)
        {
            LOGF_INFO("Mount took the Sync: it reports RA %.4fh, DEC %.4f deg (%.1f arcmin from the requested position).",
                      mountRA, mountDec, off);
            if (m_syncVerify.holdWhenTaken)
            {
                m_forwardState = ForwardState::HOLDING;
                m_correctState = CorrectState::IDLE;
                m_lastConfirmedGoodTime = time(nullptr);
                LOG_INFO("Telescope points here: the mount reports the spot - held from now on.");
            }
            m_syncVerify.active = false;
            return;
        }
    }

    if (static_cast<long>(time(nullptr)) - m_syncVerify.start < WINDOW_SEC)
        return;

    bool parked = false;
    const bool knowsPark = m_client->getMountParked(parked);
    if (knowsPark && parked)
    {
        LOG_WARN("Mount did not take the Sync: it is parked, and a parked mount ignores Sync and Goto. Unpark it first.");
    }
    else if (m_syncVerify.lastOffArcmin < 0.0)
    {
        LOG_WARN("Mount did not confirm the Sync: its position could not be read within the check window. "
                 "Is its driver connected but not answering?");
    }
    else
    {
        LOGF_WARN("Mount did not take the Sync to RA %.4fh, DEC %.4f deg: it still reports a position %.1f deg away. "
                  "Is it not responding?",
                  m_syncVerify.ra, m_syncVerify.dec, m_syncVerify.lastOffArcmin / 60.0);
    }
    if (m_syncVerify.holdWhenTaken)
        LOG_ERROR("Telescope points here: the mount did not take the spot, so the Mount Bridge does not hold it and moves nothing.");
    m_syncVerify.active = false;
}

void PiFinderMountBridge::publishSkyPanelExtras(bool havePiFinderPosition, double piRA, double piDec)
{
    double lat = 0.0, lon = 0.0;
    const bool known = resolveObserverLocation(lat, lon);
    const IPState locState = known ? IPS_OK : IPS_IDLE;
    if (known && (ObserverLocationN[0].value != lat || ObserverLocationN[1].value != lon || ObserverLocationNP.s != locState))
    {
        ObserverLocationN[0].value = lat;
        ObserverLocationN[1].value = lon;
        ObserverLocationNP.s = locState;
        IDSetNumber(&ObserverLocationNP, nullptr);
    }
    else if (!known && ObserverLocationNP.s != locState)
    {
        ObserverLocationNP.s = locState;
        IDSetNumber(&ObserverLocationNP, nullptr);
    }

    // Last Goto target the user sent (JNow): to the mount (KStars slews it
    // directly) or to the PiFinder device (push-to, Goto Forward, Dobsonian),
    // whichever is newer; RA 0 / Dec 0 counts as "none" (see
    // PiFinderBridgeClient::getLastGotoTarget()).
    double gotoRA = 0.0, gotoDec = 0.0;
    auto gotoOrigin = PiFinderBridgeClient::TargetOrigin::MOUNT;
    long gotoSetTime = 0;
    const bool haveGoto = m_client != nullptr && m_client->getLastGotoTarget(gotoRA, gotoDec, &gotoOrigin, &gotoSetTime);
    publishTargetHorizon(GotoTargetHorizonStatusNP, GotoTargetHorizonStatusN, haveGoto, gotoRA, gotoDec);

    // Target transparency (#657, slice 2): the requested target itself, plus PiFinder's offset from it. Only set when
    // something changed, like the other status properties above.
    {
        const IPState newState = !haveGoto ? IPS_IDLE : (havePiFinderPosition ? IPS_OK : IPS_BUSY);
        const double ra = haveGoto ? gotoRA : 0.0, dec = haveGoto ? gotoDec : 0.0;
        double offset = TargetStatusN[TARGET_STATUS_OFFSET].value; // keep the last one while there is no fresh solve
        if (!haveGoto)
            offset = 0.0;
        else if (havePiFinderPosition)
            offset = angularSeparationArcmin(piRA, piDec, gotoRA, gotoDec);
        const double age = (haveGoto && gotoSetTime > 0) ? std::max(0.0, nowEpochSeconds() - static_cast<double>(gotoSetTime)) : 0.0;
        const char *source = !haveGoto                                                  ? ""
                             : gotoOrigin == PiFinderBridgeClient::TargetOrigin::PIFINDER   ? "PiFinder"
                             : gotoOrigin == PiFinderBridgeClient::TargetOrigin::CONTROLLER ? "OnStep controller"
                                                                                            : "Mount";

        const bool targetChanged = TargetStatusN[TARGET_STATUS_RA].value != ra || TargetStatusN[TARGET_STATUS_DEC].value != dec;
        const bool offsetChanged = std::fabs(TargetStatusN[TARGET_STATUS_OFFSET].value - offset) >= 0.005;
        const bool ageChanged = std::fabs(TargetStatusN[TARGET_STATUS_AGE].value - age) >= 5.0; // coarse: not worth a message per tick
        if (targetChanged || offsetChanged || ageChanged || TargetStatusNP.s != newState)
        {
            TargetStatusN[TARGET_STATUS_RA].value = ra;
            TargetStatusN[TARGET_STATUS_DEC].value = dec;
            TargetStatusN[TARGET_STATUS_OFFSET].value = offset;
            TargetStatusN[TARGET_STATUS_AGE].value = age;
            TargetStatusNP.s = newState;
            IDSetNumber(&TargetStatusNP, nullptr);
        }
        // IUFillText() leaves .text as a null pointer for an empty initial value: never strcmp() it unchecked.
        const char *currentSource = TargetStatusSourceT[0].text != nullptr ? TargetStatusSourceT[0].text : "";
        if (std::strcmp(currentSource, source) != 0 || TargetStatusSourceTP.s != newState)
        {
            IUSaveText(&TargetStatusSourceT[0], source);
            TargetStatusSourceTP.s = newState;
            IDSetText(&TargetStatusSourceTP, nullptr);
        }
    }

    double heldRA = 0.0, heldDec = 0.0;
    const bool haveHeld = getPushToJNow(heldRA, heldDec); // the blue cross: the Push-To, not a position only held after a hand move
    publishTargetHorizon(HeldTargetHorizonStatusNP, HeldTargetHorizonStatusN, haveHeld, heldRA, heldDec);
}

bool PiFinderMountBridge::takeSyncBelowHorizonArm()
{
    // True once for a still valid arm, and the arm is gone afterwards (used or not valid any more).
    const bool valid = m_syncBelowHorizonArmedAt > 0.0 && nowEpochSeconds() - m_syncBelowHorizonArmedAt <= ARM_SYNC_BELOW_HORIZON_SEC;
    if (m_syncBelowHorizonArmedAt > 0.0)
        disarmSyncBelowHorizon();
    return valid;
}

void PiFinderMountBridge::disarmSyncBelowHorizon()
{
    m_syncBelowHorizonArmedAt = 0.0;
    IUResetSwitch(&ArmSyncBelowHorizonSP);
    ArmSyncBelowHorizonSP.s = IPS_IDLE;
    IDSetSwitch(&ArmSyncBelowHorizonSP, nullptr);
}

bool PiFinderMountBridge::sendMountCoordsSafe(double ra, double dec, const char *coordSetName, bool allowBelowHorizon)
{
    // Every command to the mount passes here. A coordinate that cannot exist (seen live on the OnStep: Dec 113.5, RA 31.5 h) is a bug
    // somewhere upstream: it is refused loudly, never "corrected", never sent.
    if (!std::isfinite(ra) || !std::isfinite(dec) || ra < 0.0 || ra > 24.0 || dec < -90.0 || dec > 90.0)
    {
        LOGF_ERROR("Refusing to send RA %.4fh / DEC %.4f deg (%s) to the mount - not a possible position. This is a bug "
                   "in how that value was computed; nothing was sent.", ra, dec, coordSetName);
        return false;
    }

    double altitude = 90.0;
    if (!isAboveHorizon(ra, dec, altitude) && allowBelowHorizon && strcmp(coordSetName, "SYNC") == 0)
    {
        LOGF_WARN("Sending RA %.4fh / DEC %.4f deg (SYNC) to the mount although it is %.1f degrees below the horizon safety "
                  "margin (%.1f): the user confirmed this one Sync. The mount does not move.",
                  ra, dec, altitude, HORIZON_SAFETY_MARGIN_DEG);
    }
    else if (!isAboveHorizon(ra, dec, altitude))
    {
        LOGF_ERROR("Refusing to send RA %.4fh / DEC %.4f deg (%s) to the mount - %.1f degrees below the "
                   "horizon safety margin (%.1f). This coordinate is not being forwarded.",
                   ra, dec, coordSetName, altitude, HORIZON_SAFETY_MARGIN_DEG);
        return false;
    }
    const bool sent = m_client->sendMountCoords(ra, dec, coordSetName);
    if (sent && strcmp(coordSetName, "SYNC") != 0)
        m_ownGotoEpoch = nowEpochSeconds();
    return sent;
}

bool PiFinderMountBridge::ownGotoRunning() const
{
    if (m_ownGotoEpoch <= 0.0)
        return false;
    const double now = nowEpochSeconds();
    // The motion tracker covers mounts that move without ever reporting Busy.
    return now - m_ownGotoEpoch < OWN_GOTO_START_SEC || m_client->isMountSlewing() ||
           now - m_lastMountMotionEpoch < OWN_GOTO_START_SEC;
}

bool PiFinderMountBridge::syncMountToPiFinderPosition()
{
    double piRA, piDec;
    if (!fetchFreshPiFinderPosition(SolveFreshnessMaxAgeN[0].value, textOf(SettingsT[PIFINDER_HTTP_HOST]), piRA, piDec))
    {
        LOG_WARN("No fresh PiFinder camera solve yet - deferring Goto until the mount can be Synced to a real position first.");
        return false;
    }

    // #747 §6: where the driver keeps an alignment model, a Sync adds a model point. When the mount already reports where
    // PiFinder sees the scope (within the threshold) this Sync tells the mount nothing (#227 is about a mount far off) and
    // only grew the model by one point per target (#744). A mount further off is still synced.
    double mountRA, mountDec;
    if (landingCorrectionWithoutSync() && m_client->getMountRADE(mountRA, mountDec))
    {
        const double drift = angularSeparationArcmin(piRA, piDec, mountRA, mountDec);
        if (drift <= DriftThresholdN[0].value)
        {
            LOGF_INFO("Mount and PiFinder agree within %.1f arcmin (threshold %.1f) - not synced before forwarding Goto (the "
                      "mount's driver keeps an alignment model).",
                      drift, DriftThresholdN[0].value);
            return true;
        }
    }

    if (!sendMountCoordsSafe(piRA, piDec, "SYNC"))
    {
        LOG_ERROR("Failed to Sync mount to PiFinder's current position before forwarding Goto.");
        return false;
    }

    LOGF_INFO("Synced mount to PiFinder's current position (RA %.4fh, DEC %.4f deg) before forwarding Goto.",
              piRA, piDec);
    return true;
}

bool PiFinderMountBridge::consumeGenuinePiFinderTargetPending(double targetRA, double targetDec)
{
    if (!m_client->consumePiFinderTargetPending())
        return false;

    if (!std::isnan(m_lastNotifiedPiFinderRA) && !std::isnan(m_lastNotifiedPiFinderDec) &&
        angularSeparationArcmin(targetRA, targetDec, m_lastNotifiedPiFinderRA, m_lastNotifiedPiFinderDec) <
            ECHO_MATCH_THRESHOLD_ARCMIN)
    {
        // Our own echo (see m_lastNotifiedPiFinderRA/Dec's header comment) -
        // not a genuine new push-to from a human or another client. Clear it
        // so it only suppresses this one expected event, not any later
        // genuinely new push-to that happens to land on the same
        // coordinates.
        LOGF_DEBUG("PiFinder target-changed event matches what Mount Bridge itself just pushed "
                   "(RA %.4fh, DEC %.4f deg) - echo, not a genuine new push-to, ignoring.",
                   targetRA, targetDec);
        m_lastNotifiedPiFinderRA = std::nan("");
        m_lastNotifiedPiFinderDec = std::nan("");
        return false;
    }

    return true;
}

void PiFinderMountBridge::notifyPiFinderOfReposition(double ra, double dec)
{
    if (m_client->sendPiFinderCoords(ra, dec, "TRACK"))
    {
        m_lastNotifiedPiFinderRA = ra;
        m_lastNotifiedPiFinderDec = dec;
        LOGF_INFO("Push-To (RA %.4fh, DEC %.4f deg) sent to PiFinder.", ra, dec);
    }
    else
    {
        LOG_WARN("Failed to push confirmed external reposition to PiFinder - its own push-to display "
                 "may now be stale until the next reposition or a manual 'Send Push-To to PiFinder'.");
    }
}

void PiFinderMountBridge::handleOnStepController()
{
    std::string host;
    std::vector<int> ports;
    int driverPort = 0;
    if (m_client->getOnStepAddress(host, driverPort))
    {
        // The controller's network ports serve one client each; the INDI driver keeps its own.
        for (int port : { 9998, 9997, 9996 })
            if (port != driverPort)
                ports.push_back(port);
    }
    if (ports.empty())
        m_onstep.stop();
    else
        m_onstep.follow(host, ports);

    std::string status;
    IPState state = IPS_IDLE;
    if (m_onstep.following())
    {
        if (m_onstep.port() != 0)
        {
            status = "reading " + m_onstep.host() + ":" + std::to_string(m_onstep.port());
            state = IPS_OK;
        }
        else if (m_onstep.unreachable())
        {
            status = "no answer from " + m_onstep.host() + " - its hand controller GoTos are taken as movements by hand";
            state = IPS_ALERT;
        }
        else
        {
            status = "connecting to " + m_onstep.host();
            state = IPS_BUSY;
        }
    }
    const char *shown = OnStepWatchT[0].text != nullptr ? OnStepWatchT[0].text : "";
    if (status != shown || OnStepWatchTP.s != state)
    {
        if (state == IPS_OK)
            LOGF_INFO("OnStep controller: %s (read only) - GoTos started there are followed too.", status.c_str());
        else if (state == IPS_ALERT)
            LOGF_WARN("OnStep controller: %s.", status.c_str());
        IUSaveText(&OnStepWatchT[0], status.c_str());
        OnStepWatchTP.s = state;
        IDSetText(&OnStepWatchTP, nullptr);
    }

    {
        int maxStars = 0, current = 0, last = 0;
        unsigned reading = 0;
        const bool connected = m_onstep.progress(maxStars, current, last, reading);
        const IPState alignState = !connected ? IPS_IDLE : (current > 0 && last > 0 && current <= last) ? IPS_BUSY : IPS_OK;
        if (OnStepAlignNP.s != alignState || OnStepAlignN[0].value != maxStars || OnStepAlignN[1].value != current ||
            OnStepAlignN[2].value != last)
        {
            OnStepAlignN[0].value = maxStars;
            OnStepAlignN[1].value = current;
            OnStepAlignN[2].value = last;
            OnStepAlignNP.s = alignState;
            IDSetNumber(&OnStepAlignNP, nullptr);
        }
    }

    int star = 0, stars = 0;
    bool aligning = m_onstep.aligning(star, stars);
    // Not reading the controller (USB/serial, or its network ports do not answer): the INDI OnStep driver asks it itself and
    // publishes the same numbers. Without this a Sync of the Bridge would be counted as the star the user has not centred yet.
    if (!aligning && m_onstep.port() == 0)
        aligning = m_client->getOnStepAlignStatus(star, stars) && star > 0 && stars > 0 && star <= stars;
    if (aligning != m_onstepAligning)
    {
        m_onstepAligning = aligning;
        if (aligning)
            LOGF_INFO("An alignment is running on the OnStep controller (star %d of %d) - the Mount Bridge neither moves nor "
                      "syncs the mount until it ends.", star, stars);
        else if (m_alignState == AlignState::IDLE || m_alignState == AlignState::DONE) // a run of our own ends it itself
            keepOffAfterAlignment();
    }

    double ra = 0.0, dec = 0.0;
    // The GoTos of an alignment are its own: no Target, nothing to follow (taken all the same, so they are not told later).
    const auto rest = m_client->mountRest();
    if (m_onstep.takeGoto(CONTROLLER_GOTO_DELAY_SEC, ra, dec) && !m_onstepAligning &&
        rest != PiFinderBridgeClient::Rest::PARKING && rest != PiFinderBridgeClient::Rest::HOMING &&
        !m_client->sawIndiGoto(ra, dec, CONTROLLER_GOTO_KNOWN_SEC))
    {
        LOGF_INFO("GoTo started on the OnStep controller (RA %.4fh, DEC %.4f deg).", ra, dec);
        m_client->noteControllerGoto(ra, dec);
    }
    followUnreadControllerSlew();
}

void PiFinderMountBridge::followUnreadControllerSlew()
{
    bool commanded = true;
    if (!m_client->takeFinishedSlew(CONTROLLER_SLEW_QUIET_SEC, commanded) || commanded)
        return;
    // Only where nothing else tells: an OnStep whose own ports are not read. Its direction buttons do not report a slew.
    if (m_onstep.port() != 0 || !m_client->isOnStepStatusKnown() || m_onstepAligning || mountResting() ||
        (m_alignState != AlignState::IDLE && m_alignState != AlignState::DONE))
        return;
    double ra = 0.0, dec = 0.0;
    if (!m_client->getMountRADE(ra, dec) || m_client->sawIndiGoto(ra, dec, CONTROLLER_GOTO_KNOWN_SEC))
        return;
    LOGF_INFO("The mount slewed without a command through INDI and stopped at RA %.4fh, DEC %.4f deg - taken as a GoTo of "
              "the hand controller to there.", ra, dec);
    m_client->noteControllerGoto(ra, dec);
}

bool PiFinderMountBridge::mountResting() const
{
    return m_client != nullptr && m_client->mountRest() != PiFinderBridgeClient::Rest::NONE;
}

void PiFinderMountBridge::handleParkAndHome()
{
    const unsigned starts = m_client->parkOrHomeStarts();
    const bool started = starts != m_parkOrHomeStartsSeen;
    m_parkOrHomeStartsSeen = starts;
    if (started)
    {
        if (m_alignState != AlignState::IDLE && m_alignState != AlignState::DONE)
        {
            LOG_WARN("Multi-Point Alignment ended: the mount is parking or going home.");
            endAlignmentRun(false);
        }
        m_waitForNextGoto = true;
        m_forwardAwaitingSync = false;
        m_foreignGotoSettling = false;
        if (m_forwardState != ForwardState::IDLE)
            m_forwardState = ForwardState::HOLDING;
        m_correctState = CorrectState::IDLE;
        m_ownGotoEpoch = 0.0;
        setPositioningResult(PositioningResult::NONE, 0.0);
        LOG_INFO("The mount parks or goes home - the Mount Bridge leaves it alone: no Sync, no new Push-To, no movement until "
                 "the next GoTo.");
    }
    if (started || mountResting())
    {
        withdrawRepositionQuestion("the mount is parked or going home");
        m_externalSlewInProgress = false;
        m_repositionBaselineTrusted = false;
        m_lastPolledMountRA = std::nan(""); // where it ends up is no movement to take over
        m_lastPolledMountDec = std::nan("");
        // Also after a coupling change while parked: nothing moves until the next GoTo. Not while one is already under way - a
        // mount shows "at home" until it has started.
        if (m_forwardState != ForwardState::SLEWING && m_forwardState != ForwardState::SETTLING &&
            m_correctState == CorrectState::IDLE)
            m_waitForNextGoto = true;
    }
}

std::vector<std::string> PiFinderMountBridge::ownAlignmentMounts() const
{
    std::vector<std::string> mounts;
    std::istringstream list(OwnAlignmentMountsT[0].text != nullptr ? OwnAlignmentMountsT[0].text : "");
    std::string name;
    while (std::getline(list, name, ','))
        if (!name.empty())
            mounts.push_back(name);
    return mounts;
}

bool PiFinderMountBridge::ownAlignment() const
{
    const std::string mount = ActiveDeviceT[ACTIVE_MOUNT].text != nullptr ? ActiveDeviceT[ACTIVE_MOUNT].text : "";
    const auto mounts = ownAlignmentMounts();
    return std::find(mounts.begin(), mounts.end(), mount) != mounts.end();
}

void PiFinderMountBridge::publishOwnAlignment()
{
    const bool on = ownAlignment();
    if ((OwnAlignmentS[OWN_ALIGNMENT_ON].s == ISS_ON) == on && OwnAlignmentSP.s == IPS_OK)
        return;
    OwnAlignmentS[OWN_ALIGNMENT_ON].s = on ? ISS_ON : ISS_OFF;
    OwnAlignmentS[OWN_ALIGNMENT_OFF].s = on ? ISS_OFF : ISS_ON;
    OwnAlignmentSP.s = IPS_OK;
    IDSetSwitch(&OwnAlignmentSP, nullptr);
}

void PiFinderMountBridge::publishSyncOffer(bool havePositions, double drift)
{
    const bool still = !m_client->isMountSlewing() && nowEpochSeconds() - m_lastMountMotionEpoch >= FOREIGN_GOTO_STILL_SEC;
    const bool busy = m_forwardState == ForwardState::SLEWING || m_forwardState == ForwardState::SETTLING ||
                      m_correctState != CorrectState::IDLE || m_onstepAligning ||
                      (m_alignState != AlignState::IDLE && m_alignState != AlignState::DONE);
    const bool offer = ownAlignment() && BridgeModeS[MODE_OFF].s != ISS_ON && havePositions &&
                       drift > DriftThresholdN[0].value && still && !busy && !mountResting();
    const IPState state = offer ? IPS_ALERT : IPS_IDLE;
    const double value = offer ? drift : 0.0;
    if (SyncOfferNP.s == state && std::fabs(SyncOfferN[0].value - value) < 0.1)
        return;
    SyncOfferNP.s = state;
    SyncOfferN[0].value = value;
    IDSetNumber(&SyncOfferNP, nullptr);
}

void PiFinderMountBridge::publishBinding()
{
    const std::string missing = m_client->missingDevices();
    const IPState state = missing.empty() ? IPS_OK : (m_client->bindingGaveUp() ? IPS_ALERT : IPS_BUSY);
    const char *shown = BindingT[0].text != nullptr ? BindingT[0].text : "";
    if (BindingTP.s == state && missing == shown)
        return;
    IUSaveText(&BindingT[0], missing.c_str());
    BindingTP.s = state;
    IDSetText(&BindingTP, nullptr);
}

void PiFinderMountBridge::withdrawRepositionQuestion(const char *why)
{
    if (!m_repositionConfirmPending)
        return;
    m_repositionConfirmPending = false;
    IUResetSwitch(&RepositionConfirmSP);
    RepositionConfirmSP.s = IPS_IDLE;
    IDSetSwitch(&RepositionConfirmSP, nullptr);
    LOGF_INFO("Question about the position withdrawn: %s.", why);
}

void PiFinderMountBridge::publishHoldSeen()
{
    const double syncs = m_client->foreignMountSyncs() - m_holdSyncsAtStart;
    if (ExternalHoldSeenN[0].value == syncs && ExternalHoldSeenNP.s == IPS_OK)
        return;
    ExternalHoldSeenN[0].value = syncs;
    ExternalHoldSeenNP.s = IPS_OK;
    IDSetNumber(&ExternalHoldSeenNP, nullptr);
}

void PiFinderMountBridge::keepOffAfterAlignment()
{
    LOG_INFO("Alignment ended - the Mount Bridge leaves the mount where it is and will not move or Sync it on its own until "
             "the next GoTo.");
    m_waitForNextGoto = true;
    m_forwardAwaitingSync = false;
    m_foreignGotoSettling = false;
    m_forwardState = BridgeModeS[MODE_GOTO_FORWARD].s == ISS_ON ? ForwardState::HOLDING : ForwardState::IDLE;
    m_correctState = CorrectState::IDLE;
    m_externalSlewInProgress = false;
    if (m_repositionConfirmPending)
    {
        m_repositionConfirmPending = false;
        IUResetSwitch(&RepositionConfirmSP);
        RepositionConfirmSP.s = IPS_IDLE;
        IDSetSwitch(&RepositionConfirmSP, nullptr);
    }
    m_repositionBaselineTrusted = false;
    m_lastPolledMountRA = std::nan(""); // the position changed while held: no "moved without a command" from that
    m_lastPolledMountDec = std::nan("");
    m_lastAlignSyncTime = std::nan(""); // a PiFinder Align made during the hold is not to be turned into a mount Sync now
    m_client->consumePiFinderTargetPending();
    double ignoredRA, ignoredDec;
    m_client->consumeMountEvent(ignoredRA, ignoredDec);
    setPositioningResult(PositioningResult::NONE, 0.0);
}

void PiFinderMountBridge::handleMountClientEvents()
{
    if (ExternalHoldS[EXTERNAL_HOLD_ON].s == ISS_ON)
        publishHoldSeen();
    const std::string note = m_client->consumeIgnoredTargetNote();
    if (!note.empty() && BridgeModeS[MODE_GOTO_FORWARD].s == ISS_ON)
        LOGF_INFO("%s", note.c_str());
    double ra = 0.0, dec = 0.0;
    const auto event = m_client->consumeMountEvent(ra, dec);
    if (event == PiFinderBridgeClient::MountEvent::NONE)
        return;
    m_ownGotoEpoch = 0.0; // somebody else's GoTo, stop or direction buttons: what moves now is no longer the Bridge's

    // Only the couplings that bring the scope to a target react. A hold (guiding) and an alignment run are left alone.
    const bool gotoForward = BridgeModeS[MODE_GOTO_FORWARD].s == ISS_ON;
    const bool autoGoto = BridgeModeS[MODE_AUTO_CORRECT].s == ISS_ON && CorrectionActionS[ACTION_GOTO].s == ISS_ON;
    if (ExternalHoldS[EXTERNAL_HOLD_ON].s == ISS_ON && event == PiFinderBridgeClient::MountEvent::HAND_MOTION)
        m_movedByHandDuringHold = true;
    const bool busyElsewhere = ExternalHoldS[EXTERNAL_HOLD_ON].s == ISS_ON || m_onstepAligning ||
                               (m_alignState != AlignState::IDLE && m_alignState != AlignState::DONE);
    if (event == PiFinderBridgeClient::MountEvent::GOTO && !busyElsewhere)
        m_waitForNextGoto = false; // "until the next GoTo" holds for Auto-correct too, which does not follow the GoTo itself
    if (!gotoForward && !autoGoto)
        return;
    if (busyElsewhere)
    {
        if (event == PiFinderBridgeClient::MountEvent::GOTO)
        {
            m_gotoDuringHold = true;
            LOG_INFO("GoTo sent to the mount not followed: the Mount Bridge is on hold or an alignment run is active.");
        }
        return;
    }

    if (event == PiFinderBridgeClient::MountEvent::GOTO)
    {
        const auto rest = m_client->mountRest();
        if (gotoForward && rest != PiFinderBridgeClient::Rest::PARKING && rest != PiFinderBridgeClient::Rest::HOMING)
            followMountGoto(ra, dec);
        return;
    }
    endRefining(event == PiFinderBridgeClient::MountEvent::ABORT);
}

void PiFinderMountBridge::followMountGoto(double ra, double dec)
{
    double altitude = 90.0;
    if (!isAboveHorizon(ra, dec, altitude))
    {
        LOGF_WARN("GoTo sent to the mount (RA %.4fh, DEC %.4f deg) is %.1f deg below the horizon - not taken as the target.", ra,
                  dec, -altitude);
        return;
    }
    LOGF_INFO("GoTo sent to the mount (RA %.4fh, DEC %.4f deg) - this is the target now, it will be verified and refined "
              "after the slew.",
              ra, dec);
    m_client->consumePiFinderTargetPending(); // an earlier push-to is superseded
    m_forwardAwaitingSync = false;
    if (m_repositionConfirmPending)
    {
        m_repositionConfirmPending = false;
        IUResetSwitch(&RepositionConfirmSP);
        RepositionConfirmSP.s = IPS_IDLE;
        IDSetSwitch(&RepositionConfirmSP, nullptr);
    }
    m_externalSlewInProgress = false;
    m_waitForNextGoto = false;
    m_correctState = CorrectState::IDLE;
    setTargetSource(TARGET_SOURCE_MOUNT);
    setMountRejectWarning(false, ""); // fresh attempt - any old warning no longer applies
    m_lastForwardedRA = ra;
    m_lastForwardedDec = dec;
    m_correctTargetRA = ra;
    m_correctTargetDec = dec;
    setOriginalTarget(ra, dec);
    m_settleRetriesRemaining = MAX_SETTLE_RETRIES;
    m_foreignGotoSettling = true;
    m_foreignGotoSeenEpoch = nowEpochSeconds();
    m_forwardState = ForwardState::SLEWING;
    notifyPiFinderOfReposition(ra, dec); // PiFinder shows the same target from the start
}

// A GoTo the user triggered through the Bridge itself. Without this it ran outside the state machines: a few seconds after
// sending it, reposition detection took the Bridge's own slew for somebody else's movement, made the landing position the new
// target and stayed there (found 2026-11-27, "Goto to Target" ended 14' beside the target).
void PiFinderMountBridge::refineOwnGoto(double ra, double dec)
{
    m_externalSlewInProgress = false;
    if (m_repositionConfirmPending)
    {
        m_repositionConfirmPending = false;
        IUResetSwitch(&RepositionConfirmSP);
        RepositionConfirmSP.s = IPS_IDLE;
        IDSetSwitch(&RepositionConfirmSP, nullptr);
    }
    if (BridgeModeS[MODE_GOTO_FORWARD].s == ISS_ON)
    {
        m_lastForwardedRA = ra;
        m_lastForwardedDec = dec;
        m_settleRetriesRemaining = MAX_SETTLE_RETRIES;
        m_foreignGotoSettling = true; // wait until the mount stands still, as for any other GoTo
        m_foreignGotoSeenEpoch = nowEpochSeconds();
        m_forwardState = ForwardState::SLEWING;
    }
    else if (BridgeModeS[MODE_AUTO_CORRECT].s == ISS_ON && CorrectionActionS[ACTION_GOTO].s == ISS_ON)
    {
        m_correctTargetRA = ra;
        m_correctTargetDec = dec;
        m_correctSettleRetriesRemaining = MAX_SETTLE_RETRIES;
        m_correctState = CorrectState::SLEWING;
    }
}

void PiFinderMountBridge::endRefining(bool stopped)
{
    const bool forwardBusy = m_forwardState == ForwardState::SLEWING || m_forwardState == ForwardState::SETTLING;
    const bool correctBusy = m_correctState == CorrectState::SLEWING || m_correctState == CorrectState::SETTLING;
    m_forwardAwaitingSync = false;
    if (!forwardBusy && !correctBusy)
        return;

    if (stopped)
    {
        m_waitForNextGoto = true;
        LOG_WARN("Stop sent to the mount - the Mount Bridge will not move it again until the next GoTo. The position where "
                 "the scope stopped is taken over.");
    }
    else
        LOG_WARN("The mount is moved with its direction buttons - no further refining. The position where the scope ends up "
                 "is taken over.");
    double mountRA, mountDec;
    setPositioningResult(PositioningResult::NONE, 0.0);
    if (stopped && !std::isnan(m_lastForwardedRA) && !std::isnan(m_lastForwardedDec) && m_client->getMountRADE(mountRA, mountDec))
    {
        const double off = angularSeparationArcmin(mountRA, mountDec, m_lastForwardedRA, m_lastForwardedDec);
        if (off > DriftThresholdN[0].value)
            setPositioningResult(PositioningResult::OFF_TARGET, off);
    }
    m_foreignGotoSettling = false;
    if (forwardBusy)
        m_forwardState = ForwardState::HOLDING;
    m_correctState = CorrectState::IDLE;
    // Same path as any movement without a command: wait until it stands still and PiFinder has a fresh solve, then take over.
    m_externalSlewInProgress = true;
    m_externalMoveWasSync = false;
    m_externalSettleTicksRemaining = SETTLE_TICKS;
}

void PiFinderMountBridge::handleGotoForward()
{
    keepPiFinderAwake();

    double targetRA, targetDec;
    bool hasTarget = m_client->getPiFinderTargetRADE(targetRA, targetDec);

    // Same reasoning and threshold as httpGetPiFinderFreshCamPosition()'s
    // own guard above (see its comment) - this is a second, independent
    // path (PiFinder's own TARGET_EOD_COORD mirror, not /api/status) that
    // can also feed a genuinely-new-target adoption unchecked. A stale
    // RA0/Dec0 sitting in that property from well before this run (e.g. an
    // old, never-pushed-to default) getting misread as a fresh push-to
    // event would otherwise forward it exactly like a real one.
    // Said once when the target arrives there, not on every tick: PiFinder LX200's TARGET_EOD_COORD sits at 0/0 for as long as
    // no push-to target was set, and the warning filled the INDI log (found 2026-11-29, HowTo video session on the UTM).
    if (hasTarget && std::abs(targetRA) < 0.05 && std::abs(targetDec) < 0.05)
    {
        if (!m_targetAtOriginWarned)
            LOGF_WARN("PiFinder's target is suspiciously close to RA0/Dec0 (RA=%.4fh, DEC=%.4f deg) - "
                      "treating as no genuine target rather than forwarding it (said once until the target changes).",
                      targetRA, targetDec);
        m_targetAtOriginWarned = true;
        hasTarget = false;
    }
    else
        m_targetAtOriginWarned = false;

    switch (m_forwardState)
    {
        case ForwardState::IDLE:
        {
            if (!hasTarget)
            {
                m_forwardAwaitingSync = false;
                return;
            }

            if (consumeGenuinePiFinderTargetPending(targetRA, targetDec))
                m_forwardAwaitingSync = true;

            if (!m_forwardAwaitingSync)
            {
                // No genuinely new Goto *event* since we started watching
                // (a BridgeMode switch, or a driver restart while this mode
                // was already active) - see consumePiFinderTargetPending()'s
                // own header comment for why this is event-based, not a
                // value comparison. Whatever target is already sitting here
                // is presumed stale/already acted on, not something to
                // blindly re-fire (found live 2026-08-09: turning Goto-
                // Forward on immediately re-slewed to the last-held target -
                // an earlier value-comparison approach here couldn't
                // reliably tell "stale" apart from "new").
                //
                // Still move to HOLDING rather than staying IDLE forever:
                // found live (2026-08-08) that a driver restart while
                // Goto-Forward was already active and holding a target left
                // the state machine permanently stuck in IDLE - nothing
                // "new" ever arrived, so drift went uncorrected indefinitely
                // (Altair drifted to 3.3' with no correction). HOLDING does
                // not fire anything on this tick either (no Goto here), but
                // from the *next* tick on it both actively re-checks drift/
                // threshold (self-correcting via the existing settle logic)
                // and applies this exact same pending-flag check itself, so
                // a subsequent genuinely new target still fires immediately.
                m_lastForwardedRA = targetRA;
                m_lastForwardedDec = targetDec;
                // Found live (2026-09-03): this recovery path left
                // OriginalTargetNP unset (still its 0/0 INDI default) across
                // a restart, because setOriginalTarget() was only called at
                // genuinely-new-target sites - not here. Every later "Held
                // target drifted - synced and re-issued" cycle then re-
                // anchored m_lastForwardedRA/Dec to PiFinder's own noisy
                // solve with nothing left comparing against a fixed true
                // target, so a real slow walk-off (confirmed visually in
                // Stellarium the same session) went completely undetected by
                // ORIGINAL_TARGET_DRIFT. Same "best available baseline"
                // reasoning as the Fall-4 NaN-guard above (line ~984) -
                // guarded so a legitimately already-tracked original target
                // from before the restart is never clobbered.
                if (std::isnan(m_originalTargetRA_J2000) || std::isnan(m_originalTargetDec_J2000))
                    setOriginalTarget(targetRA, targetDec);
                m_forwardState = ForwardState::HOLDING;
                return;
            }

            // #227 root-cause fix (2026-08-19): always Sync the mount to
            // PiFinder's actual current position before computing/sending
            // the Goto - see syncMountToPiFinderPosition()'s header comment.
            // If PiFinder has no fresh solve yet, m_forwardAwaitingSync stays
            // true and this is retried next tick using whatever target is
            // then current, instead of either firing blind or dropping the
            // user's target selection.
            if (!syncMountToPiFinderPosition())
                break;

            {
                double mountRA, mountDec;
                applySlewRateForDrift(m_client->getMountRADE(mountRA, mountDec)
                                          ? angularSeparationArcmin(targetRA, targetDec, mountRA, mountDec)
                                          : SLEW_RATE_LOG_MAX_ARCMIN); // unknown - assume far, safe default
            }
            if (sendMountCoordsSafe(targetRA, targetDec, "TRACK"))
            {
                LOGF_INFO("New PiFinder target (RA %.4fh, DEC %.4f deg) - forwarded Goto to mount.",
                          targetRA, targetDec);
                setTargetSource(TARGET_SOURCE_PIFINDER);
                m_waitForNextGoto = false;
                setMountRejectWarning(false, ""); // fresh attempt - any old warning no longer applies
                m_lastForwardedRA = targetRA;
                m_lastForwardedDec = targetDec;
                setOriginalTarget(targetRA, targetDec); // genuinely new target - a real forwarded Goto
                m_settleRetriesRemaining = MAX_SETTLE_RETRIES;
                m_forwardAwaitingSync = false;
                m_forwardState = ForwardState::SLEWING;
            }
            else
            {
                LOG_ERROR("Failed to forward Goto to mount.");
            }
            break;
        }

        case ForwardState::SLEWING:
        {
            // Mirrors CorrectState::SLEWING's IPS_BUSY (#170) - lets the GUI
            // tell "actively slewing/correcting" apart from "holding", same
            // signal Auto-correct already gives. Previously left whatever
            // TimerHit's baseline drift computation set here (found live
            // 2026-08-08: the GUI caption for Goto-Forward was a static
            // string regardless of state - couldn't distinguish this from
            // "holding, drift exceeded").
            DriftStatusNP.s = IPS_BUSY;
            IDSetNumber(&DriftStatusNP, nullptr);
            if (m_foreignGotoSettling)
            {
                const double now = nowEpochSeconds();
                if (m_client->isMountSlewing() || now - m_foreignGotoSeenEpoch < FOREIGN_GOTO_STILL_SEC ||
                    now - m_lastMountMotionEpoch < FOREIGN_GOTO_STILL_SEC)
                    break;
                m_foreignGotoSettling = false;
            }
            if (!m_client->isMountSlewing())
            {
                m_settleTicksRemaining = SETTLE_TICKS;
                m_freshnessWaitTicksRemaining = MAX_FRESHNESS_WAIT_TICKS;
                m_forwardState = ForwardState::SETTLING;
                LOG_INFO("Mount finished slewing - waiting for a fresh PiFinder solve to verify arrival.");
            }
            break;
        }

        case ForwardState::SETTLING:
        {
            std::string rejectMsg;
            if (m_client->mountRejectedLastCoords(rejectMsg))
            {
                LOGF_WARN("Mount refused the Goto (%s) - likely an elevation or cable-wrap/axis limit, not just"
                          " settling. Not retrying the same command - now holding.",
                          rejectMsg.empty() ? "no message from driver" : rejectMsg.c_str());
                setMountRejectWarning(true, rejectMsg.empty() ? "Mount refused the Goto (no message from driver)" : rejectMsg);
                m_waitForNextGoto = true;
                m_forwardState = ForwardState::HOLDING;
                break;
            }
            // Deliberately NOT clearing the warning just because *this tick*
            // saw no new rejection - mountRejectedLastCoords() is
            // consume-on-read, so it reads false on every tick after the one
            // that actually caught it. Clearing here would erase the warning
            // one tick after showing it, before a human ever sees it. Only
            // cleared below on a genuinely confirmed-good arrival.

            if (m_settleTicksRemaining > 0)
            {
                --m_settleTicksRemaining;
                break;
            }

            double piRA, piDec;
            const bool haveFreshCamPosition = fetchFreshPiFinderPosition(SolveFreshnessMaxAgeN[0].value, textOf(SettingsT[PIFINDER_HTTP_HOST]), piRA, piDec);
            if (!haveFreshCamPosition)
            {
                // PiFinder hasn't produced a real camera solve since arrival
                // yet - see the header comment on m_freshnessWaitTicksRemaining.
                // Keep waiting rather than verifying/correcting off a guess.
                // #227 follow-up (2026-08-19): this now also covers the case
                // where the *last* solve was fresh-and-CAM but the position
                // read separately (e.g. via LX200) had already moved past it
                // via IMU interpolation by the time we read it - position and
                // freshness/source guarantee now always come from the same
                // atomic snapshot, see httpGetPiFinderFreshCamPosition().
                if (--m_freshnessWaitTicksRemaining <= 0)
                {
                    LOG_WARN("Gave up waiting for a fresh PiFinder solve after arrival - resuming normal holding.");
                    m_forwardState = ForwardState::HOLDING;
                }
                // Same reasoning as HOLDING's own freshness gate below - don't
                // leave DriftStatusNP silently at whatever it last was (e.g. a
                // BUSY left over from the SLEWING state just before this) while
                // arrival still can't be verified.
                DriftStatusNP.s = IPS_IDLE;
                IDSetNumber(&DriftStatusNP, nullptr);
                break;
            }

            double mountRA, mountDec;
            if (!m_client->getMountRADE(mountRA, mountDec))
            {
                m_forwardState = ForwardState::IDLE;
                break;
            }

            const double drift = angularSeparationArcmin(piRA, piDec, mountRA, mountDec);
            const double threshold = DriftThresholdN[0].value;
            DriftStatusN[0].value = drift;
            DriftStatusNP.s = (drift > threshold) ? IPS_ALERT : IPS_OK;
            IDSetNumber(&DriftStatusNP, nullptr);

            if (!mountArrivedWhereSent(m_lastForwardedRA, m_lastForwardedDec, mountRA, mountDec))
            {
                m_waitForNextGoto = true;
                m_forwardState = ForwardState::HOLDING;
            }
            else if (drift > MaxSyncDriftN[0].value)
            {
                // See MaxSyncDriftNP's header comment - a residual this
                // large is almost certainly a bad/outlier solve, not a
                // plausible alignment-model error. Don't Sync off it; hold
                // and keep re-checking on the next fresh solve instead.
                LOGF_WARN("Residual %.1f arcmin exceeds the auto-Sync sanity limit (%.1f) - not syncing,"
                          " will re-check on the next fresh solve.",
                          drift, MaxSyncDriftN[0].value);
                setPositioningResult(PositioningResult::GAVE_UP, drift);
                m_waitForNextGoto = true;
                m_forwardState = ForwardState::HOLDING;
            }
            else if ((drift > threshold ||
                      (!std::isnan(m_lastForwardedRA) && !std::isnan(m_lastForwardedDec) &&
                       angularSeparationArcmin(piRA, piDec, m_lastForwardedRA, m_lastForwardedDec) > threshold)) &&
                     m_settleRetriesRemaining > 0)
            {
                // The second condition: mount and PiFinder can agree while both are beside the target (seen live 2026-11-27,
                // "OFF TARGET" with two of three attempts unused).
                // The mount already physically arrived via the Goto above,
                // but a residual this size usually means its own model was
                // slightly off at this sky position - Sync corrects that
                // model with PiFinder's more precise solve, then re-issuing
                // the Goto (now benefiting from the corrected model) should
                // land closer. Keep refining until within threshold or the
                // retry budget (MAX_SETTLE_RETRIES) runs out - unbounded
                // retries would chase solve noise forever if the residual
                // never actually clears.
                // #747 §6: where the driver keeps an alignment model (landingCorrectionWithoutSync()), a Sync here added one
                // model point per target and the model contradicted itself (#744); there the GoTo is shifted instead (measured,
                // §2 item 7). Only this arrival refinement: the holding correction and Auto-correct keep the Sync (not measured).
                --m_settleRetriesRemaining;
                const bool withoutSync = landingCorrectionWithoutSync() && !std::isnan(m_lastForwardedRA) &&
                                         !std::isnan(m_lastForwardedDec);
                if (withoutSync)
                {
                    applySlewRateForDrift(drift);
                    if (!sendShiftedGoto(m_lastForwardedRA, m_lastForwardedDec, piRA, piDec))
                    {
                        LOG_ERROR("Failed to send the shifted Goto to the mount.");
                        m_forwardState = ForwardState::IDLE;
                        break;
                    }
                }
                else
                {
                    if (!sendMountCoordsSafe(piRA, piDec, "SYNC"))
                    {
                        LOG_ERROR("Failed to send verification sync to mount.");
                        m_forwardState = ForwardState::IDLE;
                        break;
                    }
                    applySlewRateForDrift(drift);
                    if (!sendMountCoordsSafe(m_lastForwardedRA, m_lastForwardedDec, "TRACK"))
                    {
                        LOG_ERROR("Failed to re-issue Goto to mount after sync.");
                        m_forwardState = ForwardState::IDLE;
                        break;
                    }
                }
                LOGF_INFO("Arrival verified by PiFinder solve: mount/PiFinder %.1f arcmin, PiFinder/target %.1f arcmin (threshold "
                          "%.1f) - %s (%d attempt(s) left).",
                          drift, angularSeparationArcmin(piRA, piDec, m_lastForwardedRA, m_lastForwardedDec), threshold,
                          withoutSync ? "sent a shifted Goto, no Sync" : "synced and re-issued Goto", m_settleRetriesRemaining);
                m_forwardState = ForwardState::SLEWING;
            }
            else
            {
                // Mount and PiFinder agreeing is not enough: both may be somewhere else than the GoTo asked for (seen
                // 2026-11-27: "on target" with both 103 degrees away). "On target" needs PiFinder on that target too.
                const double offTarget = (std::isnan(m_lastForwardedRA) || std::isnan(m_lastForwardedDec))
                                             ? 0.0
                                             : angularSeparationArcmin(piRA, piDec, m_lastForwardedRA, m_lastForwardedDec);
                PositioningResult result = PositioningResult::ON_TARGET;
                if (drift > threshold)
                {
                    result = PositioningResult::GAVE_UP;
                    LOGF_WARN("Gave up refining after %d attempt(s): residual %.1f arcmin still exceeds threshold %.1f - no further "
                              "movement until the next GoTo.",
                              MAX_SETTLE_RETRIES, drift, threshold);
                }
                else
                {
                    if (offTarget > threshold)
                    {
                        result = PositioningResult::OFF_TARGET;
                        LOGF_WARN("Not on target after %d attempt(s): mount and PiFinder agree (%.1f arcmin), but PiFinder is %.1f arcmin "
                                  "from the GoTo target (threshold %.1f) - no further movement until the next GoTo. Check the "
                                  "mount's alignment model.",
                                  MAX_SETTLE_RETRIES, drift, offTarget, threshold);
                    }
                    else
                        LOGF_INFO("Arrival verified by PiFinder solve: residual %.1f arcmin, within threshold %.1f - now holding.",
                                  drift, threshold);
                    setMountRejectWarning(false, "");
                }
                // "Gave up": mount and PiFinder are apart. Otherwise the number is PiFinder's distance from the target.
                setPositioningResult(result, result == PositioningResult::GAVE_UP ? drift : offTarget);
                if (result != PositioningResult::ON_TARGET)
                    m_waitForNextGoto = true; // all attempts used: the same Goto again would land in the same place
                m_forwardState = ForwardState::HOLDING;
            }
            break;
        }

        case ForwardState::HOLDING:
        {
            // A new push-to target always takes priority over continuing to
            // hold the old one - same pending-event check as IDLE (see
            // consumePiFinderTargetPending()'s header comment).
            if (hasTarget)
            {
                if (consumeGenuinePiFinderTargetPending(targetRA, targetDec))
                    m_forwardAwaitingSync = true;

                if (m_forwardAwaitingSync)
                {
                    // Same #227 root-cause fix as IDLE above - always Sync to
                    // PiFinder's current position before forwarding a new
                    // target, retrying next tick (still holding the old
                    // target in the meantime) if no fresh solve is available
                    // yet.
                    if (!syncMountToPiFinderPosition())
                        break;

                    {
                        double mountRA, mountDec;
                        applySlewRateForDrift(m_client->getMountRADE(mountRA, mountDec)
                                                  ? angularSeparationArcmin(targetRA, targetDec, mountRA, mountDec)
                                                  : SLEW_RATE_LOG_MAX_ARCMIN);
                    }
                    if (sendMountCoordsSafe(targetRA, targetDec, "TRACK"))
                    {
                        LOGF_INFO("New PiFinder target (RA %.4fh, DEC %.4f deg) while holding - forwarded Goto to mount.",
                                  targetRA, targetDec);
                        setTargetSource(TARGET_SOURCE_PIFINDER);
                        m_waitForNextGoto = false;
                        setMountRejectWarning(false, ""); // fresh attempt - any old warning no longer applies
                        m_lastForwardedRA = targetRA;
                        m_lastForwardedDec = targetDec;
                        setOriginalTarget(targetRA, targetDec); // genuinely new target - a real forwarded Goto
                        m_settleRetriesRemaining = MAX_SETTLE_RETRIES;
                        m_forwardAwaitingSync = false;
                        m_forwardState = ForwardState::SLEWING;
                    }
                    else
                    {
                        LOG_ERROR("Failed to forward Goto to mount.");
                    }
                    break;
                }
            }

            // If our own last correction is still physically executing,
            // skip this tick entirely - found live (2026-08-08): without
            // this, re-checking on the very next 2s poll tick could either
            // stack a new Sync+Goto on top of one still in flight, or read
            // piRA/mountRA mid-motion (transitional positions), teaching
            // the mount's model a bogus association via Sync. No fixed
            // settle-tick delay here (that was for verifying an uncertain
            // *new arrival* after a real slew, see SETTLING above) - a
            // continuous holding-correction is to a target we already
            // trust, so just wait for the mount to actually report done.
            if (m_client->isMountSlewing())
            {
                DriftStatusNP.s = IPS_BUSY;
                IDSetNumber(&DriftStatusNP, nullptr);
                break;
            }

            {
                std::string rejectMsg;
                if (m_client->mountRejectedLastCoords(rejectMsg))
                {
                    LOGF_WARN("Mount refused the correction (%s) - likely an elevation or cable-wrap/axis limit."
                              " Not retrying the same command this tick.",
                              rejectMsg.empty() ? "no message from driver" : rejectMsg.c_str());
                    setMountRejectWarning(true, rejectMsg.empty() ? "Mount refused the correction (no message from driver)" : rejectMsg);
                    break;
                }
                // Same reasoning as SETTLING above - not cleared here, only
                // on a genuinely confirmed-good drift check below.
            }

            // Still the same held target - watch for it drifting past
            // Threshold (e.g. ordinary mount tracking imperfection) and
            // correct exactly like SETTLING does, just re-triggerable
            // indefinitely instead of only right after arrival. Same
            // freshness gate as everywhere else - never correct off a
            // guessed/stale position.
            //
            // #227 follow-up (2026-08-19): this is the loop that was
            // actually oscillating live ("PiFinder overshoots, mount pulls
            // back and forth") - the mount had genuinely reached the real
            // target correctly, but the *separately* fetched PiFinder
            // position (old getPiFinderRADE(), a plain LX200 read with no
            // freshness/source info of its own) could already reflect IMU
            // interpolation applied *after* the last confirmed-fresh CAM
            // solve, dragging an already-correct mount away from a real
            // target toward an unverified guess. Now uses one atomic
            // snapshot for both the freshness/source guarantee and the
            // position value - see httpGetPiFinderFreshCamPosition().
            double piRA, piDec;
            const bool haveFreshCamPosition = fetchFreshPiFinderPosition(SolveFreshnessMaxAgeN[0].value, textOf(SettingsT[PIFINDER_HTTP_HOST]), piRA, piDec);
            if (!haveFreshCamPosition)
            {
                // Found live 2026-09-06: this used to just break here, leaving
                // DriftStatusNP at whatever it last was (e.g. IPS_OK, drift
                // 0.0') - once PiFinder's own solve feed stopped updating (see
                // test_tools/pifinder_truth_injector.py's port-detection bug,
                // basic-memory pifinder-stellarmate/00089 sec. 8), the GUI kept
                // showing "Holding target - drift 0.0' within 5'" indefinitely,
                // looking converged when nothing had been verified in minutes.
                // IPS_IDLE is otherwise unused for DriftStatusNP here (OK/ALERT
                // are a verified reading, BUSY an in-flight correction) -
                // republished every tick while stale so it's never left
                // silently unpublished, same as every other state below.
                DriftStatusNP.s = IPS_IDLE;
                IDSetNumber(&DriftStatusNP, nullptr);
                m_holdReason = "Waiting for a fresh PiFinder solve";
                break;
            }

            double mountRA, mountDec;
            if (!m_client->getMountRADE(mountRA, mountDec))
            {
                m_holdReason = "The mount's position cannot be read";
                break;
            }

            const double drift = angularSeparationArcmin(piRA, piDec, mountRA, mountDec);
            const double threshold = DriftThresholdN[0].value;
            DriftStatusN[0].value = drift;
            DriftStatusNP.s = (drift > threshold) ? IPS_ALERT : IPS_OK;
            IDSetNumber(&DriftStatusNP, nullptr);

            // Found live (2026-09-03): `drift` above only catches the mount
            // and PiFinder *disagreeing* with each other - it stays small
            // when both have quietly wandered from the actually-requested
            // object together (this file's own correction below re-anchored
            // to piRA/piDec every cycle, so mount and PiFinder always agreed
            // with EACH OTHER even as they drifted from the true target -
            // see ORIGINAL_TARGET_DRIFT's own header comment). Checking that
            // too - not just tactical `drift` - is what makes this the
            // "hold the object, no matter what" correction the user actually
            // wants, not just an internal mount/PiFinder consistency check.
            // Safe to auto-correct on this signal alone, unlike a tactical
            // mount/PiFinder disagreement: any *external* reposition already
            // shows up as tactical `drift` first and is intercepted by
            // handleRepositionDetection()'s Fall-4 (REPOSITION_CONFIRM)
            // before this function ever runs, so by construction, reaching
            // here with mount/PiFinder still agreeing is always OUR OWN
            // accumulated correction noise, never someone else's move.
            double heldRA = piRA, heldDec = piDec;
            const bool haveOriginalTarget = getOriginalTargetJNow(heldRA, heldDec);
            const double originalTargetDrift = haveOriginalTarget
                ? angularSeparationArcmin(piRA, piDec, heldRA, heldDec)
                : 0.0;

            if (drift <= threshold && originalTargetDrift <= threshold)
            {
                setMountRejectWarning(false, "");
                break;
            }
            if (mountResting())
            {
                m_holdReason = "The mount is parked or at home: the Bridge leaves it alone";
                break;
            }
            if (ownAlignment())
            {
                m_holdReason = "The mount has its own alignment: not corrected on its own";
                break;
            }
            if (m_waitForNextGoto)
            {
                m_holdReason = "The Bridge moves nothing until the next GoTo";
                break;
            }

            // Found live (2026-09-05/06): this sanity cap only ever checked
            // `drift` (mount vs PiFinder disagreement) - but mount and
            // PiFinder can perfectly agree with EACH OTHER while both are
            // correctly, currently pointed somewhere completely different
            // from a stale/wrong ORIGINAL_TARGET (e.g. inherited across a
            // driver restart from PiFinder's own not-yet-corrected
            // TARGET_EOD_COORD, or an earlier accidental push-to). That
            // case has `drift` near zero but `originalTargetDrift` in the
            // thousands of arcmin, sailed straight through this check, and
            // the driver then genuinely slewed the mount there with zero
            // warning or refusal - reproduced live, twice, the same night.
            // Guard on whichever of the two is larger - the sanity cap's
            // whole point is "never re-point this far without a human
            // confirming it," and that applies exactly as much to a bad
            // held target as to raw mount/PiFinder disagreement.
            const double worstDrift = std::max(drift, originalTargetDrift);
            if (worstDrift > MaxSyncDriftN[0].value)
            {
                m_holdReason = "Not correcting: " + distanceText(worstDrift) +
                               (originalTargetDrift >= drift ? " from the Push-To" : " between mount and PiFinder") +
                               ", more than the automatic limit of " + distanceText(MaxSyncDriftN[0].value);
                // See MaxSyncDriftNP's header comment - stay in HOLDING and
                // keep watching rather than syncing off a likely-bad solve.
                // Rate-limited (see m_lastMaxSyncDriftWarnTime's own comment) -
                // this re-evaluates every fresh solve, which would otherwise
                // spam the log every ~1-2s for as long as the condition
                // persists without adding new information.
                const long now = time(nullptr);
                if (now - m_lastMaxSyncDriftWarnTime >= REPEAT_WARNING_SEC)
                {
                    m_lastMaxSyncDriftWarnTime = now;
                    LOGF_WARN("Push-To: drifted %.1f arcmin (tactical %.1f, from-original %.1f), exceeding the"
                              " auto-Sync sanity limit (%.1f) - not syncing, will re-check on the next fresh solve.",
                              worstDrift, drift, originalTargetDrift, MaxSyncDriftN[0].value);
                }
                break;
            }

            applySlewRateForDrift(drift);
            if (!sendMountCoordsSafe(piRA, piDec, "SYNC"))
            {
                m_holdReason = "The mount did not accept the correction";
                LOG_ERROR("Failed to send verification sync to mount while holding.");
                break;
            }
            // Found live (2026-09-01, basic-memory pifinder-stellarmate/00106):
            // this used to Track back to piRA/piDec - the position just
            // Synced to - which is a no-op (Sync says "you are HERE", Track
            // to the same value says "go HERE"). That was a deliberate fix
            // at the time for a real oscillation bug (git history), but it
            // means this "correction" never actually moves anything back
            // toward the requested object. Confirmed live 2026-09-03: over a
            // 17-minute stress run this let the true target visibly walk out
            // of the eyepiece/camera center - PiFinder's optical axis is
            // physically aligned with it, see docs/concepts/
            // coordinate_pipeline_reference.md - because every cycle
            // re-anchored "the target" to wherever it had already drifted
            // to, instead of pulling it back.
            //
            // Now re-precesses the fixed OriginalTargetNP (getOriginalTargetJNow())
            // and Tracks back to *that*, routed through the same bounded-
            // retry SLEWING/SETTLING convergence machinery a fresh Goto
            // already uses below (m_settleRetriesRemaining caps the attempts,
            // and SETTLING only retries after isMountSlewing()==false plus a
            // fresh solve). That gating - not avoiding an exact target value -
            // is what actually prevents the old oscillation: a real mount
            // rarely lands on an exactly-precise RA/Dec, so chasing one with
            // no settle-gate and no retry budget re-triggered every tick
            // forever. Falls back to piRA/piDec (the old behavior) if no
            // original target has been recorded yet - should not happen
            // after the OriginalTargetNP restart-recovery fix, but a safe
            // default rather than tracking uninitialized fields. heldRA/
            // heldDec were already computed above, alongside
            // originalTargetDrift.
            if (!sendMountCoordsSafe(heldRA, heldDec, "TRACK"))
            {
                m_holdReason = "The mount did not accept the correction";
                LOG_ERROR("Failed to re-issue Goto to mount while holding.");
                break;
            }
            m_lastForwardedRA = heldRA;
            m_lastForwardedDec = heldDec;
            // Found live (2026-09-01, basic-memory pifinder-stellarmate/00105):
            // the Sync just above moves the mount's own reported position -
            // without this, handleRepositionDetection()'s Fall-2 onset check
            // (which runs BEFORE this function every tick, comparing the
            // mount's current position against m_lastPolledMountRA/Dec from
            // the previous tick) reads the post-Sync jump on the *next* tick,
            // sees a change that looks exactly like an unexplained external
            // move, and misclassifies our own correction as "external
            // control detected" - a self-inflicted false positive, not real
            // drift. Updating the baseline here to the position we just
            // synced to closes that gap.
            m_lastPolledMountRA = piRA;
            m_lastPolledMountDec = piDec;
            m_lastPolledMountTime = time(nullptr);
            m_settleRetriesRemaining = MAX_SETTLE_RETRIES;
            m_forwardState = ForwardState::SLEWING;
            LOGF_INFO("Drift from the Push-To (mount/PiFinder %.1f', original-target %.1f' - threshold %.1f) -"
                      " synced and re-issued Goto back to the true original target to recenter it.",
                      drift, originalTargetDrift, threshold);
            break;
        }
    }
}

void PiFinderMountBridge::handleAutoCorrectGoto(bool exceeded, double piRA, double piDec, double drift, double threshold)
{
    switch (m_correctState)
    {
        case CorrectState::IDLE:
        {
            if (!exceeded)
                return;

            if (!isPiFinderSolveFresh(SolveFreshnessMaxAgeN[0].value, textOf(SettingsT[PIFINDER_HTTP_HOST])))
            {
                DriftStatusNP.s = IPS_ALERT;
                LOGF_DEBUG(
                    "Drift %.1f arcmin exceeded threshold, but PiFinder's position isn't backed by a solve "
                    "within the last %.1fs - skipping correction.",
                    drift, SolveFreshnessMaxAgeN[0].value);
                return;
            }

            DriftStatusNP.s = IPS_BUSY;
            applySlewRateForDrift(drift);
            if (sendMountCoordsSafe(piRA, piDec, "TRACK"))
            {
                LOGF_INFO("Drift %.1f arcmin exceeded threshold - sent Goto to mount.", drift);
                m_correctTargetRA = piRA;
                m_correctTargetDec = piDec;
                m_correctSettleRetriesRemaining = MAX_SETTLE_RETRIES;
                m_correctState = CorrectState::SLEWING;
                setMountRejectWarning(false, ""); // fresh attempt - any old warning no longer applies
            }
            else
            {
                LOG_ERROR("Failed to send correction to mount.");
            }
            break;
        }

        case CorrectState::SLEWING:
        {
            // A Goto correction takes far longer than one poll tick to
            // complete, and "drift still exceeds threshold" stays true for
            // the whole time the mount is slewing toward it - stay BUSY and
            // just wait for it to finish rather than re-issuing (which most
            // mount drivers handle by aborting the in-progress slew and
            // starting over).
            DriftStatusNP.s = IPS_BUSY;
            if (!m_client->isMountSlewing())
            {
                m_correctSettleTicksRemaining = SETTLE_TICKS;
                m_correctFreshnessWaitTicksRemaining = MAX_FRESHNESS_WAIT_TICKS;
                m_correctState = CorrectState::SETTLING;
                LOG_INFO("Auto-correct Goto finished slewing - waiting for a fresh PiFinder solve to verify arrival.");
            }
            break;
        }

        case CorrectState::SETTLING:
        {
            DriftStatusNP.s = IPS_BUSY;

            {
                std::string rejectMsg;
                if (m_client->mountRejectedLastCoords(rejectMsg))
                {
                    LOGF_WARN("Mount refused the auto-correct Goto (%s) - likely an elevation or"
                              " cable-wrap/axis limit, not just settling. Not retrying the same command -"
                              " resuming normal monitoring.",
                              rejectMsg.empty() ? "no message from driver" : rejectMsg.c_str());
                    setMountRejectWarning(true, rejectMsg.empty() ? "Mount refused the auto-correct Goto (no message from driver)" : rejectMsg);
                    m_correctState = CorrectState::IDLE;
                    break;
                }
                // Same reasoning as ForwardState::SETTLING above - not
                // cleared here, only on a genuinely confirmed-good residual
                // check below.
            }

            if (m_correctSettleTicksRemaining > 0)
            {
                --m_correctSettleTicksRemaining;
                break;
            }

            if (!isPiFinderSolveFresh(SolveFreshnessMaxAgeN[0].value, textOf(SettingsT[PIFINDER_HTTP_HOST])))
            {
                // See m_freshnessWaitTicksRemaining's comment on ForwardState
                // - same reasoning applies here: trusting an IMU-interpolated
                // "arrival" position would Sync the mount to a guessed
                // position instead of a verified one.
                if (--m_correctFreshnessWaitTicksRemaining <= 0)
                {
                    LOG_WARN("Gave up waiting for a fresh PiFinder solve after auto-correct Goto - resuming normal monitoring.");
                    m_correctState = CorrectState::IDLE;
                }
                break;
            }

            // drift/threshold reflect this tick's freshly-computed
            // separation (passed in from TimerHit), i.e. the actual residual
            // now that the mount has stopped and PiFinder has a fresh solve.
            double arrivedRA, arrivedDec;
            if (m_client->getMountRADE(arrivedRA, arrivedDec) &&
                !mountArrivedWhereSent(m_correctTargetRA, m_correctTargetDec, arrivedRA, arrivedDec))
            {
                m_correctState = CorrectState::IDLE;
            }
            else if (drift > MaxSyncDriftN[0].value)
            {
                // See MaxSyncDriftNP's header comment - don't Sync off a
                // likely-bad solve; fall back to normal monitoring instead.
                LOGF_WARN("Auto-correct residual %.1f arcmin exceeds the auto-Sync sanity limit (%.1f) -"
                          " not syncing, resuming normal monitoring.",
                          drift, MaxSyncDriftN[0].value);
                setPositioningResult(PositioningResult::GAVE_UP, drift);
                m_waitForNextGoto = true;
                m_correctState = CorrectState::IDLE;
            }
            else if (drift > threshold && m_correctSettleRetriesRemaining > 0)
            {
                // The mount already physically arrived via the Goto above,
                // but a residual this size usually means its own alignment
                // model was slightly off at this sky position - blindly
                // re-issuing Goto to a corrected RA/Dec never fixes that (see
                // #170: drift kept climbing right back up after each
                // "correction"). Sync first to fix the model with PiFinder's
                // verified solve, then re-issue the Goto so it benefits from
                // the corrected model. Bounded so a genuinely noisy solve
                // can't loop forever chasing it.
                --m_correctSettleRetriesRemaining;
                if (!sendMountCoordsSafe(piRA, piDec, "SYNC"))
                {
                    LOG_ERROR("Failed to send verification sync to mount.");
                    m_correctState = CorrectState::IDLE;
                    break;
                }
                applySlewRateForDrift(drift);
                if (!sendMountCoordsSafe(m_correctTargetRA, m_correctTargetDec, "TRACK"))
                {
                    LOG_ERROR("Failed to re-issue Goto to mount after sync.");
                    m_correctState = CorrectState::IDLE;
                    break;
                }
                LOGF_INFO("Auto-correct arrival verified by PiFinder solve: residual %.1f arcmin exceeds threshold %.1f -"
                          " synced and re-issued Goto (%d attempt(s) left).",
                          drift, threshold, m_correctSettleRetriesRemaining);
                m_correctState = CorrectState::SLEWING;
            }
            else
            {
                if (drift > threshold)
                    LOGF_WARN("Auto-correct gave up refining after %d attempt(s): residual %.1f arcmin still exceeds threshold %.1f.",
                              MAX_SETTLE_RETRIES, drift, threshold);
                else
                {
                    LOGF_INFO("Auto-correct arrival verified by PiFinder solve: residual %.1f arcmin, within threshold %.1f.",
                              drift, threshold);
                    setMountRejectWarning(false, "");
                }
                setPositioningResult(drift > threshold ? PositioningResult::GAVE_UP : PositioningResult::ON_TARGET,
                                     drift > threshold || std::isnan(m_correctTargetRA) || std::isnan(m_correctTargetDec)
                                         ? drift
                                         : angularSeparationArcmin(piRA, piDec, m_correctTargetRA, m_correctTargetDec));
                if (drift > threshold)
                    m_waitForNextGoto = true;
                m_correctState = CorrectState::IDLE;
            }
            break;
        }
    }
}

// #191 PoC - see the header comment on MultiPointAlignSP and
// docs/concepts/mount_bridge_multistar_alignment.md for the full design
// this is a deliberately reduced slice of.
bool PiFinderMountBridge::gotoAlignPoint(size_t index)
{
    const double ra = m_alignPoints[index].first;
    const double dec = m_alignPoints[index].second;
    double mountRA, mountDec;
    applySlewRateForDrift(m_client->getMountRADE(mountRA, mountDec)
                               ? angularSeparationArcmin(ra, dec, mountRA, mountDec)
                               : SLEW_RATE_LOG_MAX_ARCMIN);
    // How low this slew may go: the horizon margin, or lower only as far as the mount already stands at the start.
    m_alignSlewFloorDeg = HORIZON_SAFETY_MARGIN_DEG;
    double startAltitude = 90.0;
    if (m_client->getMountRADE(mountRA, mountDec))
    {
        isAboveHorizon(mountRA, mountDec, startAltitude);
        m_alignSlewFloorDeg = std::min(m_alignSlewFloorDeg, startAltitude - 1.0);
    }
    if (!sendMountCoordsSafe(ra, dec, "TRACK"))
    {
        LOGF_ERROR("Multi-Point Alignment: failed to send Goto for point %zu/%zu (RA %.4fh, DEC %.4f deg).",
                   index + 1, m_alignPoints.size(), ra, dec);
        return false;
    }
    LOGF_INFO("Multi-Point Alignment: slewing to point %zu/%zu (RA %.4fh, DEC %.4f deg).",
              index + 1, m_alignPoints.size(), ra, dec);
    m_alignState = AlignState::SLEWING;
    // In an OnStep alignment the number counts stars, not candidates tried.
    AlignProgressN[ALIGN_POINT_INDEX].value = static_cast<double>(m_alignOnStep ? m_alignSyncedCount + 1 : index + 1);
    AlignProgressNP.s = IPS_BUSY;
    IDSetNumber(&AlignProgressNP, nullptr);
    const std::string &name = (index < m_alignPointNames.size()) ? m_alignPointNames[index] : std::string();
    IUSaveText(&AlignProgressT[ALIGN_CURRENT_NAME], name.c_str());
    AlignProgressTP.s = IPS_BUSY;
    IDSetText(&AlignProgressTP, nullptr);
    return true;
}

bool PiFinderMountBridge::fetchAlignmentCandidates(int count)
{
    const double radius = AlignConfigN[ALIGN_RADIUS].value;
    const double minAltitude = AlignConfigN[ALIGN_MIN_ALTITUDE].value;
    // nullptr for ALIGN_DIR_ANY (index 0) - matches
    // httpGetNearbyBrightStars()'s own "no direction param sent" contract.
    const char *direction = nullptr;
    if (AlignDirectionS[ALIGN_DIR_N].s == ISS_ON) direction = "N";
    else if (AlignDirectionS[ALIGN_DIR_E].s == ISS_ON) direction = "E";
    else if (AlignDirectionS[ALIGN_DIR_S].s == ISS_ON) direction = "S";
    else if (AlignDirectionS[ALIGN_DIR_W].s == ISS_ON) direction = "W";

    std::string error;
    const std::string piFinderHost = textOf(SettingsT[PIFINDER_HTTP_HOST]);
    const bool ok =
        httpGetNearbyBrightStars("http://" + piFinderHost + ":8080/api/nearby_bright_stars", radius, count, minAltitude,
                                  direction, m_alignPoints, m_alignPointNames, error) ||
        (nothingOn8080() && (httpGetNearbyBrightStars("http://" + piFinderHost + "/api/nearby_bright_stars", radius, count, minAltitude,
                                  direction, m_alignPoints, m_alignPointNames, error) ||
                                      (piFinderHostIsRemote(piFinderHost) && httpGetNearbyBrightStars("http://" + piFinderHost + ":8081/api/nearby_bright_stars", radius, count, minAltitude,
                                  direction, m_alignPoints, m_alignPointNames, error))));
    if (!ok)
    {
        LOGF_ERROR("Multi-Point Alignment: could not get candidate points from PiFinder (%s).", error.c_str());
        return false;
    }
    LOGF_INFO("Multi-Point Alignment: got %zu candidate point(s) from PiFinder (radius %.0f deg, "
              "min altitude %.0f deg%s%s).",
              m_alignPoints.size(), radius, minAltitude,
              direction ? ", direction " : "", direction ? direction : "");
    return true;
}

void PiFinderMountBridge::startMultiPointAlignment()
{
    if (m_alignState != AlignState::IDLE && m_alignState != AlignState::DONE)
    {
        LOG_WARN("Multi-Point Alignment: already running.");
        MultiPointAlignSP.s = IPS_ALERT;
        IDSetSwitch(&MultiPointAlignSP, nullptr);
        return;
    }
    if (!m_client->isReady())
    {
        LOG_ERROR("Multi-Point Alignment: PiFinder/mount not ready - cannot start.");
        MultiPointAlignSP.s = IPS_ALERT;
        IDSetSwitch(&MultiPointAlignSP, nullptr);
        return;
    }
    // OnStep builds a pointing model only inside an alignment of its own: there each Sync is one of its stars. Plain Syncs
    // outside one just move the mount's position.
    int maxStars = 0, star = 0, stars = 0;
    unsigned reading = 0;
    const bool onStepMount = m_client->hasOnStepAlignment();
    m_alignOnStep = onStepMount && m_onstep.progress(maxStars, star, stars, reading) && maxStars > 0;
    if (onStepMount && !m_alignOnStep)
        LOG_WARN("Multi-Point Alignment: the Bridge cannot read the OnStep controller (that needs the mount connected over the "
                 "network) - plain Syncs only, OnStep builds no model from them.");
    if (onStepMount && !m_alignOnStep && m_onstepAligning)
    {
        LOG_ERROR("Multi-Point Alignment: an alignment is running on the OnStep controller - finish or abort it there first. "
                  "Every Sync now would count as one of its stars.");
        MultiPointAlignSP.s = IPS_ALERT;
        IDSetSwitch(&MultiPointAlignSP, nullptr);
        return;
    }
    const bool resume = m_alignOnStep && star > 0 && stars > 0 && star <= stars;
    int wanted = static_cast<int>(AlignConfigN[ALIGN_COUNT].value);
    if (resume)
        wanted = stars;
    else if (m_alignOnStep && wanted > maxStars)
    {
        LOGF_WARN("Multi-Point Alignment: this OnStep takes at most %d stars.", maxStars);
        wanted = maxStars;
    }
    const int candidates = !m_alignOnStep ? wanted : (resume ? stars - star + 1 : wanted) + ONSTEP_SPARE_CANDIDATES;
    if (!fetchAlignmentCandidates(candidates))
    {
        MultiPointAlignSP.s = IPS_ALERT;
        IDSetSwitch(&MultiPointAlignSP, nullptr);
        return;
    }

    if (resume)
        LOGF_INFO("Multi-Point Alignment: continuing the alignment that is running on the OnStep controller at star %d of %d.",
                  star, stars);
    else if (m_alignOnStep)
        LOGF_INFO("Multi-Point Alignment: starting an OnStep alignment with %d star(s). OnStep takes the mount's present position "
                  "as its home position and replaces its alignment model.", wanted);
    else
        LOGF_INFO("Multi-Point Alignment: starting a %zu-point sequence (single solve per point, "
                  "Sync only - see #191).",
                  m_alignPoints.size());
    m_alignStarsWanted = wanted;
    m_alignPointIndex = 0;
    m_alignSyncedCount = resume ? static_cast<size_t>(star - 1) : 0;
    m_alignSyncedNamesList.clear();
    AlignProgressN[ALIGN_POINT_INDEX].value = 0;
    AlignProgressN[ALIGN_POINT_COUNT].value = m_alignOnStep ? wanted : static_cast<double>(m_alignPoints.size());
    AlignProgressN[ALIGN_POINT_SYNCED].value = static_cast<double>(m_alignSyncedCount);
    IUSaveText(&AlignProgressT[ALIGN_SYNCED_NAMES], "");
    m_client->beginOwnRun(); // its stars are no Target anybody asked for
    bool started;
    if (m_alignOnStep && !resume)
    {
        started = m_client->startOnStepAlignment(wanted);
        if (started)
        {
            m_alignStartSent = nowEpochSeconds();
            m_alignState = AlignState::STARTING;
            AlignProgressNP.s = IPS_BUSY;
            IDSetNumber(&AlignProgressNP, nullptr);
        }
        else
            LOG_ERROR("Multi-Point Alignment: could not start the alignment through the OnStep driver.");
    }
    else
        started = gotoAlignPoint(m_alignPointIndex);
    if (started)
    {
        MultiPointAlignSP.s = IPS_BUSY;
    }
    else
    {
        m_client->endOwnRun();
        m_alignState = AlignState::IDLE;
        MultiPointAlignSP.s = IPS_ALERT;
        AlignProgressNP.s = IPS_ALERT;
        IDSetNumber(&AlignProgressNP, nullptr);
    }
    IDSetSwitch(&MultiPointAlignSP, nullptr);
}

void PiFinderMountBridge::stopMultiPointAlignment(const char *reason)
{
    if (m_alignState == AlignState::IDLE || m_alignState == AlignState::DONE)
        return;

    LOGF_WARN("Multi-Point Alignment: stopped (%s) after %zu/%zu points (%zu verified/synced).", reason,
              m_alignPointIndex, m_alignPoints.size(), m_alignSyncedCount);
    if (m_alignOnStep)
        LOG_WARN("Multi-Point Alignment: OnStep keeps waiting for the remaining stars. Start continues it; until it is complete "
                 "the Bridge does nothing else with the mount.");
    m_alignState = AlignState::IDLE;
    // Reuses the existing panic-button path (#179) rather than a bespoke
    // stop mechanism - matches UC4 in the concept doc exactly.
    m_client->abortMount();
    m_client->endOwnRun();
    keepOffAfterAlignment();
    MultiPointAlignSP.s = IPS_ALERT;
    IDSetSwitch(&MultiPointAlignSP, nullptr);
    // Left at its last live values (not reset to 0) - "stopped at 2/4, 1
    // synced" is more useful post-mortem info for the GUI than a blank
    // readout. The next Start resets it fresh (see startMultiPointAlignment()).
    AlignProgressNP.s = IPS_ALERT;
    IDSetNumber(&AlignProgressNP, nullptr);
}

void PiFinderMountBridge::handleMultiPointAlignment()
{
    switch (m_alignState)
    {
        case AlignState::IDLE:
        case AlignState::DONE:
            return;

        case AlignState::STARTING:
        {
            int maxStars = 0, star = 0, stars = 0;
            unsigned reading = 0;
            if (m_onstep.progress(maxStars, star, stars, reading) && star == 1 && stars == m_alignStarsWanted)
            {
                LOGF_INFO("Multi-Point Alignment: OnStep waits for the first of %d star(s).", stars);
                if (!gotoAlignPoint(m_alignPointIndex))
                    endAlignmentRun(false);
            }
            else if (nowEpochSeconds() - m_alignStartSent >= ONSTEP_START_WINDOW_SEC)
            {
                LOG_ERROR("Multi-Point Alignment: OnStep did not start the alignment - check the controller (time, date and "
                          "location set? not parked?).");
                endAlignmentRun(false);
            }
            break;
        }

        case AlignState::SLEWING:
        {
            // Only the target is checked before a GoTo; the way there is the mount's own. A mount with a badly wrong
            // alignment can pass below the horizon on it: stop as soon as it reports that.
            double slewRA = 0.0, slewDec = 0.0, slewAltitude = 90.0;
            if (m_client->isMountSlewing() && m_client->getMountRADE(slewRA, slewDec))
            {
                isAboveHorizon(slewRA, slewDec, slewAltitude);
                if (slewAltitude < m_alignSlewFloorDeg)
                {
                    LOGF_ERROR("Multi-Point Alignment: on the way to point %zu/%zu the mount reports %.0f deg altitude - "
                               "below the horizon. Stopping it. Check where the telescope really points, clear the mount's "
                               "alignment points and Sync again with the telescope above the horizon.",
                               m_alignPointIndex + 1, m_alignPoints.size(), slewAltitude);
                    stopMultiPointAlignment("mount below the horizon during the slew");
                    break;
                }
            }
            if (!m_client->isMountSlewing())
            {
                m_alignSettleTicksRemaining = SETTLE_TICKS;
                m_alignFreshnessWaitTicksRemaining = MAX_FRESHNESS_WAIT_TICKS;
                m_alignState = AlignState::SETTLING;
                LOGF_INFO("Multi-Point Alignment: arrived at point %zu/%zu, waiting for a fresh "
                          "PiFinder solve to verify.",
                          m_alignPointIndex + 1, m_alignPoints.size());
            }
            break;
        }

        case AlignState::SETTLING:
        {
            if (m_alignSettleTicksRemaining > 0)
            {
                --m_alignSettleTicksRemaining;
                break;
            }

            // 2026-09-01, docs/concepts/mount_bridge_reposition_detection.md §9: one atomic
            // HTTP-backed read instead of a separate isPiFinderSolveFresh() check (HTTP) followed
            // by getPiFinderRADE() (INDI) for the value - the two could disagree on which position
            // was actually the fresh one.
            double piRA, piDec;
            const bool haveFreshPosition = fetchFreshPiFinderPosition(SolveFreshnessMaxAgeN[0].value, textOf(SettingsT[PIFINDER_HTTP_HOST]), piRA, piDec);
            if (!haveFreshPosition)
            {
                if (--m_alignFreshnessWaitTicksRemaining <= 0)
                {
                    LOGF_WARN("Multi-Point Alignment: no fresh solve at point %zu/%zu within the "
                              "wait budget - skipping this point (see §4.4).",
                              m_alignPointIndex + 1, m_alignPoints.size());
                    advanceAlignPoint();
                }
                break;
            }

            if (m_alignOnStep)
            {
                int maxStars = 0, star = 0, stars = 0;
                unsigned reading = 0;
                if (!m_onstep.progress(maxStars, star, stars, reading))
                    break; // the controller is not answering right now: try again with the next solve
                if (star <= 0 || stars <= 0 || star > stars)
                {
                    LOG_ERROR("Multi-Point Alignment: OnStep no longer waits for a star - the alignment was ended or finished "
                              "elsewhere.");
                    endAlignmentRun(false);
                    break;
                }
                m_alignStarBefore = star;
                m_alignReadingAtSync = reading;
            }
            m_alignModelPointsBefore = m_client->getMountAlignmentPoints();
            if (sendMountCoordsSafe(piRA, piDec, "SYNC"))
            {
                m_alignSyncRA = piRA;
                m_alignSyncDec = piDec;
                m_alignSyncSent = nowEpochSeconds();
                m_alignState = AlignState::CONFIRMING;
                break;
            }
            LOGF_WARN("Multi-Point Alignment: could not sync at point %zu/%zu - skipping.",
                      m_alignPointIndex + 1, m_alignPoints.size());
            advanceAlignPoint();
            break;
        }

        case AlignState::CONFIRMING:
        {
            // A command that was sent is not a Sync that was taken (found 2026-11-27: the Telescope Simulator ignored one,
            // the run still reported the point as synced).
            const double waited = nowEpochSeconds() - m_alignSyncSent;
            if (m_alignOnStep)
            {
                // The controller counts its stars itself - from the second star on its reported position does not even change.
                int maxStars = 0, star = 0, stars = 0;
                unsigned reading = 0;
                const bool newer = m_onstep.progress(maxStars, star, stars, reading) && reading >= m_alignReadingAtSync + 2;
                if (newer && star > m_alignStarBefore)
                {
                    LOGF_INFO("Multi-Point Alignment: OnStep took star %d of %d (RA %.4fh, DEC %.4f deg, fresh PiFinder solve).",
                              m_alignStarBefore, stars, m_alignSyncRA, m_alignSyncDec);
                    m_alignSyncedCount = static_cast<size_t>(star - 2); // countAlignPoint() adds this one
                    countAlignPoint();
                    advanceAlignPoint();
                }
                else if (newer && stars <= 0)
                {
                    LOG_ERROR("Multi-Point Alignment: OnStep refused the star and ended the alignment - start it again.");
                    endAlignmentRun(false);
                }
                else if (waited >= ONSTEP_STAR_WINDOW_SEC)
                {
                    LOGF_WARN("Multi-Point Alignment: OnStep did not count star %d - not counted, trying another one.",
                              m_alignStarBefore);
                    advanceAlignPoint();
                }
                break;
            }
            double mountRA, mountDec;
            const bool readable = m_client->getMountRADE(mountRA, mountDec);
            const double off = readable ? angularSeparationArcmin(mountRA, mountDec, m_alignSyncRA, m_alignSyncDec) : -1.0;
            if (readable && off <= SYNC_TAKEN_ARCMIN)
            {
                LOGF_INFO("Multi-Point Alignment: point %zu/%zu verified - synced mount to RA %.4fh, "
                          "DEC %.4f deg (fresh PiFinder solve), the mount reports it.",
                          m_alignPointIndex + 1, m_alignPoints.size(), m_alignSyncRA, m_alignSyncDec);
                countAlignPoint();
                advanceAlignPoint();
            }
            else if (waited >= SYNC_TAKEN_WINDOW_SEC && readable && off <= MODEL_FIT_MAX_ARCMIN && m_alignModelPointsBefore >= 0 &&
                     m_client->getMountAlignmentPoints() > m_alignModelPointsBefore)
            {
                // A mount that fits a model through all its points does not report the synced position (#702): the Sync was
                // taken when its set of alignment points grew.
                LOGF_INFO("Multi-Point Alignment: point %zu/%zu taken into the mount's alignment model (%d points); it reports a "
                          "position %s from the synced one.", m_alignPointIndex + 1, m_alignPoints.size(),
                          m_client->getMountAlignmentPoints(), distanceText(off).c_str());
                countAlignPoint();
                advanceAlignPoint();
            }
            else if (waited >= SYNC_TAKEN_WINDOW_SEC)
            {
                LOGF_WARN("Multi-Point Alignment: the mount did not take the Sync of point %zu/%zu (%s) - not counted.",
                          m_alignPointIndex + 1, m_alignPoints.size(),
                          readable ? ("it still reports a position " + distanceText(off) + " away").c_str()
                                   : "its position cannot be read");
                advanceAlignPoint();
            }
            break;
        }
    }
}

void PiFinderMountBridge::countAlignPoint()
{
    ++m_alignSyncedCount;
    AlignProgressN[ALIGN_POINT_SYNCED].value = static_cast<double>(m_alignSyncedCount);
    IDSetNumber(&AlignProgressNP, nullptr);
    const std::string &name = (m_alignPointIndex < m_alignPointNames.size()) ? m_alignPointNames[m_alignPointIndex] : std::string();
    if (!name.empty())
    {
        if (!m_alignSyncedNamesList.empty())
            m_alignSyncedNamesList += ", ";
        m_alignSyncedNamesList += name;
        IUSaveText(&AlignProgressT[ALIGN_SYNCED_NAMES], m_alignSyncedNamesList.c_str());
        IDSetText(&AlignProgressTP, nullptr);
    }
}

void PiFinderMountBridge::endAlignmentRun(bool complete)
{
    // Found via #217's GUI-facing follow-up: a run where every single point got skipped (no fresh PiFinder solve ever
    // arrived) still reported IPS_OK - 0 verified points is a failure, and so is an OnStep alignment left unfinished.
    const IPState result = complete && m_alignSyncedCount > 0 ? IPS_OK : IPS_ALERT;
    m_alignState = AlignState::DONE;
    m_client->endOwnRun();
    keepOffAfterAlignment();
    MultiPointAlignSP.s = result;
    IDSetSwitch(&MultiPointAlignSP, nullptr);
    AlignProgressNP.s = result;
    IDSetNumber(&AlignProgressNP, nullptr);
    AlignProgressTP.s = result;
    IDSetText(&AlignProgressTP, nullptr);
}

void PiFinderMountBridge::advanceAlignPoint()
{
    ++m_alignPointIndex;
    const bool allStars = m_alignOnStep && m_alignSyncedCount >= static_cast<size_t>(m_alignStarsWanted);
    if (allStars || m_alignPointIndex >= m_alignPoints.size())
    {
        if (allStars)
            LOGF_INFO("Multi-Point Alignment: OnStep alignment complete (%d star(s)). \"Save to OnStep\" keeps the model beyond "
                      "a power-off.", m_alignStarsWanted);
        else if (m_alignOnStep)
            LOGF_WARN("Multi-Point Alignment: only %zu of %d star(s) and no candidate left. OnStep keeps waiting - Start "
                      "continues it.", m_alignSyncedCount, m_alignStarsWanted);
        else
            LOGF_INFO("Multi-Point Alignment: sequence complete (%zu/%zu point(s) verified/synced).",
                      m_alignSyncedCount, m_alignPoints.size());
        endAlignmentRun(allStars || !m_alignOnStep);
        return;
    }

    if (!gotoAlignPoint(m_alignPointIndex))
        endAlignmentRun(false);
}

bool PiFinderMountBridge::ISNewSwitch(const char *dev, const char *name, ISState *states, char *names[], int n)
{
    if (dev != nullptr && strcmp(dev, getDeviceName()) == 0)
    {
        if (strcmp(name, BridgeModeSP.name) == 0)
        {
            IUUpdateSwitch(&BridgeModeSP, states, names, n);
            BridgeModeSP.s = IPS_OK;
            IDSetSwitch(&BridgeModeSP, nullptr);

            // Any mode change resets the Goto-Forward state machine, so
            // re-entering it always re-baselines against whatever target
            // PiFinder currently has instead of reacting to a stale one.
            //
            // Discard any pending target-update event from before this
            // switch - handleGotoForward()'s IDLE case (see its own comment)
            // now reacts to a genuinely new Goto *event*
            // (consumePiFinderTargetPending(), edge-triggered) rather than
            // comparing RA/Dec values, so this is a plain "start listening
            // from here" reset, not a value snapshot. This replaces an
            // earlier value-snapshot version of this fix (2026-08-09) that
            // turned out unsafe live: turning Goto-Forward on immediately
            // re-slewed to the mount's last-held target, because a value
            // comparison alone can't reliably tell "stale target already
            // sitting there" apart from "genuinely new" (see
            // pifinder_bridge_client.h's consumePiFinderTargetPending() for
            // why an event-based signal fixes that). A target that was
            // already there before this switch produces no new event and is
            // correctly ignored; picking the very same object again in
            // KStars right after switching modes still fires immediately,
            // since that click produces a fresh event regardless of value.
            m_forwardState = ForwardState::IDLE;
            m_client->consumePiFinderTargetPending();
            {
                double ignoredRA, ignoredDec;
                if (m_client->consumeMountEvent(ignoredRA, ignoredDec) != PiFinderBridgeClient::MountEvent::NONE)
                    m_ownGotoEpoch = 0.0; // somebody else took over just now (the Control Center's Stop sends its own abort)
            }
            // #231: "Off" also ends what the Bridge itself set in motion. A GoTo somebody else sent runs on, and a
            // Multi-Point Alignment has its own Stop.
            if (BridgeModeS[MODE_OFF].s == ISS_ON && (m_alignState == AlignState::IDLE || m_alignState == AlignState::DONE) &&
                ownGotoRunning())
            {
                if (m_client->abortMount())
                    LOG_WARN("Coupling off while the Mount Bridge's own GoTo was still running - stop sent to the mount.");
                else
                    LOG_ERROR("Coupling off while the Mount Bridge's own GoTo was still running - the mount could not be stopped.");
                m_ownGotoEpoch = 0.0;
            }
            m_foreignGotoSettling = false;
            m_externalMoveWasSync = false;
            m_waitForNextGoto = false;

            // Sync the mount to PiFinder's current position once, right when
            // entering Goto-Forward - gives the mount's own model a known-
            // good alignment reference before any Goto is ever forwarded,
            // the same way you'd sync a real scope to a known star before
            // doing GoTos elsewhere (direct live feedback, 2026-08-09: "At a
            // Goto Start I should do a 'sync mount from PiFinder' first").
            // Gated on solve freshness (same isPiFinderSolveFresh() check
            // Auto-correct already uses) - only trust PiFinder's live
            // position as a sync reference if it's backed by a recent real
            // camera solve, not a stale/IMU-only guess. Found live the same
            // session: syncing off a frozen Injected-Solve position (the
            // physical unit wasn't actually moving with the test mount)
            // would have synced the mount to a meaningless reference -
            // skipping when not fresh is deliberate, not a gap to "fix" by
            // relaxing this check.
            if (BridgeModeS[MODE_GOTO_FORWARD].s == ISS_ON && !m_onstepAligning && !mountResting() && !ownAlignment())
            {
                // 2026-09-01, docs/concepts/mount_bridge_reposition_detection.md §9: atomic
                // HTTP-backed read instead of getPiFinderRADE()+isPiFinderSolveFresh() separately.
                double piRA, piDec;
                if (httpGetPiFinderFreshCamPosition("http://" + textOf(SettingsT[PIFINDER_HTTP_HOST]) + ":8080/api/status", SolveFreshnessMaxAgeN[0].value, piRA, piDec) ||
                    (nothingOn8080() && (httpGetPiFinderFreshCamPosition("http://" + textOf(SettingsT[PIFINDER_HTTP_HOST]) + "/api/status", SolveFreshnessMaxAgeN[0].value, piRA, piDec) ||
                                      (piFinderHostIsRemote(textOf(SettingsT[PIFINDER_HTTP_HOST])) && httpGetPiFinderFreshCamPosition("http://" + textOf(SettingsT[PIFINDER_HTTP_HOST]) + ":8081/api/status", SolveFreshnessMaxAgeN[0].value, piRA, piDec)))))
                {
                    if (sendMountCoordsSafe(piRA, piDec, "SYNC"))
                        LOGF_INFO("Synced mount to PiFinder's current position (RA %.4fh, DEC %.4f deg) on entering Goto-Forward.",
                                  piRA, piDec);
                    else
                        LOG_WARN("Failed to sync mount to PiFinder's position on entering Goto-Forward.");
                }
            }

            // Same idea for Auto-Correct's Goto-refine state machine - don't
            // let an in-progress settle/retry cycle from a previous mode
            // silently keep running (or resume stale) after switching away
            // and back.
            m_correctState = CorrectState::IDLE;

            // Same for Reposition Detection's own tracking (#178) - don't
            // let a stale "watching an external slew" or "confirmation
            // pending" state, or an outdated drift-rate baseline, survive a
            // mode switch.
            m_externalSlewInProgress = false;
            m_lastConfirmedGoodTime = 0;
            m_repositionBaselineTrusted = false;
            if (m_repositionConfirmPending)
            {
                m_repositionConfirmPending = false;
                IUResetSwitch(&RepositionConfirmSP);
                RepositionConfirmSP.s = IPS_IDLE;
                IDSetSwitch(&RepositionConfirmSP, nullptr);
            }

            // Persist so the chosen mode actually survives a reconnect -
            // see m_connectedConfigLoaded's comment. Without this, the
            // saved config just keeps replaying whatever was last actively
            // saved (typically Off/Verify-Alert from ages ago) regardless
            // of what the user picks live, same "selection doesn't stick"
            // shape as #158's ACTIVE_DEVICES bug.
            saveConfig(true, BridgeModeSP.name);
            runModeReadinessCheck();
            return true;
        }

        if (strcmp(name, CorrectionActionSP.name) == 0)
        {
            IUUpdateSwitch(&CorrectionActionSP, states, names, n);
            CorrectionActionSP.s = IPS_OK;
            IDSetSwitch(&CorrectionActionSP, nullptr);

            // Switching Sync<->Goto mid-correction shouldn't leave a stale
            // settle/retry cycle running for the action that's no longer
            // selected.
            m_correctState = CorrectState::IDLE;
            return true;
        }

        if (strcmp(name, ManualTriggerSP.name) == 0)
        {
            IUUpdateSwitch(&ManualTriggerSP, states, names, n);
            const bool wantSync = ManualTriggerS[TRIGGER_SYNC_NOW].s == ISS_ON;
            const bool wantGoto = ManualTriggerS[TRIGGER_GOTO_NOW].s == ISS_ON;
            const bool wantGotoHeld = ManualTriggerS[TRIGGER_GOTO_HELD].s == ISS_ON;
            const bool wantAlignHeld = ManualTriggerS[TRIGGER_ALIGN_HELD].s == ISS_ON;
            const bool wantSyncToCoords = ManualTriggerS[TRIGGER_SYNC_TO_COORDS].s == ISS_ON;
            const bool wantSetPosition = ManualTriggerS[TRIGGER_SET_POSITION].s == ISS_ON;
            if (wantGoto || wantGotoHeld)
                m_waitForNextGoto = false; // a GoTo the user asked for; a Sync or "Align PiFinder" starts no movement

            if (wantSetPosition)
            {
                // See the enum's comment in the header. Like "Yes, adopt" (REPOSITION_CONFIRM_YES), with the user's spot in place
                // of PiFinder's solve: Sync, hold, Push-To, HOLDING. No GoTo anywhere in this path.
                const double ra = SyncToCoordsN[SYNC_TO_COORDS_RA].value;
                const double dec = SyncToCoordsN[SYNC_TO_COORDS_DEC].value;
                if (sendMountCoordsSafe(ra, dec, "SYNC"))
                {
                    withdrawRepositionQuestion("the user set where the telescope points");
                    m_lastPolledMountRA = ra;
                    m_lastPolledMountDec = dec;
                    m_lastPolledMountTime = time(nullptr);
                    m_lastForwardedRA = ra;
                    m_lastForwardedDec = dec;
                    m_correctTargetRA = ra;
                    m_correctTargetDec = dec;
                    setOriginalTarget(ra, dec);
                    // Held only once the mount reports the spot (see PendingSyncVerify::holdWhenTaken): until then nothing is
                    // held, so nothing can be chased with a GoTo.
                    m_forwardState = ForwardState::IDLE;
                    m_correctState = CorrectState::IDLE;
                    setTargetSource(TARGET_SOURCE_MOUNT);
                    m_waitForNextGoto = false;
                    startSyncVerification(ra, dec);
                    m_syncVerify.holdWhenTaken = true;
                    LOGF_INFO("Telescope points here (RA %.4fh, DEC %.4f deg), set by the user: mount synced (nothing moves), "
                              "the new Push-To; held as soon as the mount reports it.", ra, dec);
                    ManualTriggerSP.s = IPS_OK;
                }
                else
                {
                    LOG_ERROR("Telescope points here: the mount refused the Sync - nothing was changed.");
                    ManualTriggerSP.s = IPS_ALERT;
                }
            }
            else if (wantSyncToCoords)
            {
                // See SyncToCoordsNP's own header comment - whatever was last
                // written there, no freshness/source judgment made here.
                if (sendMountCoordsSafe(SyncToCoordsN[SYNC_TO_COORDS_RA].value, SyncToCoordsN[SYNC_TO_COORDS_DEC].value, "SYNC",
                                        takeSyncBelowHorizonArm()))
                {
                    LOGF_INFO("Manual SYNC to explicit coords sent to mount (RA %.4fh, DEC %.4f deg).",
                              SyncToCoordsN[SYNC_TO_COORDS_RA].value, SyncToCoordsN[SYNC_TO_COORDS_DEC].value);
                    startSyncVerification(SyncToCoordsN[SYNC_TO_COORDS_RA].value, SyncToCoordsN[SYNC_TO_COORDS_DEC].value);
                    ManualTriggerSP.s = IPS_OK;
                }
                else
                {
                    LOG_ERROR("Failed to send explicit-coords Sync to mount.");
                    ManualTriggerSP.s = IPS_ALERT;
                }
            }
            else if (wantAlignHeld)
            {
                // Re-sends the held target to PiFinder itself - see this
                // switch's own IUFillSwitch comment above for why Goto Held
                // Target alone isn't enough. Deliberately does NOT also
                // re-command the mount here: HOLDING's own automatic
                // correction already reacts once PiFinder's target/position
                // agree again, and duplicating that command risks a race
                // against it (two independent Gotos to the same target).
                double heldRA, heldDec;
                if (!getPushToJNow(heldRA, heldDec))
                {
                    LOG_ERROR("No Push-To yet - push-to or Goto an object first.");
                    ManualTriggerSP.s = IPS_ALERT;
                }
                else if (m_client->sendPiFinderCoords(heldRA, heldDec, "TRACK"))
                {
                    // Our own echo: PiFinder reporting this target must not count as a push-to that moves the mount.
                    m_lastNotifiedPiFinderRA = heldRA;
                    m_lastNotifiedPiFinderDec = heldDec;
                    LOGF_INFO("Push-To (RA %.4fh, DEC %.4f deg) sent to PiFinder, the mount is left alone.",
                              heldRA, heldDec);
                    ManualTriggerSP.s = IPS_OK;
                }
                else
                {
                    LOG_ERROR("Failed to send the Push-To to PiFinder.");
                    ManualTriggerSP.s = IPS_ALERT;
                }
            }
            else if (wantGotoHeld)
            {
                // Deliberately does NOT read PiFinder's current live
                // position at all (unlike Sync/Goto Now above) - the whole
                // point is recovering from a case where that current
                // position is itself the disturbance (mount bumped, clutch
                // slipped, overbalance) and no longer represents where the
                // user actually wants to point. Uses the same fixed,
                // re-precessed ORIGINAL_TARGET that HOLDING's own automatic
                // correction tracks back to, so no fresh camera solve is
                // required here.
                double heldRA, heldDec;
                if (!getPushToJNow(heldRA, heldDec))
                {
                    LOG_ERROR("No Push-To yet - push-to or Goto an object first.");
                    ManualTriggerSP.s = IPS_ALERT;
                }
                else
                {
                    // Found live (2026-09-05/06): missing here entirely -
                    // every other Goto call site sets an appropriate slew
                    // rate for the actual distance before sending. Without
                    // it, this button silently inherited whatever rate a
                    // previous *small* correction had last set (e.g. 0.25x)
                    // and made the mount crawl to what can be an arbitrarily
                    // large distance - "felt like it took forever," live
                    // user report the same night this button was added.
                    double mountRA, mountDec;
                    applySlewRateForDrift(m_client->getMountRADE(mountRA, mountDec)
                                              ? angularSeparationArcmin(heldRA, heldDec, mountRA, mountDec)
                                              : SLEW_RATE_LOG_MAX_ARCMIN);

                    if (sendMountCoordsSafe(heldRA, heldDec, "TRACK"))
                    {
                        LOGF_INFO("Goto Push-To (RA %.4fh, DEC %.4f deg) sent to mount.",
                                  heldRA, heldDec);
                        setOriginalTarget(heldRA, heldDec); // held again: after a hand move the hold was elsewhere
                        refineOwnGoto(heldRA, heldDec);
                        ManualTriggerSP.s = IPS_OK;
                    }
                    else
                    {
                        LOG_ERROR("Failed to send Goto Push-To to mount.");
                        ManualTriggerSP.s = IPS_ALERT;
                    }
                }
            }
            else if (wantSync || wantGoto)
            {
                // #227 follow-up (2026-08-19/20): same atomic fresh-CAM-
                // solve requirement as every automatic action - a manual
                // trigger is still a real Sync/Goto to the mount and must
                // not act on a stale/IMU-interpolated position just because
                // a human clicked the button. Previously used the plain
                // (non-atomic, no freshness/source check at all)
                // getPiFinderRADE() - this manual path had none of the
                // protection the automatic paths already had. Deliberately
                // UNCHANGED (2026-09-09, direct feedback: "Der Normalbetrieb
                // bleibt wie er ist") - the below-horizon recovery banner's
                // own, looser needs are served by TRIGGER_SYNC_TO_COORDS
                // above instead, a separate primitive, not a change here.
                double piRA, piDec;
                const bool haveFreshCamPosition =
                    m_client->isReady() &&
                    (httpGetPiFinderFreshCamPosition("http://" + textOf(SettingsT[PIFINDER_HTTP_HOST]) + ":8080/api/status", SolveFreshnessMaxAgeN[0].value, piRA, piDec) ||
                     (nothingOn8080() && (httpGetPiFinderFreshCamPosition("http://" + textOf(SettingsT[PIFINDER_HTTP_HOST]) + "/api/status", SolveFreshnessMaxAgeN[0].value, piRA, piDec) ||
                                      (piFinderHostIsRemote(textOf(SettingsT[PIFINDER_HTTP_HOST])) && httpGetPiFinderFreshCamPosition("http://" + textOf(SettingsT[PIFINDER_HTTP_HOST]) + ":8081/api/status", SolveFreshnessMaxAgeN[0].value, piRA, piDec)))));
                if (!haveFreshCamPosition)
                {
                    LOG_ERROR("Not ready, or no fresh PiFinder camera solve available - not sending a manual correction off a guess.");
                    ManualTriggerSP.s = IPS_ALERT;
                }
                else
                {
                    const char *coordSet = wantGoto ? "TRACK" : "SYNC";
                    if (sendMountCoordsSafe(piRA, piDec, coordSet))
                    {
                        LOGF_INFO("Manual %s sent to mount.", coordSet);
                        if (!wantGoto)
                            startSyncVerification(piRA, piDec);
                        else
                        {
                            setOriginalTarget(piRA, piDec);
                            refineOwnGoto(piRA, piDec);
                        }
                        ManualTriggerSP.s = IPS_OK;
                    }
                    else
                    {
                        LOG_ERROR("Failed to send manual correction to mount.");
                        ManualTriggerSP.s = IPS_ALERT;
                    }
                }
            }

            IUResetSwitch(&ManualTriggerSP);
            IDSetSwitch(&ManualTriggerSP, nullptr);
            return true;
        }

        if (strcmp(name, ShadowSyncSP.name) == 0)
        {
            IUUpdateSwitch(&ShadowSyncSP, states, names, n);
            ShadowSyncSP.s = IPS_OK;
            IDSetSwitch(&ShadowSyncSP, nullptr);
            saveConfig(true, ShadowSyncSP.name);
            return true;
        }

        if (strcmp(name, AbortMountSP.name) == 0)
        {
            IUUpdateSwitch(&AbortMountSP, states, names, n);

            if (AbortMountS[0].s == ISS_ON)
            {
                // Deliberately not gated on m_client->isReady() - see
                // abortMount()'s own comment, this must work even if
                // PiFinder's side is unavailable/stale.
                if (m_client->abortMount())
                {
                    LOG_WARN("Emergency stop: sent ABORT to the mount.");
                    AbortMountSP.s = IPS_OK;
                }
                else
                {
                    LOG_ERROR("Emergency stop: mount not available - could not send ABORT.");
                    AbortMountSP.s = IPS_ALERT;
                }
            }

            IUResetSwitch(&AbortMountSP);
            IDSetSwitch(&AbortMountSP, nullptr);
            return true;
        }

        if (strcmp(name, MultiPointAlignSP.name) == 0)
        {
            IUUpdateSwitch(&MultiPointAlignSP, states, names, n);

            if (MultiPointAlignS[ALIGN_START].s == ISS_ON)
                startMultiPointAlignment();
            else if (MultiPointAlignS[ALIGN_STOP].s == ISS_ON)
                stopMultiPointAlignment("stopped by user");

            IUResetSwitch(&MultiPointAlignSP);
            IDSetSwitch(&MultiPointAlignSP, nullptr);
            return true;
        }

        if (strcmp(name, AlignSaveSP.name) == 0)
        {
            IUResetSwitch(&AlignSaveSP);
            int maxStars = 0, star = 0, stars = 0;
            unsigned reading = 0;
            const bool connected = m_onstep.progress(maxStars, star, stars, reading);
            const bool running = (m_alignState != AlignState::IDLE && m_alignState != AlignState::DONE) ||
                                 (star > 0 && stars > 0 && star <= stars);
            if (connected && !running && m_client->saveOnStepAlignment())
            {
                LOG_INFO("Save to OnStep: sent (the controller does not confirm it).");
                AlignSaveSP.s = IPS_OK;
            }
            else
            {
                LOGF_WARN("Save to OnStep refused: %s.", !connected ? "the Bridge cannot read an OnStep controller"
                                                         : running  ? "an alignment is still running"
                                                                    : "the OnStep driver does not offer it");
                AlignSaveSP.s = IPS_ALERT;
            }
            IDSetSwitch(&AlignSaveSP, nullptr);
            return true;
        }

        if (strcmp(name, AlignDirectionSP.name) == 0)
        {
            IUUpdateSwitch(&AlignDirectionSP, states, names, n);
            AlignDirectionSP.s = IPS_OK;
            IDSetSwitch(&AlignDirectionSP, nullptr);
            saveConfig(true, AlignDirectionSP.name);
            return true;
        }

        if (strcmp(name, ArmSyncBelowHorizonSP.name) == 0)
        {
            // Arms (or disarms) the next Sync to explicit coordinates. Nothing is sent here.
            IUUpdateSwitch(&ArmSyncBelowHorizonSP, states, names, n);
            if (ArmSyncBelowHorizonS[0].s == ISS_ON)
            {
                m_syncBelowHorizonArmedAt = nowEpochSeconds();
                ArmSyncBelowHorizonSP.s = IPS_BUSY;
                LOGF_WARN("One Sync below the horizon is allowed for the next %.0f s (confirmed by the user).",
                          ARM_SYNC_BELOW_HORIZON_SEC);
                IDSetSwitch(&ArmSyncBelowHorizonSP, nullptr);
            }
            else
                disarmSyncBelowHorizon();
            return true;
        }

        if (strcmp(name, RepositionConfirmSP.name) == 0)
        {
            IUUpdateSwitch(&RepositionConfirmSP, states, names, n);

            // "Revert to Push-To" is also the Control Center button of that name, which works at any time (help page: "Works in
            // every Coupling mode"), e.g. after a move by hand. Before 2026-12-03 it was refused unless a reposition question was
            // pending, so after a hand move the button only logged this warning. "Yes, adopt" still answers a pending question.
            if (!m_repositionConfirmPending && RepositionConfirmS[REPOSITION_CONFIRM_NO].s != ISS_ON)
            {
                LOG_WARN("No reposition confirmation is currently pending.");
                RepositionConfirmSP.s = IPS_ALERT;
            }
            else if (RepositionConfirmS[REPOSITION_CONFIRM_YES].s == ISS_ON)
            {
                // 2026-09-01, docs/concepts/mount_bridge_reposition_detection.md §9: atomic
                // HTTP-backed read - adopting a position as the new held target must be at least
                // as trustworthy as every other adoption path in this file, not read from the
                // separate, laggier INDI mirror.
                double piRA, piDec;
                if (httpGetPiFinderFreshCamPosition("http://" + textOf(SettingsT[PIFINDER_HTTP_HOST]) + ":8080/api/status", SolveFreshnessMaxAgeN[0].value, piRA, piDec) ||
                    (nothingOn8080() && (httpGetPiFinderFreshCamPosition("http://" + textOf(SettingsT[PIFINDER_HTTP_HOST]) + "/api/status", SolveFreshnessMaxAgeN[0].value, piRA, piDec) ||
                                      (piFinderHostIsRemote(textOf(SettingsT[PIFINDER_HTTP_HOST])) && httpGetPiFinderFreshCamPosition("http://" + textOf(SettingsT[PIFINDER_HTTP_HOST]) + ":8081/api/status", SolveFreshnessMaxAgeN[0].value, piRA, piDec)))))
                {
                    m_lastForwardedRA = piRA;
                    m_lastForwardedDec = piDec;
                    m_correctTargetRA = piRA;
                    m_correctTargetDec = piDec;
                    setOriginalTarget(piRA, piDec); // genuinely new target - explicit user confirmation
                    notifyPiFinderOfReposition(piRA, piDec);
                    m_forwardState = ForwardState::HOLDING;
                    m_correctState = CorrectState::IDLE;
                    m_lastConfirmedGoodTime = time(nullptr);
                    setTargetSource(TARGET_SOURCE_MOUNT);
                    m_waitForNextGoto = false;
                    LOGF_INFO("Reposition confirmed - (RA %.4fh, DEC %.4f deg) is the new Push-To.",
                              piRA, piDec);
                    RepositionConfirmSP.s = IPS_OK;
                    // The mount never noticed this movement: its report is set to where PiFinder sees the scope (nothing
                    // moves). Without this the next tick found the same difference and asked again (found live 2026-11-27).
                    // The user has just confirmed the position, so the automatic Sync limit does not apply.
                    if (sendMountCoordsSafe(piRA, piDec, "SYNC"))
                    {
                        m_lastPolledMountRA = piRA;
                        m_lastPolledMountDec = piDec;
                        m_lastPolledMountTime = time(nullptr);
                    }
                    else
                    {
                        LOG_ERROR("Adopted, but the mount refused the Sync - it still reports the old position.");
                        RepositionConfirmSP.s = IPS_ALERT;
                    }
                }
                else
                {
                    LOG_ERROR("Could not read PiFinder's position to adopt - not ready.");
                    RepositionConfirmSP.s = IPS_ALERT;
                }
                m_repositionConfirmPending = false;
            }
            else if (RepositionConfirmS[REPOSITION_CONFIRM_NO].s == ISS_ON)
            {
                // 2026-09-01, docs/concepts/mount_bridge_reposition_detection.md §9: same atomic
                // HTTP-backed read as the Yes branch above.
                double piRA, piDec;
                if (httpGetPiFinderFreshCamPosition("http://" + textOf(SettingsT[PIFINDER_HTTP_HOST]) + ":8080/api/status", SolveFreshnessMaxAgeN[0].value, piRA, piDec) ||
                    (nothingOn8080() && (httpGetPiFinderFreshCamPosition("http://" + textOf(SettingsT[PIFINDER_HTTP_HOST]) + "/api/status", SolveFreshnessMaxAgeN[0].value, piRA, piDec) ||
                                      (piFinderHostIsRemote(textOf(SettingsT[PIFINDER_HTTP_HOST])) && httpGetPiFinderFreshCamPosition("http://" + textOf(SettingsT[PIFINDER_HTTP_HOST]) + ":8081/api/status", SolveFreshnessMaxAgeN[0].value, piRA, piDec)))))
                {
                    // Same fix as the timeout path above (see its comment) -
                    // route through the normal SLEWING state so the existing
                    // SETTLING logic verifies real convergence, instead of
                    // declaring success immediately.
                    // To the Push-To, not to the held position: after a hand move that is where the scope already is (2026-12-03).
                    double pushRA = m_lastForwardedRA, pushDec = m_lastForwardedDec;
                    if (getPushToJNow(pushRA, pushDec))
                    {
                        setOriginalTarget(pushRA, pushDec);
                        m_lastForwardedRA = pushRA;
                        m_lastForwardedDec = pushDec;
                        m_correctTargetRA = pushRA;
                        m_correctTargetDec = pushDec;
                    }
                    applySlewRateForDrift(angularSeparationArcmin(piRA, piDec, pushRA, pushDec));
                    if (sendMountCoordsSafe(piRA, piDec, "SYNC") &&
                        sendMountCoordsSafe(pushRA, pushDec, "TRACK"))
                    {
                        if (BridgeModeS[MODE_GOTO_FORWARD].s == ISS_ON)
                        {
                            m_settleRetriesRemaining = MAX_SETTLE_RETRIES;
                            m_forwardState = ForwardState::SLEWING;
                        }
                        else
                        {
                            m_correctSettleRetriesRemaining = MAX_SETTLE_RETRIES;
                            m_correctState = CorrectState::SLEWING;
                        }
                    }
                    LOG_INFO("Reposition declined - reverting to the Push-To.");
                    RepositionConfirmSP.s = IPS_OK;
                }
                else
                {
                    LOG_ERROR("Could not read PiFinder's position to revert from - not ready.");
                    RepositionConfirmSP.s = IPS_ALERT;
                }
                m_repositionConfirmPending = false;
            }

            IUResetSwitch(&RepositionConfirmSP);
            IDSetSwitch(&RepositionConfirmSP, nullptr);
            return true;
        }

        // #372, docs/concepts/mount_bridge_external_hold.md - set/cleared by
        // the Control Center's guiding watchdog. Stays selected once set
        // (BridgeModeSP-style radio pair), not a momentary action switch
        // like RepositionConfirmSP above.
        if (strcmp(name, OwnAlignmentSP.name) == 0)
        {
            IUUpdateSwitch(&OwnAlignmentSP, states, names, n);
            const bool on = OwnAlignmentS[OWN_ALIGNMENT_ON].s == ISS_ON;
            const std::string mount = textOf(ActiveDeviceT[ACTIVE_MOUNT]);
            std::string list;
            for (const std::string &other : ownAlignmentMounts())
                if (other != mount)
                    list += (list.empty() ? "" : ",") + other;
            if (on)
                list += (list.empty() ? "" : ",") + mount;
            IUSaveText(&OwnAlignmentMountsT[0], list.c_str());
            OwnAlignmentMountsTP.s = IPS_OK;
            IDSetText(&OwnAlignmentMountsTP, nullptr);
            OwnAlignmentSP.s = IPS_OK;
            IDSetSwitch(&OwnAlignmentSP, nullptr);
            saveConfig(true, OwnAlignmentMountsTP.name);
            if (on)
                LOGF_INFO("%s has its own alignment: the Mount Bridge will not sync it on its own. GoTos you ask for are verified "
                          "and refined as before.", mount.c_str());
            else
                LOGF_INFO("%s: the Mount Bridge keeps it synced to PiFinder again.", mount.c_str());
            return true;
        }

        if (strcmp(name, ExternalHoldSP.name) == 0)
        {
            const bool wasHeld = ExternalHoldS[EXTERNAL_HOLD_ON].s == ISS_ON;
            IUUpdateSwitch(&ExternalHoldSP, states, names, n);
            ExternalHoldSP.s = IPS_OK;
            IDSetSwitch(&ExternalHoldSP, nullptr);

            if (ExternalHoldS[EXTERNAL_HOLD_ON].s == ISS_ON)
            {
                // §2.3: the Control Center checks ALIGN_PROGRESS itself
                // before setting HOLD_ON and won't normally send this while
                // a run is active - if it arrives anyway (e.g. hand-set from
                // the INDI Control Panel), let the run finish rather than
                // force-abort it. handleMultiPointAlignment() is
                // deliberately not gated by ExternalHoldSP at all - see its
                // own TimerHit() call site.
                if (m_alignState != AlignState::IDLE && m_alignState != AlignState::DONE)
                    LOG_WARN("External hold requested while a Multi-Point Alignment run is in progress - "
                             "letting it finish rather than aborting it.");
                const char *reason = ExternalHoldReasonT[0].text;
                LOGF_INFO("External hold ON - %s", (reason != nullptr && reason[0] != '\0') ? reason : "(no reason given)");
                if (!wasHeld)
                {
                    m_holdSyncsAtStart = m_client->foreignMountSyncs();
                    m_movedByHandDuringHold = false;
                    m_gotoDuringHold = false;
                    m_holdStartTime = static_cast<long>(time(nullptr));
                    if (!m_client->getMountRADE(m_holdStartRA, m_holdStartDec))
                        m_holdStartTime = 0;
                    publishHoldSeen();
                }
            }
            else
            {
                LOG_INFO("External hold released.");
                const std::string reason = ExternalHoldReasonT[0].text != nullptr ? ExternalHoldReasonT[0].text : "";
                // After an alignment: a solve, a Sync or a turned mount mean the alignment owns where the scope now is. With none
                // of them (a solve that failed before anything happened) an interrupted GoTo is simply carried on.
                bool movedWithoutCommand = false; // e.g. polar alignment with the mount turned on its hand controller
                double mountRA, mountDec;
                if (wasHeld && m_holdStartTime > 0 && !m_gotoDuringHold && m_client->getMountRADE(mountRA, mountDec))
                {
                    const double drifted = (time(nullptr) - m_holdStartTime) * MAX_SIDEREAL_DRIFT_ARCMIN_PER_SEC;
                    movedWithoutCommand = angularSeparationArcmin(mountRA, mountDec, m_holdStartRA, m_holdStartDec) >
                                          DriftThresholdN[0].value + drifted;
                }
                if (wasHeld && reason.rfind("alignment ended", 0) == 0 &&
                    (reason == "alignment ended: solved" || m_movedByHandDuringHold || movedWithoutCommand ||
                     m_client->foreignMountSyncs() > m_holdSyncsAtStart))
                    keepOffAfterAlignment();
            }
            return true;
        }
    }

    return DefaultDevice::ISNewSwitch(dev, name, states, names, n);
}

bool PiFinderMountBridge::ISNewText(const char *dev, const char *name, char *texts[], char *names[], int n)
{
    if (dev != nullptr && strcmp(dev, getDeviceName()) == 0)
    {
        if (strcmp(name, SettingsTP.name) == 0)
        {
            IUUpdateText(&SettingsTP, texts, names, n);
            SettingsTP.s = IPS_OK;
            IDSetText(&SettingsTP, nullptr);
            return true;
        }

        // #372 - set by the Control Center immediately before ExternalHoldSP
        // itself, so ISNewSwitch's own HOLD_ON log line above already has
        // the fresh reason text by the time it reads it.
        if (strcmp(name, ExternalHoldReasonTP.name) == 0)
        {
            IUUpdateText(&ExternalHoldReasonTP, texts, names, n);
            ExternalHoldReasonTP.s = IPS_OK;
            IDSetText(&ExternalHoldReasonTP, nullptr);
            return true;
        }

        if (strcmp(name, OwnAlignmentMountsTP.name) == 0)
        {
            IUUpdateText(&OwnAlignmentMountsTP, texts, names, n);
            OwnAlignmentMountsTP.s = IPS_OK;
            IDSetText(&OwnAlignmentMountsTP, nullptr);
            publishOwnAlignment();
            saveConfig(true, OwnAlignmentMountsTP.name);
            return true;
        }

        if (strcmp(name, ActiveDeviceTP.name) == 0)
        {
            IUUpdateText(&ActiveDeviceTP, texts, names, n);
            ActiveDeviceTP.s = IPS_OK;
            IDSetText(&ActiveDeviceTP, nullptr);

            // Compared against m_lastActive*, not a pre-update snapshot of
            // ActiveDeviceT[...].text - crashed live (2026-08-05) reading
            // that field's raw char* into a std::string here, apparently
            // reentered via loadConfig()'s config replay inside
            // ISGetProperties() at a point where it wasn't yet safe to
            // read. m_lastActive* is always a valid owned string (seeded
            // from the same defaults in initProperties()), so this needs
            // no null-checks and only reads ActiveDeviceT[...].text after
            // IUUpdateText() has just populated it from the incoming,
            // known-valid texts[] array.
            const std::string newPiFinder = textOf(ActiveDeviceT[ACTIVE_PIFINDER]);
            const std::string newMount = textOf(ActiveDeviceT[ACTIVE_MOUNT]);
            const bool changed = newPiFinder != m_lastActivePiFinder || newMount != m_lastActiveMount;
            m_lastActivePiFinder = newPiFinder;
            m_lastActiveMount = newMount;

            // Found live (#158): changing which device is watched here used to
            // be cosmetic while already connected - m_client's watchDevice()
            // subscriptions were only ever established once, inside Connect(),
            // so re-pointing ActiveDeviceTP at a different mount mid-session
            // updated what the property *displayed* but left the embedded
            // client silently bound to whichever device was active at the
            // last Connect(). isReady() then depended on properties from a
            // device nobody was watching anymore - MANUAL_TRIGGER went
            // straight to Alert ("not ready"), and TimerHit()'s isReady()
            // gate blocked the drift/correction logic entirely, with nothing
            // in the log to explain why. Cycling the connection re-runs
            // Connect()'s setDevices() against the new names, the same
            // recovery a full disconnect/reconnect (or driver restart)
            // already provided manually.
            //
            // The `changed` guard is not optional: found live (2026-08-05)
            // that some other INDI client (KStars/Ekos, the Web Manager, or
            // this driver's own profile-load cycle) periodically re-asserts
            // ActiveDeviceTP with its *current, unchanged* values as routine
            // INDI traffic - completely normal, but the original fix reacted
            // to *any* ISNewText call for this vector, not just an actual
            // value change, so it disconnected and reconnected every single
            // time that happened - a self-inflicted periodic drop that
            // looked identical to "something else keeps killing the
            // connection" from the outside.
            // #204: Connect()/Disconnect() called as plain functions here
            // used to bypass INDI::DefaultDevice's own post-connect
            // bookkeeping entirely - the framework's own CONNECTION switch
            // handler (defaultdevice.cpp's onNewValues lambda) always
            // follows a successful Connect()/Disconnect() with
            // setConnected()+updateProperties(), which is what actually
            // flips isConnected() and re-defines/deletes the
            // connected-only properties (including the ones #161's second
            // loadConfig(true) call and TimerHit()'s own continued
            // scheduling implicitly depend on). Skipping both left
            // TimerHit() permanently stopped after this reconnect - found
            // live (2026-08-10) testing #159: drift froze for good, even
            // after reverting ActiveDeviceTP back to the original working
            // device, only a full process restart recovered it. Now
            // mirrors the framework's own two-branch sequence exactly.
            if (changed && isConnected())
            {
                LOG_INFO("Active devices changed - reconnecting to apply.");
                if (Disconnect())
                {
                    setConnected(false, IPS_IDLE);
                    updateProperties();
                }
                if (Connect())
                {
                    setConnected(true);
                    updateProperties();
                }
            }
            return true;
        }

        if (strcmp(name, ShadowDeviceTP.name) == 0)
        {
            IUUpdateText(&ShadowDeviceTP, texts, names, n);
            ShadowDeviceTP.s = IPS_OK;
            IDSetText(&ShadowDeviceTP, nullptr);

            // Rebinds only the client's shadow-device watch, not the whole
            // session - deliberately not a Disconnect()/Connect() cycle
            // like ActiveDeviceTP above. The shadow device is independent
            // of the real PiFinder/mount coupling (#181); re-pointing it
            // must never interrupt an in-progress correction/settle cycle
            // on the real mount.
            if (isConnected())
                m_client->setShadowDevice(textOf(ShadowDeviceT[SHADOW_DEVICE]));
            return true;
        }
    }

    return DefaultDevice::ISNewText(dev, name, texts, names, n);
}

bool PiFinderMountBridge::ISNewNumber(const char *dev, const char *name, double values[], char *names[], int n)
{
    if (dev != nullptr && strcmp(dev, getDeviceName()) == 0)
    {
        if (strcmp(name, SolveCertaintyNP.name) == 0)
        {
            IUUpdateNumber(&SolveCertaintyNP, values, names, n);
            g_minSolveCertaintyDigits = SolveCertaintyN[0].value;
            SolveCertaintyNP.s = IPS_OK;
            IDSetNumber(&SolveCertaintyNP, nullptr);
            saveConfig(true, SolveCertaintyNP.name);
            return true;
        }

        if (strcmp(name, DriftThresholdNP.name) == 0)
        {
            IUUpdateNumber(&DriftThresholdNP, values, names, n);
            DriftThresholdNP.s = IPS_OK;
            IDSetNumber(&DriftThresholdNP, nullptr);
            // Found live (2026-08-09): unlike MaxSyncDriftNP/BridgeModeSP/
            // ShadowSyncSP just above/below, this handler never persisted
            // the change - a user-set Threshold silently reverted to the
            // compiled-in default (5) on the next driver restart, with
            // nothing in the GUI explaining why. Same auto-save-on-change
            // pattern as those, just missing here.
            saveConfig(true, DriftThresholdNP.name);
            return true;
        }

        if (strcmp(name, SyncToCoordsNP.name) == 0)
        {
            // Transient one-shot input for TRIGGER_SYNC_TO_COORDS below -
            // not persisted (saveConfig), unlike DriftThresholdNP above:
            // this is a value to act on once, not a standing setting.
            IUUpdateNumber(&SyncToCoordsNP, values, names, n);
            SyncToCoordsNP.s = IPS_OK;
            IDSetNumber(&SyncToCoordsNP, nullptr);
            return true;
        }

        if (strcmp(name, AlignConfigNP.name) == 0)
        {
            IUUpdateNumber(&AlignConfigNP, values, names, n);
            AlignConfigNP.s = IPS_OK;
            IDSetNumber(&AlignConfigNP, nullptr);
            saveConfig(true, AlignConfigNP.name);
            return true;
        }

        if (strcmp(name, MaxSyncDriftNP.name) == 0)
        {
            IUUpdateNumber(&MaxSyncDriftNP, values, names, n);
            MaxSyncDriftNP.s = IPS_OK;
            IDSetNumber(&MaxSyncDriftNP, nullptr);
            // Same gap as DriftThresholdNP above (2026-08-09) - found while
            // fixing that one, same missing auto-save.
            saveConfig(true, MaxSyncDriftNP.name);
            return true;
        }

        if (strcmp(name, SolveFreshnessMaxAgeNP.name) == 0)
        {
            IUUpdateNumber(&SolveFreshnessMaxAgeNP, values, names, n);
            SolveFreshnessMaxAgeNP.s = IPS_OK;
            IDSetNumber(&SolveFreshnessMaxAgeNP, nullptr);
            // Same gap as DriftThresholdNP above (2026-08-09) - found while
            // fixing that one, same missing auto-save.
            saveConfig(true, SolveFreshnessMaxAgeNP.name);
            return true;
        }
    }

    return DefaultDevice::ISNewNumber(dev, name, values, names, n);
}

bool PiFinderMountBridge::saveConfigItems(FILE *fp)
{
    IUSaveConfigText(fp, &SettingsTP);
    IUSaveConfigText(fp, &ActiveDeviceTP);
    IUSaveConfigText(fp, &ShadowDeviceTP);
    IUSaveConfigSwitch(fp, &ShadowSyncSP);
    IUSaveConfigSwitch(fp, &BridgeModeSP);
    IUSaveConfigSwitch(fp, &CorrectionActionSP);
    IUSaveConfigNumber(fp, &DriftThresholdNP);
    IUSaveConfigNumber(fp, &MaxSyncDriftNP);
    IUSaveConfigNumber(fp, &SolveFreshnessMaxAgeNP);
    // #191/#217: was missing here despite ISNewNumber() already calling
    // saveConfig(true, AlignConfigNP.name) on every change - that call only
    // *triggers* a save, saveConfigItems() (this function) is what actually
    // decides what gets written. Without this line, radius/count/
    // min_altitude silently never persisted across a driver restart/reboot,
    // always resetting to the IUFillNumber defaults - found live, 2026-08-10,
    // in response to "Überleben diese Werte einen Reload/Reboot?".
    IUSaveConfigNumber(fp, &AlignConfigNP);
    // Learned from the AlignConfigNP omission just above - added here from
    // the start this time, not after a repeat report.
    IUSaveConfigSwitch(fp, &AlignDirectionSP);
    // See LastKnownMountPosNP's own header comment - this is what makes it
    // durable across a Bridge process restart, unlike m_didInitialSync.
    IUSaveConfigNumber(fp, &LastKnownMountPosNP);
    IUSaveConfigText(fp, &OwnAlignmentMountsTP);
    IUSaveConfigNumber(fp, &SolveCertaintyNP);
    return true;
}

double PiFinderMountBridge::angularSeparationArcmin(double ra1, double dec1, double ra2, double dec2) const
{
    const double toRad = M_PI / 180.0;
    const double ra1Rad = ra1 * 15.0 * toRad;
    const double dec1Rad = dec1 * toRad;
    const double ra2Rad = ra2 * 15.0 * toRad;
    const double dec2Rad = dec2 * toRad;

    double cosSep = sin(dec1Rad) * sin(dec2Rad) + cos(dec1Rad) * cos(dec2Rad) * cos(ra1Rad - ra2Rad);
    cosSep = std::max(-1.0, std::min(1.0, cosSep));

    return acos(cosSep) / toRad * 60.0;
}
