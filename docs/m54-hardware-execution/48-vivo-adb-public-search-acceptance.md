# M60: Vivo Wi-Fi ADB read-only public search acceptance

This was a deliberate ADB compatibility-mode test, not an ESP32 physical input acceptance. User authorized the dedicated vivo S6 (Android 10) and specifically Wi-Fi ADB, but was unavailable for new physical consent. The isolated candidate never issued a HID report, published content, entered private conversations, changed accounts or enabled unattended service. Existing board association was recovered by the user's independent actual BOOT press and standard system authentication; the later observation window was canceled before any measured input. C1 strict physical-event proof remains pending.

## Actual defect and recovery

With a bounded one-screen/two-result public XHS search, the existing candidate returned zero rows while the original native result tree visibly contained three complete two-column cards plus a truncated card. The current application layout has separate headline, a clickable avatar, an adjacent nonclickable author text and date, and a right-side reaction control; the original parser expected clickable author text. The new fallback is local and structural. It retains the original path; it requires distinct on-screen cover/headline/footer, exact avatar/name/date shape, a numeric reaction control, app identity and coherent geometry. Ads remain excluded and incomplete/ambiguous layouts are skipped, never matched as an arbitrary name. It does not click avatars or reaction controls, access private information, bypass verification or change authorization.

Actual same-keyword, same limits, no new UI setup: original XHS 0 rows; repaired XHS 2 rows, 0 skipped/retries; then final stricter geometry/identity version again 2 rows. The independent Douyin native search, same small limits, also returned 2 rows, 0 skipped/retries; 4812 ms actual run. All task results were saved in an isolated private work directory; this document contains no public author names, post text, raw tree or device identifier. Test phone returned to HOME. No production service, user data or settings changed.

## Three-round audit (current patch)

1. Normal: preserve old clickable-author parsing; synthetic new layout returns correct headline, author, date and reaction count; bounded real Wi-Fi workflow confirms new layout.
2. Boundary: truncated cover-only result, missing click affordance, unknown date, missing numeric reaction, invalid geometry and mixed package are rejected; old fixtures remain green.
3. Adversarial: ad badge, multiple candidate identity labels, foreign package and swapped/overlapping avatar/name geometry cannot be promoted as a post. Search remains read-only and no newly inferred submission ability is created. Unknown UI should stay unverified rather than guessing. Dedicated regression and requirements-only full suite separately checked.

Real nonempty notification→original-comment association requires an authorized actual sample and is not proven by these results. New private messages or content requiring access outside the existing authorization are not automatically generated or read. No repeat basic send and no physical authorization substitution.

Windows requirements-only full suite: 1514 tests, 1512 passed, 2 existing skips, 158.697s. Targeted regression: 57 tests, 56 passed, 1 existing skip.

## Exact public-result revisit and Douyin Compose compatibility

XHS: using one saved ref (not old coordinates), the real Wi-Fi `recollect` path re-opened the exact result and read two visible public comments from one screen: one post, two comments, zero gaps, zero retries. JSON and HTML were generated locally.

Douyin: the same destination-safe workflow located one exact saved result (`first_hits=1`) and the app displayed a nonzero public comment total; the old parser incorrectly returned no visible text and a correctly marked gap. Anonymous native business-read structure identified the new ID-less Compose comment layout: clickable avatar and author with matching accessibility name, independent body with direct TextView, two metadata labels, reply marker, and two reaction controls in one complete top-level row. The local read-only fallback accepts only that exact shape and coherent geometry, rejects partial/nested/ambiguous rows, foreign packages and conflicting identity, does not invent parent IDs, does not grant a new reply target or folded-thread action. Existing old resource-ID parser and publish target discovery remain unchanged; actual reply_target rejects the new read-only receipt. Repeating the same exact target after correction produced one real post + two public comments from one screen, zero gaps, no retries, then the phone was returned to HOME. Diagnostic attempts were bounded same-target reads, not new audience interactions; no audio or raw phone content was saved or exported with the source package.

Three-round audit: normal new/old parse and same-target actual result; boundary partial row, changed action label, visible nested reply and missing/foreign body must remain unverified; active challenge mismatched avatar/name, multiple body labels, reply-to text without parent and absent execution control do not produce false identity or reply authorization. The synthetic read-only receipt is tested through the actual `reply_target` rejection. Remaining private notification, new direct attachment, complete audio, long-term operation and physical multi-device output verification are not made true by the public read acceptance.

Previous XHS-only Ubuntu clean result: 1514 tests, 1511 passed, 3 existing environment skips, 142.350s. The final combined fix requires fresh full regression on both platforms.

## Final combined regression and remaining matrix

Combined code commit `ddc4797`: clean Windows requirements-only 1516 total / 1514 passed / 2 existing skips (169.508s); independently extracted Ubuntu source ZIP requirements-only 1516 total / 1513 passed / 3 existing environment skips (164.721s). Separate targeted 32 tests all passed, including the actual external reply guard. The two real local final report files were independently read back: each exact ref exists in the corresponding two-result source, each contains exactly two distinct comment IDs scoped to that original post and platform, each has no gap, and each HTML export is nonempty. No real author/post/message content is committed.

| Remaining product area | Status after this round |
|---|---|
| New vivo public search and original-result/comment readback | Real Wi-Fi ADB passed both platforms for bounded sample, repaired both structural regressions. No claim of all layouts, no external interaction approval. |
| Real nonempty native notifications, authorized incoming message, new attachment and context | Still requires actual permitted sample; cannot manufacture it or inspect unauthorized private contacts. |
| Media audio, full source content, unknown layout | Not certified from visible text or visual sampling; requires authorized appropriate source or real sample. |
| Natural-language goal routing | Existing software/fixture evidence; real end-to-end with actual authorized incoming content remains pending. |
| Parallel two physical devices, multi-board/multi-host | Previous independent identity connection and software simulation; not real simultaneous workflow/physical output certification. Cross-project foreground lease is proposal only, both tools must participate. |
| C1 strict and C2–6 physical report classes | Board reconnected normally and is idle; no actual HID report issued after new boot. Physical consent cannot be simulated using Wi-Fi ADB, already canceled observation without input. Existing C1 evidence remains limited, later classes pending. |
| WeChat, long unattended operation, commercial model deployment | User deferred these, unchanged. |

End state: same currently connected candidate, no active lab or input process, idle paired board with action/SDK-call counters zero, dedicated vivo on HOME with existing charging stay-awake, no production deployment. Existing exact source/recovery backup and M6 remain available; board candidate retained at user direction, not silently restored/reflashed this round.
