from django.urls import path

from accounts.throttle import throttled

from . import (
    backup_views,
    checkpoint_views,
    entry_views,
    instruction_views,
    jury_views,
    patrol_import_views,
    ranking_views,
    rules_views,
    screen_views,
    series_views,
    setup_views,
    task_views,
    trace_views,
    trial_views,
    views,
)

app_name = "competitions"

urlpatterns = [
    path("", views.competition_list, name="list"),
    path("new/", views.competition_create, name="create"),
    path("import/", series_views.import_view, name="import"),
    path("jump/", views.jump, name="jump"),
    path("code/", throttled("code")(views.redeem_code), name="redeem_code"),
    path("code/forget/", views.forget_codes, name="forget_codes"),
    path("code/<str:code>/", throttled("code")(views.redeem_code), name="redeem_code_link"),
    path("c/<slug:slug>/", views.competition_detail, name="detail"),
    path("c/<slug:slug>/settings/", views.competition_settings, name="settings"),
    path("c/<slug:slug>/delete/", views.competition_delete, name="delete"),
    path("c/<slug:slug>/backup.xml", backup_views.download, name="backup"),
    path("c/<slug:slug>/replace/", backup_views.replace, name="replace"),
    path("c/<slug:slug>/members/", views.members, name="members"),
    path(
        "c/<slug:slug>/members/<int:pk>/role/", views.member_change_role, name="member_change_role"
    ),
    path("c/<slug:slug>/members/<int:pk>/tasks/", views.member_tasks, name="member_tasks"),
    path("c/<slug:slug>/members/<int:pk>/remove/", views.member_remove, name="member_remove"),
    path("c/<slug:slug>/leave/", views.leave, name="leave"),
    path(
        "c/<slug:slug>/invitations/<int:pk>/revoke/",
        views.invitation_revoke,
        name="invitation_revoke",
    ),
    path("c/<slug:slug>/codes/", views.access_codes, name="access_codes"),
    path("c/<slug:slug>/series/new/", setup_views.series_create, name="series_create"),
    path(
        "c/<slug:slug>/series/<int:series_pk>/edit/",
        setup_views.series_edit,
        name="series_edit",
    ),
    path(
        "c/<slug:slug>/series/<int:series_pk>/delete/",
        setup_views.series_delete,
        name="series_delete",
    ),
    path(
        "c/<slug:slug>/series/<int:series_pk>/patrols/new/",
        setup_views.patrol_create,
        name="patrol_create",
    ),
    path(
        "c/<slug:slug>/patrols/<int:patrol_pk>/", series_views.patrol_detail, name="patrol_detail"
    ),
    path(
        "c/<slug:slug>/patrols/<int:patrol_pk>/edit/", setup_views.patrol_edit, name="patrol_edit"
    ),
    path(
        "c/<slug:slug>/patrols/<int:patrol_pk>/delete/",
        setup_views.patrol_delete,
        name="patrol_delete",
    ),
    path(
        "c/<slug:slug>/series/<int:series_pk>/tasks/new/",
        task_views.task_create,
        name="task_create",
    ),
    path(
        "c/<slug:slug>/series/<int:series_pk>/tasks/copy/",
        task_views.task_copy,
        name="task_copy",
    ),
    path("c/<slug:slug>/tasks/<int:task_pk>/edit/", task_views.task_edit, name="task_edit"),
    path(
        "c/<slug:slug>/tasks/<int:task_pk>/instructions/",
        instruction_views.task_instructions,
        name="task_instructions",
    ),
    path(
        "c/<slug:slug>/tasks/<int:task_pk>/instructions.pdf",
        instruction_views.task_instructions_pdf,
        name="task_instructions_pdf",
    ),
    path("c/<slug:slug>/tasks/<int:task_pk>/steps/", trace_views.task_trace, name="task_trace"),
    path("c/<slug:slug>/tasks/<int:task_pk>/delete/", task_views.task_delete, name="task_delete"),
    path(
        "c/<slug:slug>/tasks/<int:task_pk>/scoring/", task_views.task_scoring, name="task_scoring"
    ),
    path("c/<slug:slug>/tasks/<int:task_pk>/hidden/", task_views.task_hidden, name="task_hidden"),
    path("c/<slug:slug>/patrols/import/", patrol_import_views.upload, name="patrol_import"),
    path(
        "c/<slug:slug>/patrols/import/columns/",
        patrol_import_views.choose_columns,
        name="patrol_import_columns",
    ),
    path("c/<slug:slug>/rankings/", ranking_views.rankings, name="rankings"),
    path("c/<slug:slug>/rankings/patrols/", ranking_views.ranking_patrols, name="ranking_patrols"),
    path("c/<slug:slug>/rankings/<int:pk>/", ranking_views.ranking_edit, name="ranking_edit"),
    path(
        "c/<slug:slug>/rankings/<int:pk>/delete/",
        ranking_views.ranking_delete,
        name="ranking_delete",
    ),
    path("c/<slug:slug>/selections/<int:pk>/", ranking_views.selection_edit, name="selection_edit"),
    path(
        "c/<slug:slug>/selections/<int:pk>/delete/",
        ranking_views.selection_delete,
        name="selection_delete",
    ),
    path("c/<slug:slug>/checkpoints/", checkpoint_views.checkpoint_list, name="checkpoint_list"),
    path(
        "c/<slug:slug>/checkpoints/new/",
        checkpoint_views.checkpoint_create,
        name="checkpoint_create",
    ),
    path(
        "c/<slug:slug>/checkpoints/from-tasks/",
        checkpoint_views.checkpoints_from_tasks,
        name="checkpoints_from_tasks",
    ),
    path(
        "c/<slug:slug>/checkpoints/<int:checkpoint_pk>/",
        checkpoint_views.checkpoint_edit,
        name="checkpoint_edit",
    ),
    path(
        "c/<slug:slug>/checkpoints/<int:checkpoint_pk>/delete/",
        checkpoint_views.checkpoint_delete,
        name="checkpoint_delete",
    ),
    path("c/<slug:slug>/plan/", checkpoint_views.plan, name="plan"),
    path(
        "c/<slug:slug>/series/<int:series_pk>/trials/",
        trial_views.series_trials,
        name="series_trials",
    ),
    path("c/<slug:slug>/series/<int:series_pk>/trials/add/", trial_views.add, name="trial_add"),
    path("c/<slug:slug>/trials/<int:patrol_pk>/name/", trial_views.rename, name="trial_rename"),
    path("c/<slug:slug>/trials/<int:patrol_pk>/delete/", trial_views.delete, name="trial_delete"),
    path(
        "c/<slug:slug>/tasks/<int:task_pk>/trials/<int:patrol_pk>/<int:definition_pk>/",
        trial_views.save_value,
        name="trial_value",
    ),
    path(
        "c/<slug:slug>/tasks/<int:task_pk>/trials/<int:patrol_pk>/expected/",
        trial_views.save_expected,
        name="trial_expected",
    ),
    path("c/<slug:slug>/series/<int:series_pk>/jury/", jury_views.series_jury, name="series_jury"),
    path(
        "c/<slug:slug>/jury/<int:patrol_pk>/<int:task_pk>/",
        jury_views.save_jury,
        name="save_jury",
    ),
    path("c/<slug:slug>/enter/", entry_views.entry_index, name="entry_index"),
    path("c/<slug:slug>/progress/", screen_views.progress, name="progress"),
    path("c/<slug:slug>/views/", screen_views.result_views, name="result_views"),
    path("c/<slug:slug>/results/", series_views.all_results, name="all_results"),
    path("c/<slug:slug>/new-rules/", rules_views.new_rules, name="new_rules"),
    path("c/<slug:slug>/screen/", screen_views.screen_index, name="screen_index"),
    path("c/<slug:slug>/screen/rotate/", screen_views.screen_rotate, name="screen_rotate"),
    path("c/<slug:slug>/screen/all/", screen_views.screen_all, name="screen_all"),
    path("c/<slug:slug>/screen/<int:series_pk>/", screen_views.screen_series, name="screen_series"),
    path("c/<slug:slug>/enter/<int:task_pk>/", entry_views.task_entry, name="task_entry"),
    path(
        "c/<slug:slug>/enter/<int:task_pk>/authors/",
        entry_views.task_authors,
        name="task_authors",
    ),
    path(
        "c/<slug:slug>/enter/<int:task_pk>/changes/",
        entry_views.entry_changes,
        name="entry_changes",
    ),
    path(
        "c/<slug:slug>/enter/<int:task_pk>/cell/<int:patrol_pk>/<int:definition_pk>/",
        entry_views.save_cell,
        name="save_cell",
    ),
    path(
        "c/<slug:slug>/enter/<int:task_pk>/verified/",
        entry_views.toggle_verified,
        name="toggle_verified",
    ),
    path(
        "c/<slug:slug>/series/<int:series_pk>/",
        series_views.series_results_view,
        name="series_results",
    ),
    path(
        "c/<slug:slug>/series/<int:series_pk>/results.csv",
        series_views.series_csv,
        name="series_csv",
    ),
    path(
        "c/<slug:slug>/series/<int:series_pk>/patrols/",
        series_views.series_patrols,
        name="series_patrols",
    ),
    path(
        "c/<slug:slug>/series/<int:series_pk>/tasks/",
        series_views.series_tasks,
        name="series_tasks",
    ),
    path(
        "c/<slug:slug>/codes/<int:pk>/revoke/", views.access_code_revoke, name="access_code_revoke"
    ),
]
