# Stage 1 全仓 Pytest 基线报告

- 生成时间（UTC）：`2026-12-06T02:57:18.701048+00:00`
- Python 解释器：`C:\Program Files\Python312\python.exe`
- 总耗时：`1280.08s`

| 测试域 | 退出码 | Passed | Failed | Error | Skipped | 耗时(s) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `core_safety` | 0 | 237 | 0 | 0 | 0 | 102.39 |
| `kb_integration` | 0 | 31 | 0 | 0 | 0 | 47.4 |
| `professional_usability` | 1 | 211 | 19 | 0 | 1 | 228.28 |
| `e2e` | 0 | 312 | 0 | 0 | 1 | 505.18 |
| `frontend` | 0 | 291 | 0 | 0 | 0 | 396.83 |
| **合计** | - | **1082** | **19** | **0** | **2** | **1280.08** |

## 历史失败或报错明细（基线留档，Stage 1 严禁顺手改业务代码）

### `professional_usability` (rc=1)
- `FAILED 12_tests/professional/test_minipapp_boundaries.py::test_a2_login_approved_routes_to_projects_pending_and_unbound_stay`
- `FAILED 12_tests/professional/test_minipapp_boundaries.py::test_a5_projects_onshow_no_token_routes_to_login`
- `FAILED 12_tests/professional/test_minipapp_boundaries.py::test_a6_project_detail_map_page_no_direct_invite`
- `FAILED 12_tests/professional/test_minipapp_boundaries.py::test_a5_api_upload_401_and_onunauthorized_route`
- `FAILED 12_tests/professional/test_minipapp_boundaries.py::test_a3_recognize_timeout_throws_err_with_timeout_flag`
- `FAILED 12_tests/professional/test_minipapp_boundaries.py::test_a4_a3_js_function_level_runner`
- `FAILED 12_tests/professional/test_minipapp_points_ui.py::test_w5_nine_pages_and_privacy_and_nav_color`
- `FAILED 12_tests/professional/test_minipapp_points_ui.py::test_w5_main_page_cards_and_create_and_states`
- `FAILED 12_tests/professional/test_minipapp_structure.py::test_a1_app_json_valid_and_pages_registered`
- `FAILED 12_tests/professional/test_minipapp_structure.py::test_a1_page_js_contains_required_apis`
- `FAILED 12_tests/professional/test_minipapp_structure.py::test_a3_recognize_polls_task_status_only_once_description`
- `FAILED 12_tests/professional/test_minipapp_w5_ui_boundaries.py::test_w5_projects_create_name_length_guard`
- `FAILED 12_tests/professional/test_minipapp_w5_ui_boundaries.py::test_w5_result_can_edit_uses_local_user_id`
- `FAILED 12_tests/professional/test_minipapp_w5_ui_boundaries.py::test_w5_recognize_create_payload_point_and_tags`
- `FAILED 12_tests/professional/test_minipapp_w6_pages.py::test_w6_edit_author_gate_and_whitelist_fields`
- `FAILED 12_tests/professional/test_minipapp_w6_pages.py::test_w6_invitations_page_and_projects_red_dot_wiring`
- `FAILED 12_tests/professional/test_minipapp_w6_pages.py::test_w6_review_edit_unknown_urgency_and_load_error`
- `FAILED 12_tests/professional/test_minipapp_w6_pages.py::test_w6_review_invitations_truncation_hint_and_result_edit_entry`
- `FAILED 12_tests/usability/test_usability_kpis.py::test_ux_13_14_external_path_audit`
