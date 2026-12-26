# M63: Shared physical lease handoff observation

## Scope and reproduction

M62 is the local validated candidate. M61's remote Windows CI exposed a test-only race: second worker stop acknowledgement preceded durable terminal receipt. The corrected test independently waits for each worker's completion event, verifies actual persisted `interrupted`/`stop_result`/run identity, confirms the other worker is still active, and probes the lease after release. A deterministic gated finalization test shows stop acknowledgement cannot mean release while the worker still owns the lease. This test-only correction is included in M63 without changing runtime stop behavior.

A separate functional blind spot was identified in the actual workbench: `remote-status` previously derived its active rows only from the same local run database, local workers and scheduler plans. A physically identical phone owned through a different PhoneFlow work directory or process already shared the global `Foreground` SQLite exclusion, but the remote view had no row and could say idle. The existing execution lease prevented or delayed conflicting native operations, so this is a state/reporting defect, not evidence of duplicate real touch or a failure of the execution lock.

## Small implementation

- Existing physical lock path and ownership protocol remain unchanged. `Foreground.observed_state()` samples only that existing exact lock through a nonblocking temporary SQLite transaction and immediately closes it; it never creates a missing file, retains a lease, reads other job data, calls ADB or interacts with a phone. Busy/locked = occupied; filesystem/database/identity uncertainty = unknown, not clear. A clear sample is momentary, not a reservation or proof no other program can control a phone.
- Existing local task, managed service and in-memory worker rows retain precedence and their exact cancellation behavior. If none exists for the alias, verify unchanged stable binding and canonical physical key (USB and legacy Wi-Fi with the same explicit physical serial resolve alike). Only then probe. The new synthetic status row carries no other job identity, physical serial, path or content. It has no stop or detail action. An invalid/rebound identity is not probed; it shows unknown.
- The same simple remote status component is used on the home and social pages. An occupied/uncertain shared lease is shown as a single short status rather than fabricated progress; it blocks new task dispatch for that selected phone and a new AI service switch. Existing local service can still be stopped, viewing history remains available. The next existing status poll clears the observation only after the actual lock is released. Other phones stay independent.
- This is not a general cross-application monitor. the separate project and any other nonparticipating application are not guaranteed to use the same lock. A true cross-project handoff still needs actual cooperative release or direct operator agreement. No development of platform evasion, phone manipulation, or new external action was performed in M63.

## Three-round audit

1. Normal: actual local SQLite cross-process contention and release after owner exit are observed by the same canonical lock protocol. Separate configured aliases are independent. Existing run, service and social-job cancellation paths retain precedence. A synthetic shared status disappears after real release. Explicit Wi-Fi identity matches its USB lock without any phone calls.
2. Boundary: initially absent lock is not created, a corrupt file remains byte-for-byte intact and reports unknown, a rebound identity is not probed. Windows OS can retain handles briefly after a killed process; the test checks actual release rather than assuming process exit means lock release. The frontend keeps status distinct from connection state and unknown never becomes idle. Existing stale-poll/stop and device-switch regressions remain covered.
3. Adversarial: an invented external-row ID cannot stop another worker; no details/targets/payload identifying the other owner are exposed; alias B remains selectable without borrowing A. No authority is acquired by observing a lock. Backend physical lock remains the actual execution gate even if the sampled state changes immediately afterward. No hardware certification or external-service coordination claim is inferred.

Device scope: offline only, no ADB/phone/ESP32 activity, no new push or formal deployment. The previously released vivo remains available to the separate project without any further PhoneFlow contact.

## Verified final regression

Product `f4ef115`: 49 relevant stop/lease, remote status and service isolation tests passed; full local Windows requirements-only 1538 (1536 passed, 2 existing environment skips), clean source ZIP + new Ubuntu requirements-only 1538 (1535 passed, 3 existing skips), all zero failures. Production Vite, 107 UX, 4 Sites packaging, 35 real Chromium fixture scenarios (55 fixture-only mutations) passed. No device operations. M63 remains local until user authorizes push/deployment.
