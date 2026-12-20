from agentflow import config_edit, config_edit_user


def test_the_user_sections_live_in_config_edit_user():
    assert config_edit._USER_SECTIONS is config_edit_user._USER_SECTIONS
    assert config_edit.USER_FIELD_KEYS == config_edit_user.USER_FIELD_KEYS
    assert [title for title, _, _ in config_edit_user._USER_SECTIONS] == [
        "Workspace", "Across repositories", "Dashboard", "Budgets", "Usage window", "Reminders", "Models",
        "Integrations"]
