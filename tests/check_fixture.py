"""Deterministic browser acceptance runner for the static research workflow."""
import argparse
import os
from playwright.sync_api import sync_playwright

from .fixture_support import URL
from .fixture_compare_accessibility import check_compare_abstract_collapsed, check_compare_persistence, check_document_title_clean_latex, check_mobile_compare_and_shortcuts, check_mobile_compare_latex_labels, check_mobile_filter_focus, check_mobile_translation_upload_entry, check_reader_focus_mode, check_reader_font, check_reader_many_authors, check_reader_line_spacing, check_reader_position_saved, check_reader_reopen_same_paper_renders, check_result_arrow_keys_and_reader_focus, check_result_card_roving_tab
from .fixture_corpus_semantics import (
    check_author_and_prefix_boundaries, check_exact_identifier_boundaries,
    check_known_source_groups, check_ranking_identifiers_and_duplicate_shards,
    check_scientific_tilde_text,
)
from .fixture_reading_list import (
    check_export_provenance, check_export_refresh_race,
    check_reading_list_cap_concurrency, check_reading_list_cap_no_lock_pending,
    check_reading_list_causality, check_reading_list_chunk_order, check_reading_list_limit,
    check_reading_list_filter, check_reading_list_order, check_ris_import,
    check_refresh_uses_current_membership, check_saved_paper_refresh,
)
from .fixture_search import (
    check_chinese_query_plain_zero,
    check_fixture_search_and_paper_flow,
    check_identifier_cold_start,
    check_initial_query,
    check_invalid_queries_and_history,
    check_paper_id_case,
    check_scope_snapshot_matches_share,
    check_search_field_weights,
    check_facet_counts_follow_query,
    check_recently_viewed_papers, check_continue_surface, check_read_state_marks, check_unread_only_filter,
    check_compact_results_view, check_saved_searches_in_rail, check_paper_notes, check_cross_tab_notes_and_translations, check_note_save_race_and_clear_confirm, check_cross_tab_collections, check_acronym_expansion, check_query_exclusion, check_query_syntax,
    check_reader_history_chain, check_related_papers_ranked, check_zero_result_recovery,
)
from .fixture_navigation import check_cjk_typography, check_matrix_scope_and_mobile_pagination, check_navigation_state, check_results_heading_hidden, check_text_size_preference, check_type_scale, check_start_paths_side_by_side, check_wide_content_alignment
from .fixture_loading import (
    check_first_search_header_no_shift, check_incremental_scope, check_index_freshness,
    check_load_cost_disclosure, check_manifest_revision_validation,
    check_missing_shard_status, check_narrow_header_no_shift,
    check_offline_manifest_cache, check_provenance_progress_preserves_focus,
    check_same_revision_404_recovery, check_stale_manifest_refresh_before_load,
    check_manifest_refresh_evicts_changed_editions,
    check_stale_snapshot_recovery, check_unavailable_scope,
    check_scope_dialog_venue_groups,
)
from .fixture_worker import (
    check_failed_worker_restart, check_fixture_worker_failure_export_flow,
    check_search_failure_shows_reason, check_search_skeleton_rows,
    check_worker_main_thread_fallback,
    check_worker_failure_restores_full_scope,
)
from .fixture_security import check_content_security_policy
from .fixture_translation import (
    check_bilingual_abstract_blocks,
    check_catalog_freshness_validation_is_shared,
    check_translation_connect_form,
    check_translation_paper_source_default,
    check_translation_request_claims_clearable_after_reload,
    check_short_corrupt_summary_cache_is_clearable,
    check_translation_request_claims_sync_while_settings_is_open,
    check_translation_session_isolation,
    check_translation_stale_validity,
    check_translation_task_presentation,
    check_translation_task_recovery,
    check_translation_text_only_service,
    check_translation_revalidates_catalog_before_reuse,
    check_translation_upload_reuse,
    check_translation_pending_recovery,
    check_translation_history_paging,
)

# Single source of truth for the fixture check list and order. The local
# headless-shell driver (acp_fixture_driver.py) imports CHECKS from here
# instead of keeping its own copy, so CI and local runs cannot drift apart.
CHECKS = [
    check_initial_query, check_navigation_state, check_invalid_queries_and_history,
    check_chinese_query_plain_zero,
    check_unavailable_scope, check_stale_snapshot_recovery, check_missing_shard_status,
    check_offline_manifest_cache, check_same_revision_404_recovery,
    check_stale_manifest_refresh_before_load, check_manifest_refresh_evicts_changed_editions, check_load_cost_disclosure,
    check_scope_dialog_venue_groups,
    check_manifest_revision_validation, check_index_freshness,
    check_first_search_header_no_shift, check_narrow_header_no_shift,
    check_mobile_filter_focus,
    check_incremental_scope, check_mobile_compare_and_shortcuts, check_mobile_compare_latex_labels, check_mobile_translation_upload_entry, check_compare_abstract_collapsed, check_compare_persistence, check_document_title_clean_latex, check_reader_reopen_same_paper_renders, check_reader_focus_mode, check_reader_many_authors, check_reader_line_spacing, check_reader_font, check_reader_position_saved, check_saved_paper_refresh,
    check_result_arrow_keys_and_reader_focus,
    check_result_card_roving_tab,
    check_reading_list_order, check_reading_list_filter, check_exact_identifier_boundaries, check_identifier_cold_start,
    check_paper_id_case,
    check_scientific_tilde_text, check_reading_list_chunk_order, check_refresh_uses_current_membership,
    check_scope_snapshot_matches_share, check_known_source_groups, check_author_and_prefix_boundaries,
    check_search_field_weights,
    check_facet_counts_follow_query, check_recently_viewed_papers, check_continue_surface, check_read_state_marks, check_unread_only_filter, check_compact_results_view, check_saved_searches_in_rail, check_paper_notes, check_cross_tab_notes_and_translations, check_note_save_race_and_clear_confirm, check_cross_tab_collections, check_acronym_expansion, check_query_exclusion, check_query_syntax, check_reader_history_chain, check_related_papers_ranked, check_zero_result_recovery,
    check_reading_list_causality, check_ranking_identifiers_and_duplicate_shards,
    check_reading_list_limit, check_reading_list_cap_concurrency,
    check_reading_list_cap_no_lock_pending,
    check_export_provenance, check_export_refresh_race, check_ris_import,
    check_matrix_scope_and_mobile_pagination, check_provenance_progress_preserves_focus,
    check_fixture_search_and_paper_flow, check_fixture_worker_failure_export_flow,
    check_failed_worker_restart, check_search_failure_shows_reason,
    check_search_skeleton_rows,
    check_worker_failure_restores_full_scope,
    check_worker_main_thread_fallback, check_type_scale,
    check_text_size_preference,
    check_cjk_typography, check_content_security_policy, check_results_heading_hidden, check_wide_content_alignment, check_start_paths_side_by_side,
    check_translation_session_isolation,
    check_catalog_freshness_validation_is_shared,
    check_translation_request_claims_clearable_after_reload,
    check_short_corrupt_summary_cache_is_clearable,
    check_translation_request_claims_sync_while_settings_is_open,
    check_translation_connect_form,
    check_translation_text_only_service,
    check_translation_revalidates_catalog_before_reuse,
    check_translation_paper_source_default,
    check_translation_task_presentation,
    check_translation_task_recovery,
    check_translation_stale_validity,
    check_bilingual_abstract_blocks,
    check_translation_upload_reuse,
    check_translation_pending_recovery,
    check_translation_history_paging,
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=URL)
    parser.add_argument("--channel")
    parser.add_argument("--browser", choices=("chromium", "firefox", "webkit"), default="chromium")
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = getattr(playwright, args.browser).launch(channel=args.channel)
        try:
            for check in CHECKS:
                try:
                    check(browser, args.url)
                except Exception as error:
                    detail = str(error)[:500].replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
                    print(f"FAIL {check.__name__.removeprefix('check_')}: {error}", flush=True)
                    if os.environ.get("GITHUB_ACTIONS") == "true":
                        print(
                            f"::error file=tests/check_fixture.py,title=Browser fixture {check.__name__}::{detail}",
                            flush=True,
                        )
                    raise
                print("PASS " + check.__name__.removeprefix("check_"), flush=True)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
