"""Unit tests for cli_anything.homeassistant.core.user_admin — no real HA required."""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from cli_anything.homeassistant import homeassistant_cli as cli_mod
from cli_anything.homeassistant.core import user_admin
from cli_anything.homeassistant.utils.homeassistant_backend import HomeAssistantError


class TestUserAdmin:
    # ────────────────────────────────────────────────────────────────────
    # create_user
    # ────────────────────────────────────────────────────────────────────

    def test_create_user_ws_payload(self, fake_client):
        """create_user sends config/auth/create with name."""
        fake_client.set_ws("config/auth/create", {"user": {"id": "u1", "name": "Alice"}})
        user_admin.create_user(fake_client, name="Alice")
        assert fake_client.ws_calls == [
            {"type": "config/auth/create", "payload": {"name": "Alice"}}
        ]

    def test_create_user_with_group_ids(self, fake_client):
        """create_user includes group_ids when provided."""
        fake_client.set_ws("config/auth/create", {"user": {"id": "u1"}})
        user_admin.create_user(fake_client, name="Bob", group_ids=["g1", "g2"])
        call = fake_client.ws_calls[-1]
        assert call["payload"]["group_ids"] == ["g1", "g2"]

    def test_create_user_with_local_only(self, fake_client):
        """create_user includes local_only when provided."""
        fake_client.set_ws("config/auth/create", {"user": {"id": "u2"}})
        user_admin.create_user(fake_client, name="Carol", local_only=True)
        call = fake_client.ws_calls[-1]
        assert call["payload"]["local_only"] is True

    def test_create_user_return_shape(self, fake_client):
        """create_user returns the dict with user record."""
        expected = {"user": {"id": "u3", "name": "Dave", "is_active": True}}
        fake_client.set_ws("config/auth/create", expected)
        result = user_admin.create_user(fake_client, name="Dave")
        assert "user" in result
        assert result["user"]["id"] == "u3"

    def test_create_user_empty_name(self, fake_client):
        """Raises ValueError when name is empty."""
        with pytest.raises(ValueError, match="name"):
            user_admin.create_user(fake_client, name="")

    # ────────────────────────────────────────────────────────────────────
    # update_user
    # ────────────────────────────────────────────────────────────────────

    def test_update_user_name_only(self, fake_client):
        """update_user sends config/auth/update with user_id and name."""
        fake_client.set_ws("config/auth/update", {"user": {"id": "u1", "name": "New"}})
        user_admin.update_user(fake_client, user_id="u1", name="New")
        assert fake_client.ws_calls == [
            {"type": "config/auth/update",
             "payload": {"user_id": "u1", "name": "New"}}
        ]

    def test_update_user_is_active(self, fake_client):
        """update_user includes is_active when provided."""
        fake_client.set_ws("config/auth/update", {"user": {"id": "u2"}})
        user_admin.update_user(fake_client, user_id="u2", is_active=False)
        call = fake_client.ws_calls[-1]
        assert call["payload"]["is_active"] is False

    def test_update_user_group_ids(self, fake_client):
        """update_user includes group_ids when provided."""
        fake_client.set_ws("config/auth/update", {"user": {"id": "u3"}})
        user_admin.update_user(fake_client, user_id="u3", group_ids=["g3"])
        call = fake_client.ws_calls[-1]
        assert call["payload"]["group_ids"] == ["g3"]

    def test_update_user_local_only(self, fake_client):
        """update_user includes local_only when provided."""
        fake_client.set_ws("config/auth/update", {"user": {"id": "u4"}})
        user_admin.update_user(fake_client, user_id="u4", local_only=True)
        call = fake_client.ws_calls[-1]
        assert call["payload"]["local_only"] is True

    def test_update_user_multiple_fields(self, fake_client):
        """update_user can update multiple fields at once."""
        fake_client.set_ws("config/auth/update", {"user": {"id": "u5"}})
        user_admin.update_user(fake_client, user_id="u5", name="Updated",
                             is_active=True, group_ids=["g1"])
        call = fake_client.ws_calls[-1]
        assert call["payload"]["name"] == "Updated"
        assert call["payload"]["is_active"] is True
        assert call["payload"]["group_ids"] == ["g1"]

    def test_update_user_return_shape(self, fake_client):
        """update_user returns the dict with updated user record."""
        expected = {"user": {"id": "u6", "name": "Modified"}}
        fake_client.set_ws("config/auth/update", expected)
        result = user_admin.update_user(fake_client, user_id="u6", name="Modified")
        assert "user" in result
        assert result["user"]["name"] == "Modified"

    def test_update_user_empty_user_id(self, fake_client):
        """Raises ValueError when user_id is empty."""
        with pytest.raises(ValueError, match="user_id"):
            user_admin.update_user(fake_client, user_id="", name="New")

    def test_update_user_no_updateable_fields(self, fake_client):
        """Raises ValueError when no updateable fields are provided."""
        with pytest.raises(ValueError, match="pass at least one"):
            user_admin.update_user(fake_client, user_id="u7")

    # ────────────────────────────────────────────────────────────────────
    # create_credential
    # ────────────────────────────────────────────────────────────────────

    def test_create_credential_ws_payload(self, fake_client):
        """create_credential sends config/auth_provider/homeassistant/create."""
        fake_client.set_ws("config/auth_provider/homeassistant/create", {})
        user_admin.create_credential(fake_client, user_id="u1",
                                     username="alice", password="secret")
        assert fake_client.ws_calls == [
            {"type": "config/auth_provider/homeassistant/create",
             "payload": {"user_id": "u1", "username": "alice",
                        "password": "secret"}}
        ]

    def test_create_credential_return_shape(self, fake_client):
        """create_credential returns the WS response dict."""
        fake_client.set_ws("config/auth_provider/homeassistant/create", {})
        result = user_admin.create_credential(fake_client, user_id="u2",
                                              username="bob", password="pass123")
        assert isinstance(result, dict)

    def test_create_credential_empty_user_id(self, fake_client):
        """Raises ValueError when user_id is empty."""
        with pytest.raises(ValueError, match="user_id"):
            user_admin.create_credential(fake_client, user_id="",
                                        username="alice", password="secret")

    def test_create_credential_empty_username(self, fake_client):
        """Raises ValueError when username is empty."""
        with pytest.raises(ValueError, match="username"):
            user_admin.create_credential(fake_client, user_id="u3",
                                        username="", password="secret")

    def test_create_credential_empty_password(self, fake_client):
        """Raises ValueError when password is empty."""
        with pytest.raises(ValueError, match="password"):
            user_admin.create_credential(fake_client, user_id="u4",
                                        username="carol", password="")

    # ────────────────────────────────────────────────────────────────────
    # delete_credential
    # ────────────────────────────────────────────────────────────────────

    def test_delete_credential_ws_payload(self, fake_client):
        """delete_credential sends config/auth_provider/homeassistant/delete."""
        fake_client.set_ws("config/auth_provider/homeassistant/delete", {})
        user_admin.delete_credential(fake_client, username="alice")
        assert fake_client.ws_calls == [
            {"type": "config/auth_provider/homeassistant/delete",
             "payload": {"username": "alice"}}
        ]

    def test_delete_credential_return_shape(self, fake_client):
        """delete_credential returns the WS response dict."""
        fake_client.set_ws("config/auth_provider/homeassistant/delete", {})
        result = user_admin.delete_credential(fake_client, username="bob")
        assert isinstance(result, dict)

    def test_delete_credential_empty_username(self, fake_client):
        """Raises ValueError when username is empty."""
        with pytest.raises(ValueError, match="username"):
            user_admin.delete_credential(fake_client, username="")

    # ────────────────────────────────────────────────────────────────────
    # change_password
    # ────────────────────────────────────────────────────────────────────

    def test_change_password_ws_payload(self, fake_client):
        """change_password sends config/auth_provider/homeassistant/change_password."""
        fake_client.set_ws("config/auth_provider/homeassistant/change_password", {})
        user_admin.change_password(fake_client, current_password="old",
                                   new_password="new")
        assert fake_client.ws_calls == [
            {"type": "config/auth_provider/homeassistant/change_password",
             "payload": {"current_password": "old", "new_password": "new"}}
        ]

    def test_change_password_return_shape(self, fake_client):
        """change_password returns the WS response dict."""
        fake_client.set_ws("config/auth_provider/homeassistant/change_password", {})
        result = user_admin.change_password(fake_client,
                                            current_password="secret1",
                                            new_password="secret2")
        assert isinstance(result, dict)

    def test_change_password_empty_current(self, fake_client):
        """Raises ValueError when current_password is empty."""
        with pytest.raises(ValueError, match="current_password"):
            user_admin.change_password(fake_client, current_password="",
                                      new_password="new")

    def test_change_password_empty_new(self, fake_client):
        """Raises ValueError when new_password is empty."""
        with pytest.raises(ValueError, match="new_password"):
            user_admin.change_password(fake_client, current_password="old",
                                      new_password="")

    def test_change_password_same_as_current(self, fake_client):
        """Raises ValueError when new_password equals current_password."""
        with pytest.raises(ValueError, match="new_password must differ"):
            user_admin.change_password(fake_client, current_password="same",
                                      new_password="same")


class TestDeleteUser:
    # ────────────────────────────────────────────────────────────────────
    # delete_user (config/auth/delete — v1.66.0)
    # ────────────────────────────────────────────────────────────────────

    def test_delete_user_ws_payload(self, fake_client):
        """delete_user sends config/auth/delete with user_id."""
        fake_client.set_ws("config/auth/delete", {})
        user_admin.delete_user(fake_client, user_id="uuid-1")
        assert fake_client.ws_calls == [
            {"type": "config/auth/delete", "payload": {"user_id": "uuid-1"}}
        ]

    def test_delete_user_returns_ws_response(self, fake_client):
        """delete_user returns whatever HA answers (usually {})."""
        fake_client.set_ws("config/auth/delete", {"user": {"id": "uuid-1"}})
        assert user_admin.delete_user(fake_client, user_id="uuid-1") == {
            "user": {"id": "uuid-1"}
        }

    def test_delete_user_empty_user_id(self, fake_client):
        """Raises ValueError on an empty id; no wire call is made."""
        with pytest.raises(ValueError, match="user_id"):
            user_admin.delete_user(fake_client, user_id="")
        assert fake_client.ws_calls == []


class TestDeleteUserNamedErrors:
    """HA's named answers, translated rather than passed through raw."""

    def test_no_delete_self_translation(self, fake_client):
        """Deleting your own id is refused by HA — the code survives."""
        fake_client.set_ws_error("config/auth/delete", "no_delete_self")
        with pytest.raises(HomeAssistantError) as excinfo:
            user_admin.delete_user(fake_client, user_id="self-id")
        assert excinfo.value.code == "no_delete_self"

    def test_no_delete_self_message_mentions_remedy(self, fake_client):
        """The refusal names the remedy instead of HA's terse code."""
        fake_client.set_ws_error("config/auth/delete", "no_delete_self")
        with pytest.raises(HomeAssistantError) as excinfo:
            user_admin.delete_user(fake_client, user_id="self-id")
        assert "another ADMIN" in str(excinfo.value)

    def test_not_found_translation(self, fake_client):
        """Unknown user_id → not_found, pointing at `auth users`."""
        fake_client.set_ws_error("config/auth/delete", "not_found")
        with pytest.raises(HomeAssistantError) as excinfo:
            user_admin.delete_user(fake_client, user_id="ghost")
        assert "auth users" in str(excinfo.value)
        assert excinfo.value.code == "not_found"

    def test_other_codes_pass_through(self, fake_client):
        """unauthorized etc. is raised unchanged."""
        fake_client.set_ws_error("config/auth/delete", "unauthorized")
        with pytest.raises(HomeAssistantError) as excinfo:
            user_admin.delete_user(fake_client, user_id="u1")
        assert excinfo.value.code == "unauthorized"


class TestSetupMfa:
    # ────────────────────────────────────────────────────────────────────
    # setup_mfa (auth/setup_mfa — v1.66.0)
    # ────────────────────────────────────────────────────────────────────

    def test_start_flow_payload(self, fake_client):
        """Starting sends auth/setup_mfa with mfa_module_id only."""
        form = {"type": "form", "flow_id": "f-1", "data_schema": []}
        fake_client.set_ws("auth/setup_mfa", form)
        result = user_admin.setup_mfa(fake_client, mfa_module_id="totp")
        assert fake_client.ws_calls == [
            {"type": "auth/setup_mfa", "payload": {"mfa_module_id": "totp"}}
        ]
        assert result["flow_id"] == "f-1"

    def test_continue_flow_payload(self, fake_client):
        """Continuing sends flow_id + user_input, never mfa_module_id."""
        fake_client.set_ws("auth/setup_mfa", {"type": "create_entry"})
        user_admin.setup_mfa(
            fake_client, flow_id="f-1", user_input={"code": "123456"}
        )
        assert fake_client.ws_calls == [
            {"type": "auth/setup_mfa", "payload": {"flow_id": "f-1", "user_input": {"code": "123456"}}}
        ]

    def test_continue_without_user_input(self, fake_client):
        """Continuing with no user_input sends flow_id only (HA allows)."""
        fake_client.set_ws("auth/setup_mfa", {"type": "form"})
        user_admin.setup_mfa(fake_client, flow_id="f-1")
        assert fake_client.ws_calls[-1]["payload"] == {"flow_id": "f-1"}

    def test_module_and_flow_id_are_exclusive(self, fake_client):
        """Both (or neither) module+flow_id raises; HA's schema is Exclusive."""
        with pytest.raises(ValueError, match="exactly one"):
            user_admin.setup_mfa(fake_client, mfa_module_id="totp", flow_id="f-1")
        with pytest.raises(ValueError, match="exactly one"):
            user_admin.setup_mfa(fake_client)
        assert fake_client.ws_calls == []

    def test_user_input_rejected_on_start(self, fake_client):
        """user_input only ever travels with flow_id."""
        with pytest.raises(ValueError, match="flow_id"):
            user_admin.setup_mfa(fake_client, mfa_module_id="totp", user_input={"code": "1"})
        assert fake_client.ws_calls == []

    def test_user_input_must_be_a_dict(self, fake_client):
        """A non-dict user_input is refused before the wire."""
        with pytest.raises(ValueError, match="dict"):
            user_admin.setup_mfa(fake_client, flow_id="f-1", user_input="code=123456")
        assert fake_client.ws_calls == []

    def test_no_module_named_error(self, fake_client):
        """An unknown module answers no_module — not unknown_command."""
        fake_client.set_ws_error("auth/setup_mfa", "no_module")
        with pytest.raises(HomeAssistantError) as excinfo:
            user_admin.setup_mfa(fake_client, mfa_module_id="totypo")
        assert excinfo.value.code == "no_module"


class TestDeposeMfa:
    # ────────────────────────────────────────────────────────────────────
    # depose_mfa (auth/depose_mfa — v1.66.0)
    # ────────────────────────────────────────────────────────────────────

    def test_depose_payload(self, fake_client):
        """depose sends only mfa_module_id — HA acts on the connection user."""
        fake_client.set_ws("auth/depose_mfa", "done")
        result = user_admin.depose_mfa(fake_client, mfa_module_id="totp")
        assert fake_client.ws_calls == [
            {"type": "auth/depose_mfa", "payload": {"mfa_module_id": "totp"}}
        ]
        assert result == "done"

    def test_depose_empty_module_id(self, fake_client):
        """Raises ValueError on an empty module id; no wire call."""
        with pytest.raises(ValueError, match="mfa_module_id"):
            user_admin.depose_mfa(fake_client, mfa_module_id="")
        assert fake_client.ws_calls == []

    def test_disable_failed_named_error(self, fake_client):
        """An unregistered module answers disable_failed."""
        fake_client.set_ws_error("auth/depose_mfa", "disable_failed")
        with pytest.raises(HomeAssistantError) as excinfo:
            user_admin.depose_mfa(fake_client, mfa_module_id="ghost")
        assert excinfo.value.code == "disable_failed"


class TestUserLifecycleCliWiring:
    """CLI wiring: options reach the core functions; bad input aborts cleanly."""

    @pytest.fixture
    def client(self, fake_client, monkeypatch):
        monkeypatch.setattr(cli_mod, "make_client", lambda ctx: fake_client)
        return fake_client

    @staticmethod
    def _invoke(*args, json_out=True, input=None):
        full = ["--url", "http://fake.local:8123", "--token", "t"]
        if json_out:
            full.append("--json")
        return CliRunner().invoke(cli_mod.cli, full + list(args), input=input, obj={})

    def test_user_delete_reaches_core(self, client):
        client.set_ws("config/auth/delete", {})
        result = self._invoke("auth", "user", "delete", "uuid-9", "--yes")
        assert result.exit_code == 0, result.output
        assert client.ws_calls[-1]["payload"] == {"user_id": "uuid-9"}

    def test_user_delete_asks_for_confirmation(self, client):
        """Without --yes it prompts; `n` aborts with NO wire call."""
        result = self._invoke("auth", "user", "delete", "uuid-9", input="n\n")
        assert result.exit_code != 0
        assert client.ws_calls == []

    def test_user_delete_named_error_is_clean(self, client):
        client.set_ws_error("config/auth/delete", "no_delete_self")
        result = self._invoke("auth", "user", "delete", "self-id", "--yes")
        assert result.exit_code != 0
        assert "no_delete_self" in result.output + str(result.exception)

    def test_user_delete_json_output(self, client):
        client.set_ws("config/auth/delete", {})
        result = self._invoke("auth", "user", "delete", "uuid-9", "--yes")
        assert json.loads(result.output) == {}

    def test_mfa_setup_start_reaches_core(self, client):
        client.set_ws("auth/setup_mfa", {"type": "form", "flow_id": "f-1"})
        result = self._invoke("auth", "mfa", "setup", "--module", "totp")
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["flow_id"] == "f-1"
        assert client.ws_calls[-1]["payload"] == {"mfa_module_id": "totp"}

    def test_mfa_setup_continue_reaches_core(self, client):
        client.set_ws("auth/setup_mfa", {"type": "create_entry"})
        result = self._invoke(
            "auth", "mfa", "setup", "--flow-id", "f-1", "--input", "code=123456"
        )
        assert json.loads(result.output)["type"] == "create_entry"
        assert client.ws_calls[-1]["payload"] == {
            "flow_id": "f-1",
            "user_input": {"code": "123456"},
        }

    def test_mfa_setup_repeated_inputs(self, client):
        client.set_ws("auth/setup_mfa", {"type": "form"})
        result = self._invoke(
            "auth", "mfa", "setup",
            "--flow-id", "f-1",
            "--input", "a=x=y",
            "--input", "b=z",
        )
        assert result.exit_code == 0, result.output
        payload = client.ws_calls[-1]["payload"]
        assert payload["user_input"] == {"a": "x=y", "b": "z"}

    def test_mfa_setup_needs_module_or_flow_id(self, client):
        result = self._invoke("auth", "mfa", "setup")
        assert result.exit_code != 0
        assert "--module" in (result.output + str(result.exception))
        assert client.ws_calls == []

    def test_mfa_setup_input_without_flow_id(self, client):
        result = self._invoke("auth", "mfa", "setup", "--module", "totp", "--input", "code=1")
        assert result.exit_code != 0
        assert client.ws_calls == []

    def test_mfa_setup_bad_input_shape(self, client):
        result = self._invoke(
            "auth", "mfa", "setup", "--flow-id", "f-1", "--input", "novalue"
        )
        assert result.exit_code != 0
        assert "NAME=VALUE" in (result.output + str(result.exception))

    def test_mfa_depose_reaches_core(self, client):
        client.set_ws("auth/depose_mfa", "done")
        result = self._invoke("auth", "mfa", "depose", "totp", "--yes")
        assert result.exit_code == 0, result.output
        assert client.ws_calls[-1]["payload"] == {"mfa_module_id": "totp"}

    def test_mfa_depose_asks_for_confirmation(self, client):
        result = self._invoke("auth", "mfa", "depose", "totp", input="n\n")
        assert result.exit_code != 0
        assert client.ws_calls == []

    def test_commands_registered_on_groups(self):
        """A group defined and never attached looks fine in source and does
        not exist — assert the attach, not the definition."""
        for path in (("auth", "user", "delete"), ("auth", "mfa", "setup"), ("auth", "mfa", "depose")):
            grp = cli_mod.cli
            for name in path:
                assert grp is not None, path
                grp = grp.commands.get(name)
            assert grp is not None, path
