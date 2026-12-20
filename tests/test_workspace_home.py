"""Home: the per-workspace paths and mode, and the current-home context."""

import asyncio

import pytest

from sellbird.workspace_home import (
    Home,
    NotOnHosted,
    current_home,
    default_home,
    require_self_hosted,
    use_home,
)


def test_for_root_derives_every_path(tmp_path):
    h = Home.for_root(tmp_path)
    assert h.root == tmp_path
    assert h.data_dir == tmp_path / "data"
    assert h.db_path == tmp_path / "data" / "sellbird.db"
    assert h.env_file == tmp_path / ".env"
    assert h.prompts_dir == tmp_path / "prompts"
    assert h.skills_dir == tmp_path / "skills"
    assert h.m365_token_file == tmp_path / "data" / "m365_token.json"
    assert h.gmail_token_file == tmp_path / "data" / "gmail_token.json"
    assert h.dashboard_token_file == tmp_path / "data" / "dashboard-token"
    assert h.agent_token_file == tmp_path / "data" / "agent-token"
    assert h.config_file == tmp_path / "sellbird.yaml"
    assert h.mode == "self_hosted" and not h.hosted
    assert h.secret_backend is None


def test_for_root_hosted_and_backend(tmp_path):
    backend = object()
    h = Home.for_root(tmp_path, mode="hosted", secret_backend=backend)
    assert h.hosted and h.secret_backend is backend


def test_default_home_follows_patched_dashboard_db_path(monkeypatch, tmp_path):
    import sellbird.dashboard as dash

    monkeypatch.setattr(dash, "DB_PATH", tmp_path / "x" / "sellbird.db")
    assert current_home().db_path == tmp_path / "x" / "sellbird.db"
    assert current_home().data_dir == tmp_path / "x"


def test_default_home_reads_legacy_globals():
    import sellbird.dashboard as dash
    import sellbird.integrations.microsoft as ms
    from sellbird.paths import PROJECT_ROOT

    h = default_home()
    assert h.root == PROJECT_ROOT
    assert h.config_file is None and not h.hosted
    assert h.dashboard_token_file == dash.TOKEN_FILE
    assert h.agent_token_file == h.data_dir / "agent-token"
    assert h.m365_token_file == ms.TOKEN_FILE
    assert h.env_file == PROJECT_ROOT / ".env"
    assert h.prompts_dir == PROJECT_ROOT / "prompts"
    assert h.skills_dir == PROJECT_ROOT / "skills"


def test_use_home_sets_and_resets(tmp_path):
    a = Home.for_root(tmp_path / "a")
    with use_home(a):
        assert current_home() is a
    assert current_home() != a


def test_use_home_resets_after_exception(tmp_path):
    a = Home.for_root(tmp_path / "a")
    with pytest.raises(RuntimeError):
        with use_home(a):
            raise RuntimeError("boom")
    assert current_home() != a


@pytest.mark.asyncio
async def test_concurrent_tasks_keep_their_own_home(tmp_path):
    homes = [Home.for_root(tmp_path / n) for n in ("a", "b")]

    async def worker(h):
        seen = []
        with use_home(h):
            for _ in range(10):
                seen.append(current_home())
                await asyncio.sleep(0)
        return seen

    results = await asyncio.gather(*(worker(h) for h in homes))
    for h, seen in zip(homes, results):
        assert len(seen) == 10
        assert all(s is h for s in seen)


@pytest.mark.asyncio
async def test_to_thread_inherits_home(tmp_path):
    a = Home.for_root(tmp_path / "a")
    with use_home(a):
        seen = await asyncio.to_thread(current_home)
    assert seen is a


def test_require_self_hosted_raises_in_hosted(tmp_path):
    with use_home(Home.for_root(tmp_path, mode="hosted")):
        with pytest.raises(NotOnHosted) as e:
            require_self_hosted("local_training")
    assert e.value.payload["error"] == "not_on_hosted"
    message = e.value.payload["message"]
    assert message.startswith("This runs only on your own computer (training through")
    assert "on the server instead" in message


def test_require_self_hosted_passes_when_self_hosted(tmp_path):
    with use_home(Home.for_root(tmp_path)):
        require_self_hosted("local_training")


def test_an_unknown_local_only_feature_is_a_bug(tmp_path):
    with pytest.raises(ValueError, match="unknown local-only feature"):
        require_self_hosted("training")


def test_every_local_only_feature_says_why():
    from sellbird.workspace_home import HOSTED_REFUSED, LOCAL_ONLY

    assert HOSTED_REFUSED == tuple(LOCAL_ONLY)
    assert all(reason.strip() for reason in LOCAL_ONLY.values())


def test_brain_reads_prompts_and_skills_from_the_current_home(tmp_path):
    from sellbird.brain import Brain

    (tmp_path / "prompts").mkdir()
    (tmp_path / "skills").mkdir()
    (tmp_path / "prompts" / "writer.md").write_text("hi {{name}}", encoding="utf-8")
    (tmp_path / "skills" / "tone.md").write_text("be brief", encoding="utf-8")
    brain = Brain.__new__(Brain)  # load_prompt/load_skill need no config
    with use_home(Home.for_root(tmp_path)):
        assert brain.load_prompt("writer", name="Dana") == "hi Dana"
        assert brain.load_skill("tone") == "be brief"


def test_agency_modules_use_the_active_workspace_database(tmp_path):
    """Agency records and uploaded assets must stay inside each Home."""
    from sellbird import (
        agency_advanced, agency_acquisition, agency_assets, agency_calendar,
        agency_finance, agency_prospect_demos, agency_reports,
        agency_sales_pipeline,
    )

    modules = (
        agency_advanced, agency_acquisition, agency_assets, agency_calendar,
        agency_finance, agency_prospect_demos, agency_reports,
        agency_sales_pipeline,
    )
    home_a = Home.for_root(tmp_path / "workspace-a", mode="hosted")
    home_b = Home.for_root(tmp_path / "workspace-b", mode="hosted")

    with use_home(home_a):
        for module in modules:
            assert module._db_path() == home_a.db_path
        assert agency_assets._asset_root() == home_a.data_dir / "agency-assets"

    with use_home(home_b):
        for module in modules:
            assert module._db_path() == home_b.db_path
        assert agency_assets._asset_root() == home_b.data_dir / "agency-assets"


def test_agency_database_explicit_test_override_is_preserved(monkeypatch, tmp_path):
    from sellbird import agency_assets

    override = tmp_path / "test-only.db"
    monkeypatch.setattr(agency_assets, "DB", override)
    with use_home(Home.for_root(tmp_path / "hosted")):
        assert agency_assets._db_path() == override


def test_dashboard_core_discovery_state_uses_the_active_workspace_database(tmp_path):
    import sellbird.dashboard as dash

    home = Home.for_root(tmp_path / "active-workspace", mode="hosted")
    with use_home(home):
        assert dash._state().db_path == str(home.db_path)


@pytest.mark.asyncio
async def test_agent_access_off_setting_uses_active_workspace_database(monkeypatch, tmp_path):
    import sellbird.dashboard as dash

    home = Home.for_root(tmp_path / "workspace", mode="hosted")
    home.db_path.parent.mkdir(parents=True)
    home.db_path.touch()
    # The checkout's default DB must not exist for this regression to be meaningful.
    monkeypatch.setattr(dash, "DB_PATH", tmp_path / "unrelated-default" / "sellbird.db")

    class WorkspaceState:
        async def get_setting(self, key):
            assert key == dash.AGENT_ACCESS_KEY
            return "off"

    monkeypatch.setattr(dash, "_state", lambda: WorkspaceState())
    with use_home(home):
        assert await dash._agent_is_off() is True


@pytest.mark.asyncio
async def test_dashboard_query_db_reads_active_workspace_database(monkeypatch, tmp_path):
    import sqlite3
    import sellbird.dashboard as dash

    home = Home.for_root(tmp_path / "workspace", mode="hosted")
    home.db_path.parent.mkdir(parents=True)
    with sqlite3.connect(home.db_path) as db:
        db.execute("CREATE TABLE workspace_probe(value TEXT)")
        db.execute("INSERT INTO workspace_probe VALUES('workspace-a')")
    monkeypatch.setattr(dash, "DB_PATH", tmp_path / "unrelated-default" / "sellbird.db")

    with use_home(home):
        assert await dash.query_db("SELECT value FROM workspace_probe") == [{"value": "workspace-a"}]


def test_extra_inboxes_are_checked_in_active_workspace(monkeypatch, tmp_path):
    import sqlite3
    import sellbird.dashboard as dash

    home = Home.for_root(tmp_path / "workspace", mode="hosted")
    home.db_path.parent.mkdir(parents=True)
    with sqlite3.connect(home.db_path) as db:
        db.execute("CREATE TABLE mailboxes(id TEXT PRIMARY KEY, state TEXT)")
        db.execute("INSERT INTO mailboxes VALUES('workspace-mailbox','connected')")
    monkeypatch.setattr(dash, "DB_PATH", tmp_path / "unrelated-default" / "sellbird.db")

    with use_home(home):
        assert dash._extra_inboxes_connected() is True


def test_dashboard_env_file_helpers_use_active_workspace(monkeypatch, tmp_path):
    import sellbird.dashboard as dash

    home = Home.for_root(tmp_path / "workspace", mode="hosted")
    home.root.mkdir(parents=True)
    default_env = tmp_path / "unrelated-default.env"
    default_env.write_text("DEFAULT_ONLY=keep\n", encoding="utf-8")
    monkeypatch.setattr(dash, "ENV_FILE", default_env)
    monkeypatch.delenv("SELLBIRD_WORKSPACE_TEST_KEY", raising=False)

    home.env_file.write_text("EXISTING=preserve\n", encoding="utf-8")
    with use_home(home):
        assert dash._read_env_file() == {"EXISTING": "preserve"}
        dash._write_env_file({"SELLBIRD_WORKSPACE_TEST_KEY": "workspace-secret"})

    assert "SELLBIRD_WORKSPACE_TEST_KEY=workspace-secret" in home.env_file.read_text(encoding="utf-8")
    assert default_env.read_text(encoding="utf-8") == "DEFAULT_ONLY=keep\n"
    assert __import__("os").environ["SELLBIRD_WORKSPACE_TEST_KEY"] == "workspace-secret"


def test_dashboard_config_fallback_uses_active_workspace(monkeypatch, tmp_path):
    import sellbird.config as config
    import sellbird.dashboard as dash

    home = Home.for_root(tmp_path / "workspace", mode="hosted")

    def missing_config():
        raise config.ConfigFileNotFoundError("missing")

    monkeypatch.setattr(config, "_find_config_file", missing_config)
    with use_home(home):
        assert dash._resolve_config_file() == home.config_file


@pytest.mark.asyncio
async def test_dashboard_process_logs_use_active_workspace(monkeypatch, tmp_path):
    import sellbird.dashboard as dash

    home = Home.for_root(tmp_path / "workspace", mode="self_hosted")
    home.data_dir.mkdir(parents=True)
    (home.data_dir / "sellbird.log").write_text("workspace log\n", encoding="utf-8")
    monkeypatch.setattr(dash, "LOG_FILE", tmp_path / "unrelated.log")
    (tmp_path / "unrelated.log").write_text("wrong workspace\n", encoding="utf-8")

    with use_home(home):
        assert await dash.get_sellbird_logs() == {"lines": ["workspace log"]}


def test_dashboard_pid_check_uses_active_workspace(monkeypatch, tmp_path):
    import sellbird.dashboard as dash

    home = Home.for_root(tmp_path / "workspace", mode="self_hosted")
    home.data_dir.mkdir(parents=True)
    (home.data_dir / "sellbird.pid").write_text("12345", encoding="utf-8")
    monkeypatch.setattr(dash, "PID_FILE", tmp_path / "unrelated.pid")
    monkeypatch.setattr(dash, "_sellbird_process", None)
    monkeypatch.setattr(dash, "pid_alive", lambda pid: pid == 12345)
    monkeypatch.setattr(dash, "loop_lock_held", lambda lock: True)

    with use_home(home):
        assert dash._check_sellbird_pid() == 12345
