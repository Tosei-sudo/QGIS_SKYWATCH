"""
撮像依頼's door (窓口) for the rest of the plugin (docs/architecture.md R2): what the other
features, the screens and the plugin import of it. Its modules import each other directly;
everything outside imports through here, so its inside can be rearranged behind it.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..door import lazy

if TYPE_CHECKING:  # the door (core/door.py): each name is imported from its module when first taken
    from .adoption import (
        answer_changes, manual_changes, manual_unrequested, match_answers, NOT_IN_FILE, read_window, Reading, unrequested_rows,
    )
    from .area_link import (
        AreaLinks, area_links, conditions_of, from_area, links_of, previous_for, rings_moved, unlinked,
    )
    from .area_follow import (
        AreaChange, apply_follows, CHANGED as FOLLOW_CHANGED, Follow, follow_area, follow_areas, FOLLOWED, FollowResult, FollowRun, follows,
        HOLD as FOLLOW_HOLD, KEPT as FOLLOW_KEPT, load_changes, redo_count, redo_mark, redo_text, REDO as FOLLOW_REDO, SKIP as FOLLOW_SKIP,
        undo_change, UNDO as FOLLOW_UNDO, UPDATE as FOLLOW_UPDATE,
    )
    from .bulk import apply_change, RequestChange
    from .chances import ahead_span, chances_of, FORM_DAYS, form_span, form_text, wanted
    from .covered import read_covered
    from .day_files import (
        build_files, chances_text as plan_chances_text, changed_text, day_text, earlier_count, earlier_line, file_label, FileShape, fit_day,
        IMPROVE, improve_stage, IMPROVE_AGAIN, IMPROVED, improved_names, improved_text, follow_step, frozen, gather_day, Gathered, leftovers, merged_text as plan_merged_text, move_before, others_changed, own_folders,
        plan_stamp, prepare, Ready, reset as reset_plan, rows_of, save_written,
        shared_text as plan_shared_text, write_files, Writing, written_text,
    )
    from .day_material import (
        catalog_of, gather_material, material_settings, MaterialError, pack as pack_material, read_material, unpack as unpack_material,
    )
    from .day_remote import DailyService, daily_service_of, Remote as DailyRemote, RemoteError as DailyRemoteError, RemoteStopped as DailyRemoteStopped
    from .day_tool import compute as compute_daily, DailyError, rows_of_json, written_of
    from .day_view import apply_change as apply_plan_change, card_json, ChangeError, remembered as remembered_change, view_of as plan_view
    from .export import convert_priority, encoded, files_of, leftover_files, render, row_rings, write
    from .follow import follow_and_save, found_text, in_days, marked, missed_ids, next_step, save_marked, tally, with_settled_times
    from .follow_job import main, requests_of
    from .from_plan import requests_of_plan
    from .geometry import look_text, read_last_looks
    from .groups import (
        ancestors, below, check_group, children_of, depths, direct, find as find_group, first_group, groups_of, listed, load_groups, matches,
        MEMBERS_MAX, members_text, MINE, mine, move_in_tree, NAME_MAX as GROUP_NAME_MAX, NO_GROUP, NOTE_MAX as GROUP_NOTE_MAX,
        offered, order_changes, read_groups, RequestGroup, same, shown_mine, tree as group_tree, users_of, user_teams, widen,
        approvers, coordinated, coordinates, needs_approval, own_choices, double_checks, double_checked_by, DoubleCheck, double_check_of,
        join_rules_picked,
        primary_team, with_members,
    )
    from .last import remembered, with_remembered
    from .linking import unit_key
    from .model import (
        bbox_of, CATEGORIES, day_bounds, ImagingRequest, JST, jst_day, level_of, PRIORITY_LEVELS, PRIORITY_MAX, PRIORITY_MIN,
        priority_text, square_rings,
    )
    from .passes import day_passes, find_passes
    from .pick import checks_of, Picked, picked, summary, unknown
    from .place_plans import HEAD, LABEL, Lane, lane_at, Layout, layout, Mark, mark_tip, marks_at, REQUEST, ROW
    from .quota import QuotaData, read_quota_data
    from .repository import RequestRepository, ScheduleRepository
    from .rows import code_text, field_roles, NUMBERS, request_of_row, row_of, row_problems, WRITTEN
    from .shot_view import _time, companions, shot_text, shot_tip
    from .simulate import (
        change_of, changed_systems, deadline_text, horizon_days, MOST_DAYS, run_passes, simulate, SUMMARY, SystemChange,
    )
    from .store import (
        add_history, add_shots, ADOPTION_ROLES, AWAITING, count_history, day_counts, DECLINED, DEFAULT_REQUEST_FIELDS,
        delete_history_rows, delete_request, delete_shots, followed_where, handed_where, HELD_BACK, history_has, history_where,
        HistoryRow, IMAGE_ARRIVED, load_day, load_days, load_history, load_requests, load_shots, load_shots_where,
        load_system_rows, MANUAL, new_request_id, PLANNED, replaced_where, RequestStoreConfig, save_request, save_requests, Saved,
        shot_days_where, shots_replaced_where, state_of, STATES, UNREQUESTED, update_history, update_requests, update_shots,
        upload_requests, waiting_ids,
    )
    from .route import misfit_text, system_names
    from .use_time import read_other_uses, UseBook
    from .view import BOOST, CandidateFilter, NO_SYSTEM, series_choices, shown
    from .workflow import (
        boost_changes, clouds_of, DayPlan, forecast_places, history_of, keep_answers, missed_done, new_run_id, not_written,
        old_tle_text, orbiting, plan_day, radar_of, Rewrite, shots_of, written_summary,
    )
    from .daily import (
        HELD, TAKEN, chance_text, cloud_tip, cover_text, time_text as daily_time_text, kind_text, merge_text,
        occurrence_text, pace_text, part_text, pass_text, past_text, reason_text, room_text, satellite_name,
    )
    from .linking import (
        MAX_IMAGES, find_images, gap_text, link_findings, link_text, time_text as linking_time_text, units_of,
        unlink_findings, with_links,
    )
    from .model import (
        ACHIEVES, BY_CLOCK, LOOK_SIDES, ORBIT_DIRS, KINDS as REQUEST_KINDS, PENDING as REQUEST_PENDING, PLAIN_STATUSES,
        REJECTED as REQUEST_REJECTED, RETURNED as REQUEST_RETURNED, Repeat, STATUSES, TEXT_MAX, TIMES_OF_DAY, clock_minutes,
        clock_text, in_window, repeat_of, repeat_text, shape_text, too_long_texts, window_text,
    )
    from .approval_mail import RequestMail
    from .approval import (
        ACTIONS as APPROVAL_ACTIONS, ACTIVE as REQUEST_ACTIVE, adjusted as approval_adjusted, APPROVE, ApprovalRecord, asked_text, changes_text,
        conditions_changed,
        DECISIONS, NEEDS_REASON, NotAllowed, overlapping, REJECT, RETURN as SEND_BACK, save_sure, settle, Settled,
        state_text as approval_text, waiting as waiting_approval, ApprovalNotice, AS_APPLICANT, AS_COORDINATOR,
        notices as approval_notices, notice_text as approval_notice_text, unknown_applicants,
        ITEMS as APPROVAL_ITEMS, item_text as approval_item_text, latest as latest_approval, STOP as APPROVAL_STOP,
        STOPPED as REQUEST_STOPPED,
    )
    from .place_plans import (
        DAYS, DAY_CHOICES, MOST_PLACES, NOT_HELD_BACK, KINDS as PLACE_KINDS, Place, SHOWN, lanes_of, mark_name, next_of,
        sort_by_next, span_of, taken_text, tally_text,
    )
    from .quota import MISSED, NO_ROWS, PACE_AHEAD, PENDING, REJECTED as QUOTA_REJECTED, UNCOUNTED_REASONS, USED, Usage
    from .quota import plan_move as plan_share_move, plan_set as plan_share_set, TEAM_QUOTA, TeamUse
    from .shares import (
        add_log as add_share_log, load_log as load_share_log, MOVE as SHARE_MOVE, save_shares, SET as SHARE_SET, ShareError, ShareLog,
        shares_text, team_key, UNSHARED_WORD,
    )
    from .practice_answer import answer_bytes, handed_out
    from .result_file import ADOPTED, REJECTED as RESULT_REJECTED, ResultColumn, ResultFile, WAITING, read_answers

__getattr__, __dir__ = lazy(__name__)

__all__ = [
    "_time", "ACHIEVES", "add_history", "add_shots", "ADOPTED", "ADOPTION_ROLES", "ahead_span", "ancestors", "answer_bytes",
    "answer_changes", "apply_plan_change", "apply_change", "apply_follows", "APPROVAL_ACTIONS", "approval_adjusted", "APPROVAL_ITEMS", "approval_item_text", "approval_notice_text",
    "approval_notices", "APPROVAL_STOP", "approval_text", "ApprovalNotice", "ApprovalRecord", "APPROVE", "approvers", "area_links", "AreaChange",
    "AreaLinks", "AS_APPLICANT", "AS_COORDINATOR", "asked_text", "AWAITING", "bbox_of", "below", "BOOST", "boost_changes", "build_files",
    "BY_CLOCK", "CandidateFilter", "card_json", "catalog_of", "CATEGORIES", "chance_text", "ChangeError", "chances_of", "change_of", "changed_systems", "changed_text", "changes_text",
    "check_group", "checks_of", "children_of", "clock_minutes", "clock_text", "cloud_tip", "clouds_of", "code_text",
    "companions", "compute_daily", "conditions_changed", "conditions_of", "convert_priority", "coordinated", "coordinates", "count_history",
    "cover_text", "daily_time_text", "day_bounds", "DAY_CHOICES", "day_counts", "day_passes", "day_text", "DayPlan", "DAYS",
    "DailyError", "DailyRemote", "DailyRemoteError", "DailyRemoteStopped", "DailyService", "daily_service_of", "deadline_text", "DECISIONS", "DECLINED", "DEFAULT_REQUEST_FIELDS", "delete_history_rows", "delete_request", "delete_shots",
    "depths", "direct", "DoubleCheck", "double_check_of", "double_checked_by", "double_checks", "earlier_count", "earlier_line", "encoded", "field_roles", "file_label", "FileShape", "files_of", "find_group", "find_images", "find_passes", "first_group", "fit_day",
    "Follow", "follow_and_save", "follow_area", "follow_areas", "follow_step", "FOLLOW_CHANGED", "FOLLOW_HOLD", "FOLLOW_KEPT", "FOLLOW_REDO",
    "FOLLOW_SKIP", "FOLLOW_UNDO", "FOLLOW_UPDATE", "FOLLOWED", "followed_where", "FollowResult", "FollowRun", "follows", "forecast_places",
    "FORM_DAYS", "form_span", "form_text", "found_text", "from_area", "frozen", "gap_text", "gather_day", "gather_material", "Gathered", "GROUP_NAME_MAX", "GROUP_NOTE_MAX",
    "group_tree", "groups_of", "handed_out", "handed_where", "HEAD", "HELD", "HELD_BACK", "history_has", "history_of", "history_where",
    "HistoryRow", "horizon_days", "IMAGE_ARRIVED", "IMPROVE", "improve_stage", "IMPROVE_AGAIN", "IMPROVED", "improved_names", "improved_text", "ImagingRequest", "in_days", "in_window", "JST", "jst_day", "keep_answers",
    "kind_text", "LABEL", "latest_approval", "Lane", "lane_at", "lanes_of", "Layout", "layout", "leftover_files", "leftovers", "level_of", "link_findings",
    "link_text", "linking_time_text", "links_of", "listed", "load_changes", "load_day", "load_days", "load_groups",
    "load_history", "load_requests", "load_shots", "load_shots_where", "load_system_rows", "LOOK_SIDES", "look_text", "main",
    "MANUAL", "MaterialError", "manual_changes", "manual_unrequested", "Mark", "mark_name", "mark_tip", "marked", "marks_at", "match_answers",
    "matches", "MAX_IMAGES", "MEMBERS_MAX", "members_text", "merge_text", "MINE", "mine", "misfit_text", "MISSED", "missed_done", "missed_ids",
    "MOST_DAYS", "MOST_PLACES", "move_before", "move_in_tree", "needs_approval", "NEEDS_REASON", "new_request_id", "new_run_id", "next_of",
    "next_step", "NO_GROUP", "NO_ROWS", "NO_SYSTEM", "NOT_HELD_BACK", "NOT_IN_FILE", "not_written", "NotAllowed", "NUMBERS",
    "occurrence_text", "offered", "old_tle_text", "ORBIT_DIRS", "orbiting", "order_changes", "overlapping", "own_choices",
    "PACE_AHEAD", "pace_text", "part_text", "pass_text", "past_text", "PENDING", "picked", "Picked", "Place", "PLACE_KINDS",
    "PLAIN_STATUSES", "material_settings", "others_changed", "own_folders", "plan_chances_text", "plan_day", "plan_merged_text", "plan_shared_text", "plan_stamp", "plan_view", "PLANNED", "remembered_change", "pack_material", "prepare", "previous_for", "primary_team", "join_rules_picked", "PRIORITY_LEVELS", "PRIORITY_MAX", "PRIORITY_MIN", "priority_text",
    "QUOTA_REJECTED", "QuotaData", "add_share_log", "load_share_log", "plan_share_move", "plan_share_set", "save_shares", "SHARE_MOVE",
    "SHARE_SET", "ShareError", "ShareLog", "shares_text", "team_key", "TEAM_QUOTA", "TeamUse", "UNSHARED_WORD", "radar_of", "read_answers", "read_covered", "read_groups", "reason_text", "read_last_looks",
    "read_other_uses", "read_quota_data", "read_window", "Reading", "Ready", "redo_count", "redo_mark", "redo_text", "REJECT",
    "remembered", "render", "reset_plan", "Repeat", "repeat_of", "repeat_text", "read_material", "replaced_where", "REQUEST",
    "REQUEST_KINDS", "request_of_row", "REQUEST_ACTIVE", "REQUEST_PENDING", "REQUEST_REJECTED", "REQUEST_RETURNED", "REQUEST_STOPPED", "RequestChange",
    "RequestGroup", "RequestMail", "RequestRepository", "requests_of", "requests_of_plan", "RequestStoreConfig", "RESULT_REJECTED",
    "ResultColumn", "ResultFile", "Rewrite", "rings_moved", "room_text", "ROW", "row_of", "row_problems", "row_rings", "rows_of", "rows_of_json",
    "run_passes", "same", "satellite_name", "save_marked", "save_request", "save_requests", "save_written", "Saved", "ScheduleRepository",
    "save_sure", "SEND_BACK", "series_choices", "settle", "Settled", "shape_text", "shot_days_where", "shot_text", "shot_tip", "shots_of",
    "shots_replaced_where", "SHOWN", "shown", "shown_mine", "simulate", "sort_by_next", "span_of", "square_rings", "state_of",
    "STATES", "STATUSES", "summary", "SUMMARY", "system_names", "SystemChange", "TAKEN", "taken_text", "tally", "tally_text",
    "TEXT_MAX", "TIMES_OF_DAY", "too_long_texts", "UNCOUNTED_REASONS", "undo_change", "unit_key", "units_of", "unknown", "unknown_applicants",
    "unlink_findings", "unlinked", "UNREQUESTED", "unrequested_rows", "update_history", "update_requests", "update_shots",
    "unpack_material", "upload_requests", "Usage", "UseBook", "USED", "users_of", "user_teams", "WAITING", "waiting_approval", "waiting_ids", "wanted", "widen",
    "window_text", "with_links", "with_members", "with_remembered", "with_settled_times", "write", "write_files", "written_of", "Writing", "WRITTEN", "written_summary",
    "written_text",
]
