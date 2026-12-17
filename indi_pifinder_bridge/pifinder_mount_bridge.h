/*
    PiFinder Mount Bridge

    Generic, mount-agnostic coupling between PiFinder's plate-solved position
    and whichever real INDI mount driver is active. Never speaks a
    mount-specific wire protocol - only the standard EQUATORIAL_EOD_COORD /
    ON_COORD_SET properties every INDI telescope driver already exposes, via
    an internal INDI client (same pattern as the stock indi_skysafari
    driver).

    See basic-memory pifinder-stellarmate/00009_indi-mount-bridge-concept for
    the design rationale (the "coupling degree" dial below).
*/

#pragma once

#include "defaultdevice.h"
#include "onstep_watcher.h"

#include <cmath>
#include <limits>
#include <memory>
#include <string>
#include <utility>
#include <vector>

class PiFinderBridgeClient;

class PiFinderMountBridge : public INDI::DefaultDevice
{
    public:
        PiFinderMountBridge();

        virtual void ISGetProperties(const char *dev) override;
        virtual bool ISNewText(const char *dev, const char *name, char *texts[], char *names[], int n) override;
        virtual bool ISNewSwitch(const char *dev, const char *name, ISState *states, char *names[], int n) override;
        virtual bool ISNewNumber(const char *dev, const char *name, double values[], char *names[], int n) override;

    protected:
        virtual bool initProperties() override;
        virtual bool updateProperties() override;
        virtual bool Connect() override;
        virtual bool Disconnect() override;
        virtual const char *getDefaultName() override;
        virtual void TimerHit() override;
        virtual bool saveConfigItems(FILE *fp) override;

    private:
        void applyMode();
        double angularSeparationArcmin(double ra1, double dec1, double ra2, double dec2) const;

        // Pushes the active mount's TELESCOPE_MOUNT_TYPE (Alt/Az vs EQ) to
        // PiFinder's own Mount Type setting via HTTP, independent of
        // BridgeModeSP - this should stay in sync regardless of which
        // coupling mode (or Off) is selected. No-op if unchanged since the
        // last successful push, or if the mount hasn't reported it yet.
        void syncMountTypeToPiFinder();
        std::string m_lastSyncedMountType;

        // Tells PiFinder to stay awake (see PiFinder's /api/keep_awake) -
        // called every tick from handleGotoForward() itself, so it's
        // automatically scoped to exactly when Goto-Forward is active, never
        // running (and never needlessly draining PiFinder's battery) in any
        // other coupling mode. See #227 follow-up (2026-08-19).
        void keepPiFinderAwake();

        std::unique_ptr<PiFinderBridgeClient> m_client;

        // ISGetProperties() fires once per client connection (every
        // indi_getprop call, every INDI Control Panel refresh) - guard so
        // loadConfig() only actually replays the saved config once, or a
        // later client re-querying properties would silently revert
        // whatever mode the user just chose back to the last-saved one.
        bool m_configLoaded = false;

        // Same idea, for the properties that only exist once connected
        // (BRIDGE_MODE, CORRECTION_ACTION, DRIFT_THRESHOLD,
        // SOLVE_FRESHNESS) - ISGetProperties() runs before the device is
        // connected, so its loadConfig() call above has nothing to apply
        // BRIDGE_MODE's saved value to yet (the property doesn't exist as a
        // target). Found live (2026-08-05): Coupling mode never survived a
        // reconnect/profile restart, always came back up as whatever
        // in-memory default the switch was initialized with, regardless of
        // what was actually saved on disk.
        bool m_connectedConfigLoaded = false;

        // Last-applied ACTIVE_DEVICES values, used by ISNewText() to detect
        // a genuine change worth reconnecting for. Deliberately NOT read
        // from ActiveDeviceT[...].text before IUUpdateText() runs - that
        // crashed (2026-08-05) when ISNewText() fires from loadConfig()'s
        // config replay inside ISGetProperties(). Populated from the
        // same defaults as ActiveDeviceT in initProperties(), then kept in
        // sync after every applied update.
        std::string m_lastActivePiFinder;
        std::string m_lastActiveMount;

        // Settings: how to reach the local indiserver
        ITextVectorProperty SettingsTP;
        IText SettingsT[3] {};
        // PIFINDER_HTTP_HOST: see fetchFreshPiFinderPosition()'s own comment
        // in the .cpp (Control Host topology) - defaults to "127.0.0.1",
        // pushed by the Control Center whenever it knows PiFinder actually
        // runs on a different device.
        enum { INDISERVER_HOST, INDISERVER_PORT, PIFINDER_HTTP_HOST };

        // Which devices to bridge
        ITextVectorProperty ActiveDeviceTP;
        IText ActiveDeviceT[2] {};
        enum { ACTIVE_PIFINDER, ACTIVE_MOUNT };

        // Shadow Sync (#181): a purely additive, optional mirror of
        // PiFinder's verified solved position onto a second, independent
        // device (typically "PiFinder Simulator", #164/#176) via Sync -
        // for visualization/testing only. Deliberately decoupled from
        // ACTIVE_DEVICES/BridgeModeSP/CorrectionActionSP entirely: found
        // live (2026-08-07) that with the real mount as ACTIVE_MOUNT,
        // nothing ever targets the Simulator device, so it silently sits
        // at its RA=0/DEC=0 init default indefinitely. This must never be
        // able to influence the real mount or Coupling correction logic -
        // it only ever reads PiFinder's position and Syncs a second
        // device, nothing else.
        //
        // Kept the manual switch (2026-08-08, User decision after
        // weighing removing it): rather than removing the toggle to avoid
        // "forgot to re-enable it", auto-arm it instead - see
        // autoArmShadowSyncIfDevicePresent(), called whenever the shadow
        // device is (re)detected, so it's on by default whenever the
        // Simulator exists without the user needing to remember, while
        // still leaving a real, discoverable way to turn it off if
        // explicitly wanted (not just an obscure blank-the-name trick).
        // Also gated by isShadowDeviceSafe() regardless of the switch -
        // MUST never fire if the shadow name happens to equal the real
        // ACTIVE_MOUNT/ACTIVE_PIFINDER (typo, profile mixup, future
        // reconfiguration).
        ITextVectorProperty ShadowDeviceTP;
        IText ShadowDeviceT[1] {};
        enum { SHADOW_DEVICE };

        ISwitchVectorProperty ShadowSyncSP;
        ISwitch ShadowSyncS[2];
        enum { SHADOW_SYNC_ENABLE, SHADOW_SYNC_DISABLE };

        bool isShadowDeviceSafe() const;
        bool m_shadowAutoArmed = false; // guards auto-arm to once per device (re)appearance, not every tick
        // Found live (2026-08-28): auto-arm used to force Shadow Sync back
        // on unconditionally whenever the shadow device was present and
        // m_shadowAutoArmed hadn't been set yet this process - which is
        // true not only on a genuine "device just (re)appeared" but also
        // on every plain driver restart while the device stayed present
        // throughout, silently discarding an explicit "Disable" the user
        // had saved to config right before that restart. Resets alongside
        // m_shadowAutoArmed (same device-(re)appearance lifetime) so a
        // later disable-then-restart cycle is checked fresh each time.
        bool m_shadowSyncCheckedSavedDisable = false;
        void autoArmShadowSyncIfDevicePresent();

        // #159: guards the "binding never resolved" ERROR log to once per
        // give-up, not every tick thereafter - reset whenever isReady()
        // comes true again (a later disconnect/reconnect deserves a fresh
        // warning if it happens again). See PiFinderBridgeClient::
        // retryMissingPropertiesIfNeeded()/bindingGaveUp().
        bool m_bindingGiveUpLogged = false;

        // #227 follow-up (2026-08-19, user-requested): whatever position the
        // mount reports right after Connect() (its own idea of "where it is"
        // from before this session, or a hardware default) is exactly as
        // untrustworthy as the pre-Goto case syncMountToPiFinderPosition()
        // already fixes - found live: right after a driver reconnect, drift
        // was already >120' (over MaxSyncDriftNP), which would otherwise
        // just sit unfixed in HOLDING forever, same deadlock as before but
        // at connect-time instead of Goto-time. Reset to false in Connect();
        // TimerHit() performs exactly one unconditional Sync from PiFinder's
        // position as soon as isReady() and a fresh solve are both true, for
        // BridgeModeS that are allowed to actively command the mount
        // (Auto-correct, Goto-Forward) - never for Verify-Alert/Off, which
        // must never move/Sync the mount at all.
        //
        // Refined (2026-09-11, direct feedback, live-observed): the above
        // reasoning conflates two different situations that this in-memory
        // flag cannot tell apart - "the mount itself just (re)connected,
        // its position really is unknown" (the #227 case above) vs. "only
        // this Bridge *process* restarted (a self-heal cycle, a crash, a
        // manual restart) while the mount driver kept running the whole
        // time and never lost its own position." m_didInitialSync is reset
        // to false on every Connect() regardless of which case this is, so
        // every Bridge restart used to blindly re-Sync the mount to
        // whatever PiFinder currently reports - live-caught doing this
        // with a manually-injected "Manual one-shot seed" test position
        // during a #374 UAT session, silently overwriting a perfectly good
        // mount position with an unrelated test value. Direct feedback:
        // "eigentlich sollte die Wahrheit im INDI Treiber stehen und auch
        // einen Restart überleben" - LastKnownMountPosNP below is that
        // durable truth (survives a Bridge restart via ordinary INDI
        // config save/load, unlike this in-memory flag), and the
        // TimerHit() bootstrap now trusts the mount instead of blindly
        // re-syncing it whenever the mount's current position still
        // matches what was last known-good before this (re)start.
        bool m_didInitialSync = false;

        // Durable (survives a Bridge process restart via ordinary INDI
        // config save/load - see saveConfigItems()) record of the mount's
        // own last-seen position, refreshed whenever it moves meaningfully
        // (TimerHit(), independent of BridgeModeSP - same "always-on
        // baseline" philosophy as DriftStatusNP). Purely diagnostic
        // bookkeeping on its own; its actual purpose is read at the
        // m_didInitialSync bootstrap above, comparing this pre-restart
        // baseline against the mount's live position right now - the mount
        // itself is the ground truth here, this property is only a way to
        // remember what it was so a same-position case across a Bridge-only
        // restart can be told apart from a genuine "position unknown" case.
        // 0/0 (the IUFillNumber default) means "never saved" - same
        // RA0/Dec0-as-sentinel convention used elsewhere in this file.
        INumberVectorProperty LastKnownMountPosNP;
        INumber LastKnownMountPosN[2];
        enum { LAST_KNOWN_MOUNT_RA, LAST_KNOWN_MOUNT_DE };
        static constexpr double MOUNT_UNCHANGED_THRESHOLD_ARCMIN = 5.0;

        // Mode-Readiness-Check (2026-08-08, User request): runs whenever a
        // Coupling mode other than Off is (re-)selected. Verifies known
        // easy-to-forget preconditions instead of silently assuming them -
        // reports what it can't fix itself, auto-corrects what it safely
        // can (currently: MaxSyncDriftNP being smaller than
        // DriftThresholdNP, which would silently block every correction
        // in that gap forever). Deliberately does NOT touch
        // TELESCOPE_TRACK_STATE or anything else the user might have
        // intentionally configured - see 00090's Regel 2 in basic-memory.
        void runModeReadinessCheck();

        void handleShadowSync();

        // Coupling degree - see 00009 for the rationale of each stage.
        ISwitchVectorProperty BridgeModeSP;
        ISwitch BridgeModeS[4];
        enum { MODE_OFF, MODE_VERIFY_ALERT, MODE_AUTO_CORRECT, MODE_GOTO_FORWARD };

        // AUTO_CORRECT sends Sync or Goto/Track - separate from the above so
        // the one-shot manual actions below can also pick either.
        ISwitchVectorProperty CorrectionActionSP;
        ISwitch CorrectionActionS[2];
        enum { ACTION_SYNC, ACTION_GOTO };

        // Manual, immediate one-shot trigger (works regardless of BridgeModeSP)
        ISwitchVectorProperty ManualTriggerSP;
        ISwitch ManualTriggerS[6];
        // TRIGGER_SET_POSITION ("Telescope points here", 2026-12-05): the user says where the telescope points (the pole, or
        // a direction at a given altitude, as at the start of a session with a GoTo Dobson). Takes SYNC_TO_COORDS like
        // TRIGGER_SYNC_TO_COORDS, syncs the mount there (nothing moves) AND makes it the held position and the Push-To, as
        // "Yes, adopt" does with PiFinder's solve. Never a GoTo: the mount's own position is not known at that moment.
        enum { TRIGGER_SYNC_NOW, TRIGGER_GOTO_NOW, TRIGGER_GOTO_HELD, TRIGGER_ALIGN_HELD, TRIGGER_SYNC_TO_COORDS, TRIGGER_SET_POSITION };

        // General-purpose companion to TRIGGER_SYNC_NOW above (2026-09-09,
        // direct feedback): that trigger always makes ITS OWN fresh-CAM-
        // solve-gated choice of what to sync to (#227) - deliberately not
        // touched here, normal operation stays exactly as it was. This is
        // a different, explicit primitive: sync the mount to WHATEVER
        // RA/Dec a caller writes here, no freshness judgment made by the
        // driver at all - the caller (a GUI button, a script) already
        // decided this coordinate is the one to use. Write RA/Dec here,
        // then set TRIGGER_SYNC_TO_COORDS to fire it - same two-step
        // write-then-trigger shape SyncToCoordsN's own values follow.
        INumberVectorProperty SyncToCoordsNP;
        INumber SyncToCoordsN[2];
        enum { SYNC_TO_COORDS_RA, SYNC_TO_COORDS_DEC };

        // Emergency stop - sends TELESCOPE_ABORT_MOTION to the active mount
        // immediately, independent of Coupling mode or any in-progress
        // settle-retry cycle. Separate property from ManualTriggerSP
        // (rather than a third option there) so it's never gated behind
        // the same handler path as Sync/Goto - a panic button should stay
        // as simple and direct as possible. See #179 (found live
        // 2026-08-07: Mount Bridge had no way at all to stop the mount if
        // a settle-retry cycle went wrong, e.g. #177's missing
        // dead-reckoning made it sync onto a stale position and re-slew
        // repeatedly).
        ISwitchVectorProperty AbortMountSP;
        ISwitch AbortMountS[1];

        // #191 - automatic multi-point alignment, see
        // docs/concepts/mount_bridge_multistar_alignment.md. §4.3's core
        // sequence and §5's Sync-only ADR (already confirmed sufficient for
        // OnStep - repeated Syncs build a real multi-point model there) are
        // implemented. §4.2's candidate selection is real: points come from
        // PiFinder's own /api/nearby_bright_stars (its "Str" bright-named-
        // star catalog, altitude-filtered server-side using PiFinder's own
        // GPS location/time via skyfield) - not a fixed hardcoded set.
        // Still out of scope: §4.3's median-of-N-solves (one fresh solve
        // per point, same as everywhere else in this file), §4.5's KStars-
        // model feed (explicitly flagged there as separate/research-first).
        //
        // Slew-path/cable-wrap risk between two altitude-safe points is a
        // known gap (#218) but deliberately out of scope, not an oversight:
        // a real mount normally already protects itself (OnStep's own Slew
        // elevation Limit, most GEM/Alt-Az controllers' own axis/meridian-
        // flip limits) - the below-horizon-mid-slew symptom seen live was
        // specific to the Telescope Simulator, which has none of that.
        // Modeling per-mount slew-path geometry here would duplicate the
        // mount's own firmware and cuts against this file's generic-
        // protocol-only philosophy (see the concept doc's own ADR).
        ISwitchVectorProperty MultiPointAlignSP;
        ISwitch MultiPointAlignS[2];
        enum { ALIGN_START, ALIGN_STOP };

        // §3's configuration parameters - only the three that gate
        // candidate selection (§4.2). Median-solve-count and the KStars-
        // feed checkbox aren't implemented yet, so aren't exposed here.
        INumberVectorProperty AlignConfigNP;
        INumber AlignConfigN[3];
        enum { ALIGN_RADIUS, ALIGN_COUNT, ALIGN_MIN_ALTITUDE };

        // Preferred-direction hard filter (direct feedback, 2026-08-10,
        // found live under real sky: "vom Zenith aus wandert der PiFinder
        // sonst gerne mal in eine Region, die z.B. nicht geeignet ist" - a
        // real obstruction in one azimuth quadrant, not modeled by
        // min_altitude alone). ANY (default) keeps the previous,
        // direction-agnostic behavior. A HARD filter, not a preference -
        // matches PiFinder's own /api/nearby_bright_stars contract: too few
        // candidates in the chosen quadrant is a failure
        // (fetchAlignmentCandidates() below), not a silent fallback to
        // other directions.
        ISwitchVectorProperty AlignDirectionSP;
        ISwitch AlignDirectionS[5];
        enum { ALIGN_DIR_ANY, ALIGN_DIR_N, ALIGN_DIR_E, ALIGN_DIR_S, ALIGN_DIR_W };

        // Poll-friendly progress readout for the Control Center GUI - a
        // one-shot getProperties can't observe LOGF_INFO/LOGF_WARN messages
        // (those are ephemeral <message> elements, not a queryable
        // property), so a client that only polls properties (no persistent
        // listening connection) would otherwise see no per-point progress
        // at all, just the coarse MULTI_POINT_ALIGN Idle/Busy/Ok/Alert
        // state. POINT_INDEX is 1-based (0 = no sequence has run yet this
        // session), frozen at its last value once the sequence stops/
        // completes/errors - not reset on Stop, so "stopped at 2/4" stays
        // readable until the next Start.
        INumberVectorProperty AlignProgressNP;
        INumber AlignProgressN[3];
        enum { ALIGN_POINT_INDEX, ALIGN_POINT_COUNT, ALIGN_POINT_SYNCED };

        // 2026-09-27, direct feedback: the plain point-count progress ("1/2
        // points") gives no idea WHICH star is currently being attempted, or
        // which ones actually got synced by the end - CURRENT_NAME mirrors
        // the star name for m_alignPointNames[m_alignPointIndex] (empty
    // Lowest altitude the running alignment slew may report (see gotoAlignPoint()).
    double m_alignSlewFloorDeg { -90.0 };
        // string if PiFinder's own catalog had no name for it), updated
        // every time gotoAlignPoint() fires a new point. SYNCED_NAMES is a
        // comma-separated, growing list of every point's name that actually
        // got a verified Sync so far this sequence (reset to empty at the
        // start of each new Start) - same "only counts a real Sync, not
        // just attempted/skipped" rule as AlignProgressN[ALIGN_POINT_SYNCED].
        ITextVectorProperty AlignProgressTP;
        IText AlignProgressT[2];
        enum { ALIGN_CURRENT_NAME, ALIGN_SYNCED_NAMES };

        enum class AlignState { IDLE, STARTING, SLEWING, SETTLING, CONFIRMING, DONE };
        // With an OnStep whose controller the Bridge can read, a run is a real OnStep alignment: STARTING until the
        // controller waits for the first star, every Sync is then one of its stars, counted only when the controller counts
        // it, and a star that fails is replaced by a further candidate.
        bool m_alignOnStep = false;
        int m_alignStarsWanted = 0, m_alignStarBefore = 0;
        unsigned m_alignReadingAtSync = 0;
        double m_alignStartSent = 0.0;
        static constexpr double ONSTEP_START_WINDOW_SEC = 20.0;
        static constexpr double ONSTEP_STAR_WINDOW_SEC = 10.0;
        static constexpr int ONSTEP_SPARE_CANDIDATES = 4;
        void countAlignPoint();
        void endAlignmentRun(bool complete);
        // ALIGN_SAVE: keep the controller's model beyond a power-off. ONSTEP_ALIGNMENT: what the controller reports.
        ISwitchVectorProperty AlignSaveSP;
        ISwitch AlignSaveS[1];
        INumberVectorProperty OnStepAlignNP;
        INumber OnStepAlignN[3];
        // CONFIRMING: the Sync of this point was sent, the mount has to report it before the point counts.
        double m_alignSyncRA = 0.0, m_alignSyncDec = 0.0, m_alignSyncSent = 0.0;
        static constexpr double SYNC_TAKEN_ARCMIN = 3.0; // a tracking mount drifts well under this while it is checked
        static constexpr double SYNC_TAKEN_WINDOW_SEC = 6.0;
        // The mount's count of alignment points before this point's Sync (-1: it publishes none), and how far a mount with a
        // model may report from the synced position and still count - far beyond that the model is broken.
        int m_alignModelPointsBefore = -1;
        static constexpr double MODEL_FIT_MAX_ARCMIN = 60.0;
        AlignState m_alignState = AlignState::IDLE;
        // RA (hours) / Dec (degrees) - populated fresh by
        // fetchAlignmentCandidates() every time Start is clicked, not
        // hardcoded. Empty until a sequence has actually been started.
        std::vector<std::pair<double, double>> m_alignPoints;
        // Parallel to m_alignPoints (same index, same size) - each entry is
        // that point's name from PiFinder's own catalog response, or an
        // empty string if PiFinder returned none for it.
        std::vector<std::string> m_alignPointNames;
        size_t m_alignPointIndex = 0;
        // How many of m_alignPoints actually got a verified Sync (not just
        // attempted/skipped) - drives both AlignProgressN[ALIGN_POINT_SYNCED]
        // and advanceAlignPoint()'s final IPS_OK vs IPS_ALERT choice: a
        // sequence that skipped every single point (e.g. no fresh PiFinder
        // solve ever arrived) previously still reported IPS_OK ("sequence
        // complete"), indistinguishable from a real success - found during
        // #217's GUI-facing follow-up, where that ambiguity would otherwise
        // show up as a false "green" result.
        size_t m_alignSyncedCount = 0;
        // Comma-separated names accumulated as each point actually gets a
        // verified Sync - mirrors m_alignSyncedCount but as display text
        // (AlignProgressT[ALIGN_SYNCED_NAMES]) rather than a count.
        std::string m_alignSyncedNamesList;
        int m_alignSettleTicksRemaining = 0;
        int m_alignFreshnessWaitTicksRemaining = 0;

        // Calls PiFinder's own /api/nearby_bright_stars (no ra/dec params -
        // it centers on PiFinder's own current solved position itself, per
        // §4.2's own decision) with AlignConfigN's radius/count/
        // min_altitude, and populates m_alignPoints from the response.
        // Returns false (having already logged why) on any request/parse
        // failure or a zero-candidate response - callers must not start a
        // sequence with stale/empty m_alignPoints left over from a
        // previous attempt.
        bool fetchAlignmentCandidates(int count);

        void handleMultiPointAlignment();
        // #313: Sync the mount to a confirmed PiFinder Align, independent of
        // Coupling mode (Off excluded). Called unconditionally from
        // TimerHit() - see its definition's header comment and
        // docs/concepts/mount_bridge_sync_on_pifinder_align.md.
        void handlePiFinderAlignSync();
        void startMultiPointAlignment();
        void stopMultiPointAlignment(const char *reason);
        bool gotoAlignPoint(size_t index);
        void advanceAlignPoint();

        INumberVectorProperty DriftThresholdNP;
        INumber DriftThresholdN[1];

        // Sanity cap on the SYNC step of every automatic correction (Auto-
        // correct's plain Sync path, and the Sync+re-Goto refine pattern
        // SETTLING/HOLDING/CorrectState::SETTLING all share). Separate from
        // DriftThresholdNP, which only decides *whether* to correct at all -
        // this decides whether an automatic Sync is even plausible as a
        // small model refinement versus almost certainly a bad/outlier
        // solve. Found live (2026-08-08): a several-degree drift reading
        // (way beyond anything a real alignment-model residual would be)
        // still passed the ordinary freshness gate (#79) and got Synced to
        // the mount unconditionally, risking corrupting its model with a
        // spurious solve instead of refining it - same failure class #79
        // guards against for staleness, just for implausible magnitude
        // instead. Deliberately NOT applied to ManualTriggerSP - those are
        // one-shot, user-initiated actions where the user already has eyes
        // on the situation before clicking.
        INumberVectorProperty MaxSyncDriftNP;
        INumber MaxSyncDriftN[1];

        // Graduated slew rate for correction Gotos (2026-08-08, regraded
        // 2026-08-19): sending every correction at whatever rate happens to
        // be currently selected on the mount (found live: "Half-Max") risks
        // overshoot - real handsets have long used slower "Guide/Center"
        // rates specifically for fine centering, only using fast rates for
        // big slews (see basic-memory pifinder-stellarmate for the
        // KStars/Ekos Align research this mirrors). Picks by INDEX POSITION
        // in whatever TELESCOPE_SLEW_RATE list the mount reports (same
        // mount-agnostic philosophy as getMountType() - never assumes a
        // specific driver's item names/count).
        //
        // Originally a fixed 3-bucket (slow/medium/fast) scheme - found live
        // (2026-08-19, first real Goto-Forward test against a correctly-
        // detected Alt/Az OnStep mount, see #227) that 3 buckets waste most
        // of a mount's actual rate ladder (OnStep exposes 10 steps) and,
        // combined with the old "no pre-Goto Sync" bug below, contributed to
        // large, uncorrected residuals. Now interpolates LOGARITHMICALLY
        // across the mount's *entire* available rate count between these two
        // endpoints - drift can plausibly range from sub-arcminute (fine
        // HOLDING correction) to several hundred degrees (an unaligned
        // mount's very first Goto), and a log scale gives sensible
        // resolution across that whole range instead of only at the low end.
        static constexpr double SLEW_RATE_LOG_MIN_ARCMIN = 0.5;
        static constexpr double SLEW_RATE_LOG_MAX_ARCMIN = 21600.0; // 360 deg
        void applySlewRateForDrift(double driftArcmin);

        // Root-cause fix for #227's real-sky Goto-Forward failure
        // (2026-08-19): every path that forwards a *new* target Goto to the
        // mount used to send it unconditionally, trusting whatever internal
        // model the mount already had - fine for an already-aligned mount,
        // but the very first real Goto against a freshly-correctly-detected
        // Alt/Az OnStep mount (no prior alignment reference at all) landed
        // many degrees off, and MaxSyncDriftNP's outlier-solve heuristic
        // then refused to correct it, since a residual that large looked
        // indistinguishable from a bad solve. Fix: ALWAYS Sync the mount to
        // PiFinder's current (not target) position immediately before
        // computing/sending a new Goto - this corrects the mount's model
        // from ground truth right before it computes the slew vector, so
        // the arrival residual reflects the mount's real pointing accuracy
        // instead of compounding an unknown, possibly huge, pre-existing
        // model error. Returns false (and forwards nothing) if PiFinder has
        // no fresh solve to sync from yet - never skip the sync silently.
        bool syncMountToPiFinderPosition();

        // Records a genuinely new target (JNow, same convention as piRA/
        // piDec everywhere else in this file) as OriginalTargetNP - converts
        // to J2000 once and stores that, publishing the property. Call only
        // from the actual "this is a new target, not an ordinary correction
        // re-anchor" sites - see OriginalTargetNP's own header comment for
        // which those are.
        // chosen=false: a position the Bridge only holds after a move by hand (direction buttons, a push by hand) - it becomes the
        // hold, but not the Push-To the three Push-To buttons go back to (see PushToTargetNP).
        void setOriginalTarget(double jnowRA, double jnowDec, bool chosen = true);

        // The Push-To re-precessed to current JNow (see PushToTargetNP). Returns false if there is none yet.
        bool getPushToJNow(double &ra, double &dec);

        // Re-precesses the fixed J2000 OriginalTargetNP to current JNow -
        // same computation ORIGINAL_TARGET_DRIFT's own readout already does
        // (TimerHit()), factored out so the Fall-3 passive-drift correction
        // below can Goto back to the same true target instead of duplicating
        // the precession math. Returns false (leaves ra/dec untouched) if no
        // original target has been recorded yet - see m_haveOriginalTarget.
        bool getOriginalTargetJNow(double &ra, double &dec);

        // Horizon safety net - see its own definition/comment in the .cpp
        // for the full rationale. isAboveHorizon() is also exposed on its
        // own (not just via sendMountCoordsSafe()) in case a future caller
        // needs to check without necessarily sending anything.
        bool isAboveHorizon(double ra, double dec, double &outAltitude, double *outAzimuth = nullptr);
        // allowBelowHorizon: only for ONE explicit Sync the user confirmed (ARM_SYNC_BELOW_HORIZON, #834 step 6); everything else,
        // also the checks on the numbers themselves, stays as it was. Default false = every existing caller unchanged.
        bool sendMountCoordsSafe(double ra, double dec, const char *coordSetName, bool allowBelowHorizon = false);

        // Auto-correct only fires off a position PiFinder itself reports as
        // a real, recent camera solve (via /api/status - see #79/#107 in
        // basic-memory pifinder-stellarmate: LX200 has no room to carry this,
        // so it's fetched separately over HTTP). This is the max age of that
        // solve for a correction to still be considered trustworthy.
        INumberVectorProperty SolveFreshnessMaxAgeNP;
        INumber SolveFreshnessMaxAgeN[1];

        // Read-only: last computed drift between PiFinder and the mount, for
        // the VERIFY_ALERT mode and general visibility.
        INumberVectorProperty DriftStatusNP;
        INumber DriftStatusN[1];

        // §8.8 (docs/concepts/session_start_position_reconciliation.md): the
        // mount's own altitude, computed continuously (every TimerHit(),
        // mode-independent - same reasoning as DriftStatusNP just above)
        // from whatever EQUATORIAL_EOD_COORD the mount is already reporting
        // (m_client->getMountRADE(), already snooped, no new subscription).
        // Reuses isAboveHorizon()'s own math rather than a second,
        // independently-maintained calculation that could drift out of sync
        // with the actual safety gate sendMountCoordsSafe() enforces. State
        // mirrors that same margin: IPS_ALERT when at/below
        // HORIZON_SAFETY_MARGIN_DEG, IPS_OK otherwise. Not published at all
        // until the mount has reported a first real position (no "0.0" or
        // "90.0" placeholder flashed before that).
        INumberVectorProperty MountHorizonStatusNP;
        INumber MountHorizonStatusN[2]; // ALTITUDE_DEG, AZIMUTH_DEG

        // PiFinder's own current altitude, mirroring MountHorizonStatusNP
        // just above but for the *other* side of a Sync (2026-09-11, direct
        // feedback: a Sync-from-PiFinder attempt with PiFinder's own
        // position below the horizon was silently refused by
        // sendMountCoordsSafe() with nothing but a log line and a toast the
        // user only saw by chance - "ich schaue nachts im Feld nicht ins
        // INDI Log". This lets the Control Center pre-empt the button
        // instead of letting the user find out after clicking). Computed
        // from the same fetchFreshPiFinderPosition() TimerHit() already
        // calls for the drift readout - no extra HTTP round trip. Same
        // IPS_ALERT/IPS_OK convention and "not published until a first
        // reading exists" rule as MountHorizonStatusNP.
        INumberVectorProperty PiFinderHorizonStatusNP;
        INumber PiFinderHorizonStatusN[2]; // ALTITUDE_DEG, AZIMUTH_DEG

        // Sky Position Panel (docs/concepts/sky_position_panel.md, issue #600):
        // where the last Goto target and the held target are in the sky, same
        // ALTITUDE_DEG/AZIMUTH_DEG elements and OK (above) / ALERT (below)
        // convention as the two properties above; IPS_IDLE = no such target.
        // Azimuth is in degrees from north (east 90), not libnova's south-based value.
        INumberVectorProperty GotoTargetHorizonStatusNP;
        INumber GotoTargetHorizonStatusN[2];
        INumberVectorProperty HeldTargetHorizonStatusNP;
        INumber HeldTargetHorizonStatusN[2];

        // Target transparency (docs/concepts/mount_bridge_target_transparency.md, slice 2, #657): the Target as it was
        // REQUESTED - the last GoTo target any client sent to the mount or to the PiFinder device (JNow) - and how far
        // PiFinder's solved position is from it. Read-only, display only: nothing in this driver reads it back, and hand
        // moves, Syncs and reposition adoption do not change it (it only follows the clients' own target properties).
        // State: IPS_IDLE = no target yet; IPS_OK = OFFSET_ARCMIN is current (fresh PiFinder solve this tick);
        // IPS_BUSY = target known, but PiFinder has no fresh solve now, so OFFSET_ARCMIN is the last value (or 0).
        // AGE_SEC: seconds since this Bridge saw the target change (0 = unknown). SOURCE: "Mount" or "PiFinder".
        enum { TARGET_STATUS_RA, TARGET_STATUS_DEC, TARGET_STATUS_OFFSET, TARGET_STATUS_AGE };

        // Positioning status (docs/concepts/mount_bridge_target_transparency.md §12, #665): what the Bridge is doing about getting
        // the scope onto the target right now, so the user knows whether to keep their hands off the hand controller. Read-only,
        // derived from the existing forward/correct state machines (it changes none of them). HANDS_OFF is 1 while the Bridge
        // moves the mount or verifies the arrival (SLEWING, REFINING, VERIFYING). Phases (POSITIONING_PHASE.PHASE): IDLE, SLEWING
        // (first slew), VERIFYING (waiting for a PiFinder solve), REFINING (a corrective slew after a Sync), ON_TARGET, GAVE_UP, OFF_TARGET (mount and PiFinder agree, away from the GoTo target)
        // (retry budget used up or residual beyond the sync sanity limit), HOLDING. State: Busy = hands off, Ok = on target or
        // holding, Alert = gave up, Idle = nothing going on.
        enum { POSITIONING_ATTEMPT, POSITIONING_ATTEMPTS_MAX, POSITIONING_RESIDUAL, POSITIONING_ELAPSED, POSITIONING_TO_GO,
               POSITIONING_SOLVE_AGE, POSITIONING_HANDS_OFF };
        INumberVectorProperty PositioningStatusNP;
        INumber PositioningStatusN[7];
        ITextVectorProperty PositioningPhaseTP;
        IText PositioningPhaseT[2]; // PHASE, and REASON: why nothing is corrected while HOLDING (empty: nothing to explain)
        std::string m_holdReason;
        static std::string distanceText(double arcmin);
        enum class PositioningResult { NONE, ON_TARGET, GAVE_UP, OFF_TARGET };
        PositioningResult m_positioningResult = PositioningResult::NONE;
        double m_positioningResidual = 0.0;      // arcmin left at the last verification
        int m_positioningAttempts = 0;           // refine attempts used in the last or current move
        double m_positioningStart = 0.0;         // epoch seconds at which the current hands-off stretch began
        double m_positioningElapsedFinal = 0.0;  // length of the last finished stretch
        bool m_positioningHandsOff = false;
        void setPositioningResult(PositioningResult result, double residualArcmin);
        // After a slew the mount must report the position it was sent to. If it does not (wrong alignment model, a limit, an aborted
        // slew), say so and do not Sync: a Sync on top of a wrong model only adds to it. Returns true if the mount arrived.
        bool mountArrivedWhereSent(double sentRA, double sentDec, double mountRA, double mountDec);
        static constexpr double MOUNT_ARRIVAL_LIMIT_ARCMIN = 60.0;
        // Landing correction without Sync (#747 §6, measured in §2 item 7). Only where a Sync demonstrably adds a model point and
        // the effect was measured: the Telescope Simulator (it publishes the INDI alignment subsystem point set). Every other mount keeps
        // the Sync. A correction there must not grow the model: each Sync at a different target with a different landing error
        // became one more point and the SVD model contradicted itself (#744). Used by the arrival refinement in
        // handleGotoForward() and by syncMountToPiFinderPosition() (no Sync before a GoTo while mount and PiFinder agree).
        bool landingCorrectionWithoutSync() const;
        // GoTo to the target shifted by (target - PiFinder), measured from where the mount reports itself; no Sync.
        bool sendShiftedGoto(double targetRA, double targetDec, double piRA, double piDec);
        void publishPositioningStatus();
        INumberVectorProperty TargetStatusNP;
        INumber TargetStatusN[4];
        ITextVectorProperty TargetStatusSourceTP;
        IText TargetStatusSourceT[1];

        // The observer location every altitude/azimuth above was computed
        // with (LAT north, LONG east, degrees). IPS_IDLE = unknown: then the
        // altitude values above are the fail-open placeholder (90) and must
        // not be drawn.
        INumberVectorProperty ObserverLocationNP;
        INumber ObserverLocationN[2];
        bool resolveObserverLocation(double &lat, double &lon);
        bool horizontalPosition(double ra, double dec, double &outAltitude, double &outAzimuth);
        void publishSkyPanelExtras(bool havePiFinderPosition, double piRA, double piDec);

        // Result of a manual Sync in the INDI log (issue #609): after a Sync is sent to the
        // mount, its reported position is checked for a few seconds and the outcome logged
        // (INFO took it / WARN did not). Levels follow the rest of this driver: INFO a
        // success, WARN "accepted but not confirmed", ERROR failed or refused.
        struct PendingSyncVerify
        {
            bool active = false;
            // TRIGGER_SET_POSITION (2026-12-05): hold the spot only once the mount reports it. Until then the Bridge holds
            // nothing, so it never chases a spot the mount did not take with a GoTo (seen live: a Telescope Simulator whose own
            // alignment model turned the Sync into a point 28 deg away, and HOLDING re-issued GoTos to the spot every 2 s).
            bool holdWhenTaken = false;
            double ra = 0.0;  // hours, JNow
            double dec = 0.0; // degrees
            long start = 0;
            double lastOffArcmin = -1.0; // last position check, -1 = none readable yet
        } m_syncVerify;
        void startSyncVerification(double ra, double dec);
        void checkPendingSyncVerification();
        void publishTargetHorizon(INumberVectorProperty &np, INumber *n, bool have, double ra, double dec);
        long m_locCacheTime = 0;
        bool m_locCacheKnown = false;
        double m_locCacheLat = 0.0;
        double m_locCacheLon = 0.0;
        std::string m_locSource;

        // Distinct from DriftStatusNP (mount vs PiFinder agreement) and
        // m_lastForwardedRA/Dec below (the tactical "held target", which
        // legitimately gets re-anchored by every ordinary correction - see
        // HOLDING's own Sync+re-Goto). This is the FIXED J2000 coordinate of
        // the last genuinely new target (a real forwarded Goto, or a
        // confirmed external reposition) - never updated by an ordinary
        // drift correction. Found live (2026-09-03): DriftStatusNP alone
        // cannot see a slow "random walk" away from what the user actually
        // asked for, since every correction re-anchors to PiFinder's own
        // latest reading - if that reading drifts even a little each cycle,
        // mount and PiFinder stay in perfect agreement with EACH OTHER
        // while both wander from the true original target. Stored in J2000
        // (not JNow, unlike m_lastForwardedRA/Dec) because JNow itself keeps
        // changing with time - a JNow value captured once and compared
        // against a later JNow reading would show spurious "drift" that is
        // really just precession accumulating over the elapsed time. See
        // docs/concepts/coordinate_pipeline_reference.md.
        INumberVectorProperty OriginalTargetNP;
        INumber OriginalTargetN[2];
        enum { ORIGINAL_TARGET_RA, ORIGINAL_TARGET_DE };
        bool m_haveOriginalTarget = false;
        double m_originalTargetRA_J2000 = std::nan("");
        double m_originalTargetDec_J2000 = std::nan("");

        // The Push-To: the last target somebody chose (a GoTo from any client or the hand controller, a push-to on PiFinder, Adopt
        // this position), J2000. A move by hand does not change it, while OriginalTargetNP (what the Bridge holds) follows the hand
        // move. "Send Push-To to PiFinder", "Goto Push-To", "Revert to Push-To" and the blue cross use this one (Axel, 2026-12-03:
        // after a hand move the Push-To had become the new position, so the three buttons went to where the scope already was).
        INumberVectorProperty PushToTargetNP;
        INumber PushToTargetN[2];
        bool m_havePushTo = false;
        double m_pushToRA_J2000 = std::nan("");
        double m_pushToDec_J2000 = std::nan("");

        // Read-only: current separation between PiFinder's live position and
        // OriginalTargetNP above (re-precessed to current JNow each tick for
        // a fair comparison) - the actual "hold the GoTo'd target" metric,
        // distinct from DriftStatusNP's "mount agrees with PiFinder" metric.
        // Diagnostic only - deliberately does NOT trigger its own
        // correction (see its own TimerHit()-site comment for why): the
        // existing HOLDING/Fall-4 machinery already keeps mount and PiFinder
        // converged on whatever PiFinder itself currently, freshly reports,
        // which is this system's whole trust model (a real camera solve
        // outranks a mount's own tracking model) - this metric exists to
        // make a legitimate multi-correction wander *visible*, not to fight
        // the trust model with a second, competing corrector.
        INumberVectorProperty OriginalTargetDriftNP;
        INumber OriginalTargetDriftN[1];
        long m_lastOriginalTargetDriftWarnTime = 0;

        // MODE_GOTO_FORWARD state machine: forwards a *new* push-to target
        // to the mount immediately (event-driven, unlike the drift-polling
        // modes above), then waits for the mount to finish slewing and for
        // PiFinder to produce a fresh plate-solve of the arrival position
        // before auto-correcting any residual error. See 00009/00012 in
        // basic-memory pifinder-stellarmate for the design rationale.
        //
        // HOLDING (added for #171's follow-up): after a successful (or
        // exhausted) SETTLING, don't just go quiet - the whole point of a
        // push-to is that the mount then *holds* that target, same as any
        // other coupling mode. HOLDING watches for either a new push-to
        // target (same as IDLE) or the held target drifting past Threshold
        // (same Sync+re-Goto correction as SETTLING, just re-triggered on
        // an ongoing basis instead of only right after arrival) - found
        // live (2026-08-07): without this, normal mount tracking drift went
        // completely uncorrected once Goto-Forward settled once.
        enum class ForwardState { IDLE, SLEWING, SETTLING, HOLDING };
        ForwardState m_forwardState = ForwardState::IDLE;
        double m_lastForwardedRA = std::nan("");
        double m_lastForwardedDec = std::nan("");

        // Set right before pushing a confirmed external mount reposition to
        // PiFinder itself (see handleRepositionDetection()'s three adoption
        // sites and docs/concepts/mount_bridge_reposition_notifies_pifinder.md)
        // - that push changes PiFinder's own TARGET_EOD_COORD, which
        // consumePiFinderTargetPending() would otherwise see as "a human just
        // pushed-to a new target" and forward straight back to the mount as a
        // redundant Goto (the mount is already there - that's the whole
        // point of the push). consumeGenuinePiFinderTargetPending() compares
        // against this to recognize and skip exactly that one echo, then
        // clears it back to NaN so it can't suppress any later, genuinely new
        // push-to that happens to land on the same coordinates.
        double m_lastNotifiedPiFinderRA = std::nan("");
        double m_lastNotifiedPiFinderDec = std::nan("");
        // Found live (2026-09-07): 0.1 was too tight and let one real echo
        // through as a "genuinely new" target, triggering exactly the
        // redundant bounce-back Goto this guard exists to prevent. Root
        // cause verified in lx200_pifinder.cpp's own :Sr#/:Sd# push-to
        // commands (lines ~372/380): RA is sent as whole seconds-of-time
        // (":Sr%02d:%02d:%02d#", 1s = 15" = 0.25' of RA-degrees before
        // cos(dec) compression), Dec as whole arcseconds - a round trip
        // through this text protocol can lose up to ~0.125' at the
        // celestial equator (less at higher Dec) even with no genuine
        // change at all. 1.0 gives a wide safety margin over that
        // quantization noise while staying far tighter than any real
        // distance between two actually-different sky objects.
        static constexpr double ECHO_MATCH_THRESHOLD_ARCMIN = 1.0;

        // #313: last PiFinder Align (/api/status "last_align_time" epoch) this
        // driver has already acted on. NaN = none seen yet this connection;
        // the first sighting is adopted silently (a pre-existing Align must
        // not fire a Sync on every reconnect), every later increase triggers
        // one sendMountCoordsSafe(..., "SYNC"). m_alignSyncPendingSince (0 =
        // nothing pending) bounds the retry when a new Align can't be actioned
        // immediately (mount slewing, Multi-Point run active, Sync failing).
        double m_lastAlignSyncTime = std::nan("");
        long m_alignSyncPendingSince = 0;
        // How long handlePiFinderAlignSync() keeps retrying a pending Align
        // Sync (mount slewing / Multi-Point run active / Sync failing) before
        // giving up on that one event with a warning.
        static constexpr int ALIGN_SYNC_RETRY_MAX_SEC = 45;

        // A genuinely new target event (consumePiFinderTargetPending()) was
        // seen, but syncMountToPiFinderPosition() couldn't run yet (no fresh
        // PiFinder solve at that exact tick) - remember the intent and keep
        // retrying the sync every tick, using whatever target is *currently*
        // selected (getPiFinderTargetRADE() is non-consuming), instead of
        // silently dropping the user's target selection because one tick
        // was unlucky. Cleared once the sync succeeds and the Goto fires.
        bool m_forwardAwaitingSync = false;
        int m_settleTicksRemaining = 0;
        static constexpr int SETTLE_TICKS = 3; // poll cycles to wait before even checking for a fresh solve

        // SETTLE_TICKS alone doesn't guarantee PiFinder has actually produced
        // a new camera solve by then - it may still be reporting an
        // IMU-interpolated position left over from before/during the slew.
        // Trusting that as arrival truth would Sync the mount to a guessed
        // position instead of a verified one, corrupting its model instead
        // of correcting it. Found live (2026-08-07): this caused PiFinder's
        // own reported position to overshoot the target and the mount to
        // never converge across retries - same failure class #79 already
        // guards against for Auto-Correct, just missing here. Bounded so a
        // stuck/slow solver can't stall a settle attempt forever.
        int m_freshnessWaitTicksRemaining = 0;
        static constexpr int MAX_FRESHNESS_WAIT_TICKS = 10;

        // A residual after arrival usually means the mount's own model was
        // slightly off at this sky position - Sync corrects that model with
        // PiFinder's solve, then re-issuing the Goto (now benefiting from
        // the corrected model) should land closer. Bounded so a genuinely
        // noisy solve can't loop forever chasing it.
        int m_settleRetriesRemaining = 0;
        static constexpr int MAX_SETTLE_RETRIES = 3;

        void handleGotoForward();

        // Wraps m_client->consumePiFinderTargetPending() with the echo check
        // above (m_lastNotifiedPiFinderRA/Dec) - both of handleGotoForward()'s
        // consumePiFinderTargetPending() call sites (IDLE, HOLDING) need the
        // exact same "is this our own echo?" logic, so it lives here once
        // rather than duplicated at each. targetRA/targetDec are
        // getPiFinderTargetRADE()'s already-current-tick values (non-
        // consuming), passed in rather than re-read, since the caller
        // already has them.
        bool consumeGenuinePiFinderTargetPending(double targetRA, double targetDec);

        // Pushes a confirmed external mount reposition to PiFinder itself
        // (same primitive the manual "Align to Held Target" button already
        // uses) and records it in m_lastNotifiedPiFinderRA/Dec so the
        // resulting echo is recognized and skipped (see
        // consumeGenuinePiFinderTargetPending() above and
        // docs/concepts/mount_bridge_reposition_notifies_pifinder.md).
        // Failure is logged only - PiFinder not receiving this is not a
        // reason to fail the reposition adoption itself, whose correctness
        // doesn't depend on it.
        void notifyPiFinderOfReposition(double ra, double dec);

        // What other clients do to the mount (PiFinderBridgeClient::consumeMountEvent()), once per tick before reposition
        // detection. A GoTo sent to the mount is treated like a push-to on PiFinder: its coordinates are the target, and after
        // the slew the same verify / Sync / re-Goto sequence runs (#658, concept mount_bridge_target_transparency.md §4.1).
        // A stop or a direction button ends that sequence.
        void handleMountClientEvents();
        void followMountGoto(double ra, double dec);
        void refineOwnGoto(double ra, double dec);
        void endRefining(bool stopped);
        // A mount GoTo from another client is under way: it may not show as Busy yet (or at all), so SLEWING also waits until
        // the mount has stood still for FOREIGN_GOTO_STILL_SEC.
        bool m_foreignGotoSettling = false;
        // handleGotoForward(): the RA0/Dec0 target warning was already given for the current stretch at 0/0 (say it once).
        bool m_targetAtOriginWarned = false;
        double m_foreignGotoSeenEpoch = 0.0;
        static constexpr double FOREIGN_GOTO_STILL_SEC = 4.0;
        // Until the next GoTo (or a coupling change, or a manual trigger) the Bridge starts no movement on its own. Set when
        // somebody stopped the mount, when an alignment ended, and when a target was not reached after all attempts - without
        // that last one the holding logic restarted the same Goto with fresh attempts every 12 s, for ever (found live
        // 2026-11-27: a mount whose alignment model lands 23' off every time).
        bool m_waitForNextGoto = false;
        double m_lastPiSolveEpoch = 0.0; // exposure end of this tick's PiFinder frame (0: none yet)
        // The external movement being watched is another client's Sync: no movement, the mount is not synced back at once.
        bool m_externalMoveWasSync = false;
        static constexpr double FOREIGN_SYNC_WINDOW_SEC = 8.0;

        // MODE_AUTO_CORRECT with CorrectionActionS[ACTION_GOTO]: mirrors
        // handleGotoForward()'s arrival-verify-and-refine pattern (#170 -
        // blindly re-issuing a Goto to wherever PiFinder currently reports,
        // every single tick drift exceeds threshold, never corrects the
        // mount's own alignment-model error, so each Goto lands off by
        // roughly that same fixed error and drift climbs straight back up
        // right after - never actually converges on the target). Kept as a
        // separate state machine rather than reusing ForwardState/
        // handleGotoForward(): that one is driven by a discrete *new*
        // PiFinder push-to target event; this one is driven by continuous
        // drift-exceeds-threshold and needs to hand control back to normal
        // per-tick monitoring once a correction settles, not wait for a
        // "new target" event that may never come.
        enum class CorrectState { IDLE, SLEWING, SETTLING };
        CorrectState m_correctState = CorrectState::IDLE;

        // #231: "Coupling off" stops a slew the Bridge started itself - and only that one. Epoch of its last GoTo to the
        // mount while that may still be running, 0 otherwise (arrived, or somebody else's GoTo / stop / buttons took over).
        double m_ownGotoEpoch = 0.0;
        // A mount shows a new GoTo as moving within this time.
        static constexpr double OWN_GOTO_START_SEC = 5.0;
        bool ownGotoRunning() const;
        double m_correctTargetRA = std::nan("");
        double m_correctTargetDec = std::nan("");
        int m_correctSettleTicksRemaining = 0;
        int m_correctFreshnessWaitTicksRemaining = 0;
        int m_correctSettleRetriesRemaining = 0;

        void handleAutoCorrectGoto(bool exceeded, double piRA, double piDec, double drift, double threshold);

        // Reposition Detection (#178, 2026-08-08) - see
        // docs/concepts/mount_bridge_reposition_detection.md for the full
        // design (decision matrix, sequence diagrams, ADR). Runs as a
        // shared pre-check in TimerHit(), before handleGotoForward()/
        // handleAutoCorrectGoto() - classifies every PiFinder-vs-mount
        // disagreement instead of blindly treating all of them as
        // "ordinary drift to correct":
        //   - Mount busy/moved, but NEITHER of our own state machines just
        //     commanded it (SLEWING) -> an external client did (hand-paddle
        //     over its own direct TCP/WiFi link to the mount controller,
        //     SkySafari, the OnStep app, KStars-GoTo-on-the-mount - all
        //     indistinguishable from each other and not distinguished on
        //     purpose, see the concept doc's Architecture section). Wait
        //     for it to finish + a fresh PiFinder solve, then adopt the new
        //     position as the held target - no Sync/Goto needed, the
        //     mount's own model is already correct since real motor motion
        //     was involved.
        //   - No command signal at all, but PiFinder-vs-mount disagree by
        //     more than the sky's own physical speed limit could produce
        //     since the last confirmed-good position -> the mount's
        //     internal model itself is stale (classic case: clutch open,
        //     OTA moved by hand without the motor/encoders registering it -
        //     live-verified 2026-08-08, see basic-memory 00093). Genuinely
        //     ambiguous whether this was deliberate (User: normal practice
        //     on friction-clutch mounts, incl. occasionally this EQ-6) or
        //     accidental - ask via ShadowSync-style low-friction
        //     confirmation rather than guessing either way.
        // Returns true if this tick was fully handled here (external slew
        // in progress or just adopted, or a Fall-4 confirmation is pending/
        // just resolved) - callers must skip their own normal handling for
        // this tick in that case, so the old per-mode Sync+re-Goto logic
        // never fires on the same drift a pending confirmation is already
        // watching.
        bool handleRepositionDetection(bool havePositions, double piRA, double piDec, double mountRA,
                                        double mountDec, double drift);

        // True while we're watching a mount slew we did NOT ourselves just
        // command (i.e. neither ForwardState::SLEWING nor
        // CorrectState::SLEWING) - sudden onset is what proves "someone
        // else is driving this mount right now" (see 3.1/3.2 in the concept
        // doc: the INDI driver reflects the mount controller's real state
        // regardless of which external client caused it, so Mount Bridge
        // never needs to know *which* one - only that it wasn't itself).
        bool m_externalSlewInProgress = false;

        // Fall-2 onset detection (2026-08-08 revision) - compares the
        // mount's own EQUATORIAL_EOD_COORD tick-to-tick instead of watching
        // for an IPS_BUSY state. Found live: a real, small/fast external
        // Sync+Goto (~20', the exact "hand-paddle nudge" scenario #178 is
        // meant to support) never produced an observable Busy state at all -
        // verified via a raw INDI wire capture on port 7624, state stayed
        // "Idle" throughout. isMountSlewing() is reliable for OUR OWN larger
        // Goto-Forward/Auto-correct moves elsewhere in this file (unchanged,
        // still fine there) but cannot be trusted as the *detection* signal
        // for Fall 2, at any poll rate - the edge it would need to be caught
        // on may simply never exist on the wire. A tick-to-tick position
        // delta needs no such edge - any real movement shows up, however
        // fast. Distinguished from passive drift (no tracking - see
        // MAX_SIDEREAL_DRIFT_ARCMIN_PER_SEC's own comment: deliberate
        // routine practice on this friction-clutch mount) using the exact
        // same physical plausibility bound Fall 3/4 already uses, applied
        // here to the mount's own movement rather than the PiFinder-vs-
        // mount difference.
        double m_lastPolledMountRA = std::nan("");
        double m_lastPolledMountDec = std::nan("");
        long m_lastPolledMountTime = 0;

        // 2026-09-18, direct feedback (basic-memory pifinder-stellarmate/
        // 00169): PIFINDER_HORIZON_STATUS.ALTITUDE_DEG used to only update
        // `if (havePiFinderPosition)` - a missing/stale solve froze it at
        // whatever it last showed (often its 0 startup default), even
        // though it's a pure display property that never drives the mount
        // and could keep showing the last genuinely known position instead.
        // Remembered here (in memory, no extra HTTP call - reuses whatever
        // TimerHit() already fetched this tick) so the display can fall back
        // to "last known, N seconds old" instead of freezing silently. Never
        // used for anything that actually moves the mount (Sync/Goto/drift
        // correction still require a currently-fresh solve, unchanged).
        double m_lastKnownPiFinderRA = std::nan("");
        double m_lastKnownPiFinderDec = std::nan("");
        long m_lastKnownPiFinderPositionTime = 0;

        // Once a genuine external move is detected, give the mount a few
        // ticks to physically finish settling before trusting its position -
        // same reasoning/constant as SETTLE_TICKS for our own moves, since
        // isMountSlewing() can't reliably tell us "still moving" here either.
        int m_externalSettleTicksRemaining = 0;

        // Timestamp of the last position Mount Bridge is confident is
        // correct (either a just-adopted reposition, or the last
        // successful HOLDING/SETTLING correction) - the reference point the
        // physical drift-rate classification measures elapsed time from.
        // Deliberately time_t via std::time(), matching isPiFinderSolveFresh()'s
        // own existing timestamp convention elsewhere in this file.
        long m_lastConfirmedGoodTime = 0;
        static constexpr double MAX_SIDEREAL_DRIFT_ARCMIN_PER_SEC = 0.35; // measured live 2026-08-08 (~0.25-0.3'/s), generous margin

        // #659: when the mount last moved (epoch seconds, same clock as PiFinder's last_solve_success), tracked every
        // tick by updateMountMotionTracker(). Auto-correct (Sync) only syncs to a frame whose exposure ended at least
        // MOUNT_STOP_SOLVE_MARGIN_SEC after that.
        void updateMountMotionTracker();
        double m_lastMountMotionEpoch = 0.0;
        double m_motionPrevRA = std::numeric_limits<double>::quiet_NaN();
        double m_motionPrevDec = std::numeric_limits<double>::quiet_NaN();
        double m_motionPrevEpoch = 0.0;
        static constexpr double MOUNT_STOP_SOLVE_MARGIN_SEC = 1.0;      // covers the exposure itself and readout latency
        static constexpr double MOUNT_MOTION_TOLERANCE_ARCMIN = 0.5;   // readout jitter / guide pulses are not "moving"

        // Found live (2026-08-08): right after a restart/mode-switch,
        // m_lastConfirmedGoodTime gets baselined on the very first tick
        // regardless of how much drift already exists (e.g. accumulated
        // during the restart itself, or left over from before) - the very
        // NEXT tick then judges that pre-existing drift against only ~1
        // poll interval of elapsed time, almost always exceeding the
        // physical plausibility bound and misfiring Fall 4 before the
        // existing, proven HOLDING/Auto-correct mechanism ever got a
        // chance to just fix it normally. Fix: the rate-based Fall-3/4
        // judgment only activates once a genuine confirmed-good moment
        // (drift already within Threshold) has actually been observed
        // since the last reset - until then, defer entirely to the
        // existing correction logic (still backstopped by MaxSyncDriftNP).
        bool m_repositionBaselineTrusted = false;

        // Rate-limits the "no trusted baseline yet" warning below (fires
        // once per occurrence, not every tick, while the condition
        // persists) - found live (2026-08-27): without a baseline, a large
        // drift just sits there silently forever (correctly not auto-
        // corrected - see m_repositionBaselineTrusted's own comment - but
        // previously with zero explanation of why nothing was happening
        // or what to do about it).
        long m_lastUntrustedBaselineWarnTime = 0;

        // Found live (2026-08-28): all three "drift exceeds MaxSyncDriftNP,
        // holding instead of syncing" warnings (Goto-Forward's HOLDING,
        // Auto-correct's plain-Sync branch, Auto-correct's Goto-refine
        // HOLDING-equivalent) previously re-logged every single tick for as
        // long as the condition persisted (every ~1-2s at real solve rate) -
        // spamming the log without adding information after the first
        // occurrence. One shared timestamp is safe across all three sites:
        // Goto-Forward and Auto-correct are mutually exclusive modes (and
        // Auto-correct's two actions are themselves mutually exclusive), so
        // at most one of the three can ever fire in a given tick.
        long m_lastMaxSyncDriftWarnTime = 0;

        // Fall 4 (clutch/disturbance) pending-confirmation state - a
        // ShadowSync-style low-friction Yes/No, not a full manual-Sync
        // workflow. Times out to an automatic "No" (revert) rather than
        // sitting on a stale position indefinitely if nobody answers.
        bool m_repositionConfirmPending = false;
        // The question stays open until it is answered - there is no time limit and nothing moves meanwhile. It is withdrawn
        // when it no longer applies: a new target, the mount moving, or mount and PiFinder agreeing again.
        void withdrawRepositionQuestion(const char *why);

        // BRIDGE_BINDING: whether the Bridge reads its mount and PiFinder at all (Ok), still waits (Busy) or has given up
        // waiting (Alert, MISSING names the devices). The page shows a blind Bridge in red instead of green.
        ITextVectorProperty BindingTP;
        IText BindingT[1];
        void publishBinding();

        // A GoTo started on an OnStep hand controller or app never appears in INDI (#658): it is read from the controller
        // (onstep_watcher.h), as is an alignment running there - during that the Bridge neither moves nor syncs the mount,
        // because OnStep counts a Sync as an alignment star.
        OnStepWatcher m_onstep;
        bool m_onstepAligning = false;
        static constexpr double CONTROLLER_GOTO_DELAY_SEC = 1.5;  // time for INDI to report the same GoTo
        static constexpr double CONTROLLER_GOTO_KNOWN_SEC = 30.0;
        ITextVectorProperty OnStepWatchTP;
        IText OnStepWatchT[1];
        void handleOnStepController();
        // A GoTo of the hand controller on a line the Bridge cannot read (USB): the INDI OnStep driver reports the slew, not its
        // target - where it ends is the target (docs/concepts/onstep_driver_controller_goto.md, way A).
        static constexpr double CONTROLLER_SLEW_QUIET_SEC = 2.0;
        void followUnreadControllerSlew();

        // "Park is park" (owner, 2026-11-28): a mount that parks or goes home - from any client or the hand controller - is not
        // synced, its position is nobody's target, and nothing is moved until the next GoTo.
        bool mountResting() const;
        void handleParkAndHome();
        unsigned m_parkOrHomeStartsSeen = 0;

        // A mount with an alignment of its own that the Bridge cannot see running (owner, 2026-11-28): set per mount, the Bridge
        // never syncs it on its own - GoTos somebody asks for are verified and refined as usual. A difference left standing is
        // offered as a Sync (MOUNT_SYNC_OFFER; "Sync mount from PiFinder").
        // How certain a plate solve has to be to be used at all (solveTooWeak() in the .cpp).
        INumberVectorProperty SolveCertaintyNP;
        INumber SolveCertaintyN[1];

        ISwitchVectorProperty OwnAlignmentSP;
        ISwitch OwnAlignmentS[2];
        enum { OWN_ALIGNMENT_ON, OWN_ALIGNMENT_OFF };
        ITextVectorProperty OwnAlignmentMountsTP;
        IText OwnAlignmentMountsT[1];
        INumberVectorProperty SyncOfferNP;
        INumber SyncOfferN[1];
        std::vector<std::string> ownAlignmentMounts() const;
        bool ownAlignment() const;
        void publishOwnAlignment();
        void publishSyncOffer(bool havePositions, double drift);

        // Where the mount was when a hold began, and whether a GoTo was sent while held: an alignment that moved the mount
        // without any command (turned by hand controller) is one the Bridge keeps off after, too.
        double m_holdStartRA = 0.0, m_holdStartDec = 0.0;
        long m_holdStartTime = 0;
        bool m_gotoDuringHold = false;
        static constexpr int REPEAT_WARNING_SEC = 45;
        // #834 step 6: "Sync anyway" below the horizon. Off by default, never saved; switched on by the Control Center after the
        // user confirmed, valid for ARM_SYNC_BELOW_HORIZON_SEC and for one Sync to explicit coordinates, then off again.
        ISwitchVectorProperty ArmSyncBelowHorizonSP;
        ISwitch ArmSyncBelowHorizonS[1];
        double m_syncBelowHorizonArmedAt = 0.0;
        static constexpr double ARM_SYNC_BELOW_HORIZON_SEC = 60.0;
        bool takeSyncBelowHorizonArm();
        void disarmSyncBelowHorizon();
        ISwitchVectorProperty RepositionConfirmSP;
        ISwitch RepositionConfirmS[2];
        enum { REPOSITION_CONFIRM_YES, REPOSITION_CONFIRM_NO };

        // #372, docs/concepts/mount_bridge_external_hold.md: set by the
        // Control Center's guiding watchdog while Ekos reports guiding
        // active - gates every *acting* TimerHit() path (Auto-correct's
        // Sync/Goto, Goto-Forward, Reposition-Detection's reaction,
        // handlePiFinderAlignSync()) while leaving every *observing* one
        // live (drift computation, DriftStatusNP, horizon/target-source
        // bookkeeping, the passive "disagree by N arcmin" warning). Checked
        // directly as ExternalHoldS[EXTERNAL_HOLD_ON].s == ISS_ON at each
        // gate, matching this file's existing BridgeModeS/CorrectionActionS
        // convention - no separate cached bool to keep in sync.
        // Deliberately NOT persisted (no saveConfig() call anywhere for
        // this property) - a live, externally-driven state, meaningless to
        // restore across a restart; always starts HOLD_OFF on (re)connect.
        ISwitchVectorProperty ExternalHoldSP;
        ISwitch ExternalHoldS[2];
        enum { EXTERNAL_HOLD_ON, EXTERNAL_HOLD_OFF };

        // Free-text reason (e.g. "guiding") shown alongside the switch
        // above - purely informational, the driver never reads its own
        // content, only republishes what the Control Center wrote. The
        // concept doc marked this IP_RO (read-only to an ordinary INDI
        // client such as the Control Panel); implemented here as IP_RW
        // instead, since INDI has no "read-only to everyone except our own
        // Control Center" permission tier - the CC is the one thing that
        // actually needs to set it. Cleared to "" on release.
        ITextVectorProperty ExternalHoldReasonTP;
        IText ExternalHoldReasonT[1];

        // What happened to the mount while it was held: Syncs sent by another client (Ekos after a plate solve). The Control
        // Center reads this to decide whether PiFinder is aligned afterwards.
        INumberVectorProperty ExternalHoldSeenNP;
        INumber ExternalHoldSeenN[1];
        int m_holdSyncsAtStart = 0;
        bool m_movedByHandDuringHold = false; // direction buttons while held (polar alignment turns the mount that way)
        void publishHoldSeen();
        // A hold that ended an alignment: the mount is where the alignment left it, the Bridge stays off it until the next
        // GoTo. Release reason sent by the Control Center: "alignment ended: solved" or "alignment ended: not solved".
        void keepOffAfterAlignment();

        // Read-only "who does the currently held target come from" badge
        // (#178 GUI unification, 2026-08-08): with Reposition Detection
        // active, MODE_GOTO_FORWARD alone already reacts symmetrically to
        // both a PiFinder push-to (Fall 1) and an external mount-side
        // command (Fall 2) - the separate "Follow mount's goto" preset
        // (MODE_AUTO_CORRECT+ACTION_GOTO) is now redundant for this use
        // case. The GUI replaces both with a single "GoTo" button (always
        // sets MODE_GOTO_FORWARD) and shows this badge instead of making
        // the user pre-select a source. Set whenever a target is adopted -
        // Fall 1 -> PIFINDER, Fall 2/Fall-4-confirmed-yes -> MOUNT (the
        // mount's own position was what got trusted); ordinary Fall-3
        // corrections and Fall-4 reverts don't change the source, they're
        // just re-affirming the existing held target.
        ISwitchVectorProperty TargetSourceSP;
        ISwitch TargetSourceS[2];
        enum { TARGET_SOURCE_PIFINDER, TARGET_SOURCE_MOUNT };
        void setTargetSource(int index);

        // Seconds since TargetSourceSP last actually changed - added
        // 2026-08-31 (basic-memory pifinder-stellarmate/00103) for the
        // Control Center's drift-guidance banner: a large PiFinder-vs-mount
        // drift right after a fresh PiFinder push-to (Fall 1) is expected
        // ("the user is still physically moving the scope to match"), not a
        // real mismatch - unlike TargetSourceSP itself, which stays on
        // "PiFinder" indefinitely once set and so can't distinguish "just
        // now" from "days ago" on its own. 0 (m_lastTargetSourceChangeTime
        // unset) means no change has ever been observed this run - reported
        // as a large/"ancient" age, never as "fresh".
        long m_lastTargetSourceChangeTime = 0;
        INumberVectorProperty TargetSourceAgeNP;
        INumber TargetSourceAgeN[1];

        // Seconds since this driver last itself sent the mount a coordinate
        // change (any correction: Auto-correct Sync/Goto, Goto-Forward's
        // HOLDING re-sync, Multi-Point Alignment, manual "Sync mount from
        // PiFinder") - see PiFinderBridgeClient::secondsSinceLastMountCommand()'s
        // own comment for why this exists (2026-09-01, basic-memory
        // pifinder-stellarmate/00105/#239's follow-up): without it,
        // indi_pifinder_simulator's mount-follow feature couldn't tell "the
        // mount is Busy because I told it to" apart from "the mount is Busy
        // because something external moved it", and ended up chasing its
        // own corrections in a feedback loop. Read-only mirror of the
        // client's own value, not independently tracked here.
        INumberVectorProperty CorrectionAgeNP;
        INumber CorrectionAgeN[1];

        // Read-only, GUI-visible warning distinct from DriftStatusNP - see
        // the initProperties() comment. Empty message + IPS_OK/IDLE while
        // clear, driver's own refusal text + IPS_ALERT while active.
        ITextVectorProperty MountRejectTP;
        IText MountRejectT[1];
        void setMountRejectWarning(bool active, const std::string &message);

        // PiFinder's own IMU-dead-reckoning-relevant settings (Settings ->
        // Mount Type, Settings -> Advanced -> PiFinder Type/screen_direction)
        // - read-only status, distinct from syncMountTypeToPiFinder() below
        // which *pushes* Mount Type one-way. This just *shows* both current
        // values plus whether Mount Type actually matches the INDI mount's
        // own TELESCOPE_MOUNT_TYPE right now - IPS_ALERT on a mismatch (the
        // auto-sync failing, e.g. PiFinder unreachable), IPS_OK once they
        // agree. PiFinder Type has no INDI-side equivalent to compare
        // against at all (pure physical-mounting fact, see
        // docs/concepts/simulation_fidelity_and_pifinder_orientation.md §6) -
        // shown for the user to judge against their actual rig, never itself
        // marked right/wrong, but bundled into the same property/state as
        // Mount Type per direct feedback (2026-08-09): a Mount Type mismatch
        // should flag the whole "orientation config" badge, not just half of
        // it.
        ITextVectorProperty PiFinderOrientationTP;
        IText PiFinderOrientationT[2];
        enum { ORIENTATION_MOUNT_TYPE, ORIENTATION_SCREEN_DIRECTION };
        void syncOrientationStatus();
        std::string m_lastOrientationStatusKey;
};
