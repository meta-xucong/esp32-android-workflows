"""Fast replay group. No processes, phone, serial port, services or archive fixtures from real runs."""

SCENARIOS = (
    "test_m114.ReviewTests.test_empty_sources_and_no_extra_review",
    "test_m105.ReferenceTests.test_six_variants_five_lengths_each_platform",
    "test_m105.ReferenceTests.test_ambiguity_never_taps_or_silently_overwrites",
    "test_douyin.FeedTests.test_missing_panel_preserves_match_and_does_not_tap",
    "test_draft_test.DraftTests.test_all_four_live_adapter_paths_stop_at_one_atomic_exercise",
    "test_draft_test.DraftTests.test_unknown_clear_or_break_never_sends_a_followup_command",
    "test_runtime.RuntimeTests.test_gesture_timeout_never_repeats_even_on_resume",
    "test_runtime.RuntimeTests.test_disconnect_exports_available_rows_then_rebuilds_on_resume",
    "test_m113.RepairTests.test_blocked_workbook_only_rebuilds_the_report",
    "test_m121.ResumeTests.test_old_snapshot_rebuild_preserves_previous_workbook",
    "test_m122.ContinuationTests.test_archive_needs_no_recursive_source",
    "test_m124.PlanTests.test_legacy_plan_uses_previous_loading_convention",
    "test_m104.PlatformTests.test_temporary_read_only_platform_is_isolated",
    "test_publish.SubmissionTests.test_interruption_during_dispatch_survives_restart",
)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromNames(SCENARIOS)
