"""Public read-only entry points and compact fields. Standard library only for the Skill launcher."""
from typing import NamedTuple


class Preset(NamedTuple):
    workflow: str
    read_only: bool
    entries: frozenset[str]
    fixture: str = "review.json"
    demo_params: dict | None = None


READ_ENTRIES = frozenset({"cli", "windows", "skill", "esp32", "fleet"})
LOCAL_ENTRIES = frozenset({"cli", "skill"})
BUTTON_ENTRIES = LOCAL_ENTRIES | {"esp32"}
DIALOG_DEMO = {"target": "项目讨论组", "kind": "group"}
PRESETS = {
    "weekly_feedback": Preset("weekly-feedback.yaml", True, BUTTON_ENTRIES | {"fleet"},
                              "weekly-feedback.json"),
    "douyin_interests": Preset("douyin-interests.yaml", True, BUTTON_ENTRIES, "douyin-feedback.json"),
    "douyin_creator": Preset("douyin-creator.yaml", True, BUTTON_ENTRIES, "douyin-feedback.json"),
    "douyin_feedback": Preset("douyin-feedback.yaml", True, BUTTON_ENTRIES, "douyin-feedback.json"),
    "cross_platform_feedback": Preset("joint-feedback.yaml", True, BUTTON_ENTRIES, "douyin-feedback.json"),
    "xhs_feedback": Preset("xhs-feedback.yaml", True, BUTTON_ENTRIES, "xhs-feedback.json"),
    "wechat_search": Preset("wechat-search.yaml", True, LOCAL_ENTRIES, "wechat.json", DIALOG_DEMO),
    "wechat_open_chat": Preset("wechat-open-chat.yaml", True, LOCAL_ENTRIES, "wechat.json", DIALOG_DEMO),
    "wechat_recent": Preset("wechat-recent.yaml", True, LOCAL_ENTRIES, "wechat.json", DIALOG_DEMO),
    "open_primary_wechat": Preset("wechat.yaml", True, READ_ENTRIES),
    "douyin_feed": Preset("douyin-browse.yaml", True, READ_ENTRIES),
    "douyin_review": Preset("douyin-review.yaml", True, READ_ENTRIES),
    "xhs_visible_posts": Preset("xhs-search.yaml", True, READ_ENTRIES),
    "xhs_note_review": Preset("xhs-review.yaml", True, READ_ENTRIES),
    "cross_platform_review": Preset("joint-review.yaml", True, READ_ENTRIES),
    "bounded_review": Preset("bounded-review.yaml", True, READ_ENTRIES),
}


def presets_for(channel):
    return {name: spec.workflow for name, spec in PRESETS.items()
            if spec.read_only and channel in spec.entries}


# New CLI commands have no implicit grant to a shortcut or to the installed Skill.
SKILL_COMMANDS = frozenset({"quick", "presets", "batch", "stress", "history", "export", "gaps", "recollect",
                            "stats", "status", "stop", "resume", "repair", "fleet", "fleet-status",
                            "fleet-stop", "fleet-resume", "assistant", "ble-navigate","ble-device","public-review"})
SUMMARY_COMMANDS = (SKILL_COMMANDS - {"presets", "assistant", "ble-navigate","ble-device","public-review"}) | {"run"}
SUMMARY_IDS = ("run_id", "fleet_id", "source_run_id", "previous_run_id")
SUMMARY_PATHS = ("path", "html", "gap_path", "draft_path")
SUMMARY_COUNTS = (
    "clue_count",
    "matched", "excluded", "passed", "collected", "with_comments", "shortfall",
    "rows", "posts", "comments", "gaps", "visited", "skipped", "unknown", "unread", "added",
    "initial_comments", "attempted", "undetermined", "unmatched", "limited_items", "conditional_skips",
    "time_deferred", "round", "cumulative_added", "remaining_targets",
    "completed", "remaining", "saved_posts", "recovered", "invocations", "incomplete", "elapsed_ms",
    "device_calls", "host_calls", "screenshots", "layout_reads", "retries", "reconnects", "zero_comments",
    "parts_completed", "part_count",
    "candidate_count", "exact_count", "truncated", "opened",
    "messages_requested", "messages_read", "messages_matched", "drafted",
    "negative_comments", "positive_comments", "mixed_comments", "pending_comments",
)
