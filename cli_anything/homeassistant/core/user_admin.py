"""User and auth-provider admin — Unit U3.

Wraps the HA WebSocket API surface exposed by:

  homeassistant.components.config.auth:
    config/auth/create
    config/auth/update

  homeassistant.components.config.auth_provider_homeassistant:
    config/auth_provider/homeassistant/create
    config/auth_provider/homeassistant/delete
    config/auth_provider/homeassistant/change_password
    config/auth_provider/homeassistant/admin_change_password
    config/auth_provider/homeassistant/admin_change_username

THE `admin_*` PAIR IS OWNER-ONLY, NOT ADMIN-ONLY
    Despite the name, `require_admin` is only the outer gate on those two
    commands: the handler then checks `connection.user.is_owner` and raises
    `Unauthorized` if not. An ADMIN token is refused. There is exactly one
    owner per instance — the account created during onboarding — so an
    automation token minted by a second admin cannot reset passwords, and the
    failure reads as a bare `unauthorized` that names neither the requirement
    nor the remedy. Both wrappers say it in the error instead.

    They also differ from `change_password` in what they need: the admin form
    takes a `user_id` and NO current password, which is what makes it a reset
    (for a locked-out user) rather than a change.
"""

from __future__ import annotations


def create_user(
    client, *, name: str, group_ids: list[str] | None = None, local_only: bool | None = None
) -> dict:
    """Create a new user in Home Assistant.

    Sends ``config/auth/create`` via WebSocket.

    ``name`` — user's display name (required, must be non-empty).
    ``group_ids`` — list of group IDs for the user (optional).
    ``local_only`` — if True, user can only authenticate locally (optional).

    Returns a dict containing ``user`` — the created user record with ``id``.
    """
    if not name:
        raise ValueError("name must be a non-empty string")
    payload: dict = {"name": name}
    if group_ids is not None:
        payload["group_ids"] = list(group_ids)
    if local_only is not None:
        payload["local_only"] = local_only
    return client.ws_call("config/auth/create", payload)


def update_user(
    client,
    *,
    user_id: str,
    name: str | None = None,
    group_ids: list[str] | None = None,
    local_only: bool | None = None,
    is_active: bool | None = None,
) -> dict:
    """Update an existing user.

    Sends ``config/auth/update`` via WebSocket.

    ``user_id`` — the user's UUID (required, must be non-empty).
    ``name`` — new display name (optional).
    ``group_ids`` — new list of group IDs (optional).
    ``local_only`` — toggle local-only auth (optional).
    ``is_active`` — activate or deactivate the user (optional).

    At least one updateable field (name, group_ids, local_only, is_active)
    must be supplied.

    Returns a dict containing ``user`` — the updated user record.
    """
    if not user_id:
        raise ValueError("user_id must be a non-empty string")
    if name is None and group_ids is None and local_only is None and is_active is None:
        raise ValueError("pass at least one of name/group_ids/local_only/is_active")
    payload: dict = {"user_id": user_id}
    if name is not None:
        payload["name"] = name
    if group_ids is not None:
        payload["group_ids"] = list(group_ids)
    if local_only is not None:
        payload["local_only"] = local_only
    if is_active is not None:
        payload["is_active"] = is_active
    return client.ws_call("config/auth/update", payload)


def create_credential(client, *, user_id: str, username: str, password: str) -> dict:
    """Create homeassistant-provider credentials for a user.

    Sends ``config/auth_provider/homeassistant/create`` via WebSocket.

    ``user_id`` — the user's UUID (required, must be non-empty).
    ``username`` — login username (required, must be non-empty).
    ``password`` — login password (required, must be non-empty).

    Returns a dict (typically empty ``{}`` on success).
    """
    if not user_id:
        raise ValueError("user_id must be a non-empty string")
    if not username:
        raise ValueError("username must be a non-empty string")
    if not password:
        raise ValueError("password must be a non-empty string")
    payload: dict = {
        "user_id": user_id,
        "username": username,
        "password": password,
    }
    return client.ws_call("config/auth_provider/homeassistant/create", payload)


def delete_credential(client, *, username: str) -> dict:
    """Delete a homeassistant-provider credential by username.

    Sends ``config/auth_provider/homeassistant/delete`` via WebSocket.

    ``username`` — the username to delete (required, must be non-empty).

    Returns a dict (typically empty ``{}`` on success).
    """
    if not username:
        raise ValueError("username must be a non-empty string")
    payload: dict = {"username": username}
    return client.ws_call("config/auth_provider/homeassistant/delete", payload)


def change_password(client, *, current_password: str, new_password: str) -> dict:
    """Change the current user's password via the homeassistant provider.

    Sends ``config/auth_provider/homeassistant/change_password`` via WebSocket.

    ``current_password`` — the user's current password (required, non-empty).
    ``new_password`` — the new password (required, non-empty and != current).

    Returns a dict (typically empty ``{}`` on success).
    """
    if not current_password:
        raise ValueError("current_password must be a non-empty string")
    if not new_password:
        raise ValueError("new_password must be a non-empty string")
    if current_password == new_password:
        raise ValueError("new_password must differ from current_password")
    payload: dict = {
        "current_password": current_password,
        "new_password": new_password,
    }
    return client.ws_call("config/auth_provider/homeassistant/change_password", payload)


#: HA's codes for the two ways the `admin_*` pair fails on a valid request.
_ADMIN_CODES = {
    "user_not_found": "no user with that user_id (list them with `user list`)",
    "credentials_not_found": (
        "that user has no username/password credential to change — they sign in "
        "another way (a trusted network, or a link-only account). Give them one "
        "with `user credential-create` first"
    ),
}


def _admin_credential_call(client, command: str, payload: dict, *, action: str):
    """Send an owner-only credential command, naming why it was refused.

    `unauthorized` here means the TOKEN IS NOT THE OWNER'S, which the raw code
    does not say. Admin is not enough (see the module docstring).
    """
    from cli_anything.homeassistant.utils.homeassistant_backend import HomeAssistantError

    try:
        return client.ws_call(command, payload)
    except HomeAssistantError as exc:
        code = getattr(exc, "code", None)
        if code == "unauthorized":
            raise ValueError(
                f"Refused: {action} is OWNER-only. Being an admin is not enough — "
                "Home Assistant checks `user.is_owner`. Use a long-lived token "
                "belonging to the owner account (the one created at onboarding)."
            ) from exc
        if code in _ADMIN_CODES:
            raise ValueError(f"Cannot {action}: {_ADMIN_CODES[code]}.") from exc
        raise


def admin_change_password(client, *, user_id: str, password: str) -> dict:
    """Reset ANOTHER user's password. Owner-only; no current password needed.

    This is the locked-out-user remedy: `change_password` needs the existing
    password and this does not. The user is not notified and any session they
    already hold stays valid — HA does not revoke tokens on a password change,
    so a compromised account needs `auth-token delete` as well.

    Sends ``config/auth_provider/homeassistant/admin_change_password``.
    """
    if not user_id:
        raise ValueError("user_id must be a non-empty string")
    if not password:
        raise ValueError("password must be a non-empty string")
    _admin_credential_call(
        client,
        "config/auth_provider/homeassistant/admin_change_password",
        {"user_id": user_id, "password": password},
        action="resetting another user's password",
    )
    return {
        "applied": True,
        "user_id": user_id,
        "changed": "password",
        "note": (
            "Password reset. Existing sessions and long-lived tokens for this "
            "user are NOT revoked — use `auth-token list`/`delete` for that."
        ),
    }


def admin_change_username(client, *, user_id: str, username: str) -> dict:
    """Rename the login of ANOTHER user. Owner-only.

    The username is the LOGIN, not the display name — `user update --name`
    changes what the UI shows and leaves the credential alone. Changing this
    changes what the person types to sign in; their password is unaffected.

    Sends ``config/auth_provider/homeassistant/admin_change_username``.
    """
    if not user_id:
        raise ValueError("user_id must be a non-empty string")
    if not username:
        raise ValueError("username must be a non-empty string")
    _admin_credential_call(
        client,
        "config/auth_provider/homeassistant/admin_change_username",
        {"user_id": user_id, "username": username},
        action="renaming another user's login",
    )
    return {
        "applied": True,
        "user_id": user_id,
        "changed": "username",
        "username": username,
        "note": (
            "Login renamed. This is the sign-in username, not the display name "
            "(`user update --name`). The password is unchanged."
        ),
    }


# ────────────────────────────────────────────────────────────────────────────
# User deletion and MFA module lifecycle (v1.66.0)
#
# Two account-security surfaces the harness closed last:
#
#   homeassistant.components.config.auth:
#     config/auth/delete
#
#   homeassistant.components.auth.mfa_setup_flow:
#     auth/setup_mfa        (start OR continue an MFA-module setup flow)
#     auth/depose_mfa       (remove an MFA module from the ACTIVE user)
#
# THE GAPS: until now `auth user` could create and mutate users but never
# REMOVE one — `config/auth/delete` was the only user-deletion command Home
# Assistant registers (there is no REST equivalent), so an unwanted agent
# account could be created by CLI but retired only through the UI. And the
# MFA flow here is NOT the login MFA (`auth login --mfa-code`): it is
# SETUP/REMOVAL of a second factor on an account.
#
# THREE THINGS TO KNOW
#
# 1. `config/auth/delete` is admin-only and refuses the caller's own id.
#    HA answers `no_delete_self` — it cannot delete the account whose
#    connection would carry out the deletion. An unknown user_id answers
#    `not_found`. Deletion is immediate and irreversible: every credential,
#    refresh token and long-lived token of that user goes with it, and HA
#    does NOT ask twice — the confirmation belongs in this CLI.
#
# 2. `auth/depose_mfa` acts on the CALLER's own account, by design: the
#    schema takes only `mfa_module_id` — there is no user_id — because HA
#    disables the MFA module for `connection.user`. To depose someone
#    else's module you need THEIR credentials; this harness deliberately
#    does not take passwords beyond `auth login`. Removing a module the
#    user never enabled is a SILENT success: HA's
#    `async_disable_user_mfa` only saves when a key was actually popped,
#    and still answers `{"result": "done"}`. A missing module id answers
#    `disable_failed`.
#
# 3. `auth/setup_mfa` is a one-call data-entry flow: START it with
#    `mfa_module_id` (a form result comes back — for `totp`, the secret is
#    in `description_placeholders.code`); CONTINUE it with `flow_id` +
#    `user_input` (e.g. the 6-digit code). The two are exclusive — HA's
#    schema wraps them in `vol.Exclusive("module_or_flow_id")`. An unknown
#    module answers `no_module`, not `unknown_command`.


def delete_user(client, *, user_id: str) -> dict:
    """Delete a Home Assistant user. IRREVERSIBLE; admin-only.

    Sends ``config/auth/delete`` via WebSocket — the ONLY user-deletion
    command HA registers (there is no REST equivalent).

    HA refuses the caller's OWN user id with the named answer
    ``no_delete_self`` (the deletion would have to be carried out by the
    account it removes) and an unknown id with ``not_found``.

    Deletion is immediate: every credential, session and token of that user
    goes with it and nothing asks twice — the confirmation belongs in the
    CLI wrapper.
    """
    from cli_anything.homeassistant.utils.homeassistant_backend import HomeAssistantError

    if not user_id:
        raise ValueError("user_id must be a non-empty string")
    try:
        return client.ws_call("config/auth/delete", {"user_id": user_id})
    except HomeAssistantError as exc:
        if exc.code == "no_delete_self":
            raise HomeAssistantError(
                "HA refuses to delete YOUR OWN account over this connection "
                "(code no_delete_self) — the deletion would be carried out by "
                "the user it removes. Log in as another ADMIN (or the owner) "
                "with `auth login` and delete from there.",
                code=exc.code,
            ) from exc
        if exc.code == "not_found":
            raise HomeAssistantError(
                f"No user {user_id!r} exists on this instance (code not_found) "
                "— `auth users` lists the live ids.",
                code=exc.code,
            ) from exc
        raise


def setup_mfa(
    client,
    *,
    mfa_module_id: str | None = None,
    flow_id: str | None = None,
    user_input: dict | None = None,
) -> dict:
    """Start OR continue an MFA-module setup flow for the ACTIVE user.

    Sends ``auth/setup_mfa`` via WebSocket.

    START: pass ``mfa_module_id`` (e.g. ``totp``) and nothing else. The
    result is a form — a ``flow_id`` to continue with plus the step's
    ``data_schema``. For ``totp`` the generated secret is in
    ``description_placeholders.code`` (``url`` is its provisioning URI).

    CONTINUE: pass ``flow_id`` plus ``user_input`` — e.g.
    ``{"code": "123456"}`` for totp, computed against the returned secret.
    A ``create_entry`` type closes the flow and the module is ON.

    EXACTLY ONE of ``mfa_module_id`` / ``flow_id`` must be given — HA's
    schema makes them exclusive — and ``user_input`` only ever travels with
    ``flow_id``. An unknown module answers the named error ``no_module``.
    """
    from cli_anything.homeassistant.utils.homeassistant_backend import HomeAssistantError

    if bool(mfa_module_id) == bool(flow_id):
        raise ValueError(
            "pass exactly one of mfa_module_id (start a flow) or flow_id (continue one)"
        )
    if mfa_module_id:
        if user_input is not None:
            raise ValueError(
                "user_input belongs to a continuing flow — pass flow_id, not mfa_module_id"
            )
        try:
            return client.ws_call("auth/setup_mfa", {"mfa_module_id": mfa_module_id})
        except HomeAssistantError as exc:
            if exc.code == "no_module":
                raise HomeAssistantError(
                    f"MFA module {mfa_module_id!r} is not registered on this "
                    "instance (code no_module). The stock module is `totp`; "
                    "example modules only exist in test setups.",
                    code=exc.code,
                ) from exc
            raise
    if user_input is not None and not isinstance(user_input, dict):
        raise ValueError("user_input must be a dict of field names to string values")
    payload: dict = {"flow_id": flow_id}
    if user_input:
        payload["user_input"] = dict(user_input)
    return client.ws_call("auth/setup_mfa", payload)


def depose_mfa(client, *, mfa_module_id: str) -> dict:
    """Remove an MFA module from the ACTIVE user's account.

    Sends ``auth/depose_mfa`` via WebSocket. The schema takes only
    ``mfa_module_id`` — HA disables the module for the caller's own
    connection user; there is no user_id and this harness takes no
    passwords beyond `auth login`.

    HA answers ``done`` even when the user had no such module enabled
    (the depose only saves when a key was actually popped), so a silent
    success is not proof anything was removed — verify with
    ``auth me``/``auth users`` (``mfa_modules``) afterwards when it
    matters. A module id HA does not know answers ``disable_failed``.
    """
    from cli_anything.homeassistant.utils.homeassistant_backend import HomeAssistantError

    if not mfa_module_id:
        raise ValueError("mfa_module_id must be a non-empty string")
    try:
        return client.ws_call("auth/depose_mfa", {"mfa_module_id": mfa_module_id})
    except HomeAssistantError as exc:
        if exc.code == "disable_failed":
            raise HomeAssistantError(
                f"HA could not disable MFA module {mfa_module_id!r} on YOUR "
                "account (code disable_failed) — usually because no module "
                "with that id is registered, or the account is system-generated.",
                code=exc.code,
            ) from exc
        raise
