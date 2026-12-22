## System Configuration

The **System Config** section, accessible from the top navigation bar, provides system-wide configuration options including user management, RBAC settings, system settings, and show management.

![](../images/config_system/system_overview.png)

### System Tab

The **System** tab provides an overview of the current system state:

- **Version**: Displays the current DigiScript version and checks for available updates.
- **Connected Clients**: Shows the number of WebSocket clients currently connected to the server. Click "View Clients" to see details about each connected session.
- **Hostname**: The fully-qualified domain name (FQDN) of the server machine.
- **IP Address**: The primary outbound IP address the server is reachable on.
- **Port**: The port the server is listening on.

#### Version Checker

The version checker automatically checks for new DigiScript releases when the server starts, and periodically (every hour) thereafter. The version status shows:

- **Current version**: The version of DigiScript currently running
- **Status badge**: Indicates whether you're up to date (green), an update is available (yellow), or the check failed (red)
- **Latest version**: When an update is available, shows the newest version number with a link to the release notes
- **Last checked**: Timestamp of when the version was last checked

Click the **Check Now** button to manually trigger a version check against the GitHub releases.

### System Settings

The **Settings** tab allows you to configure system-wide settings that apply across all shows:

![](../images/config_system/settings_tab.png)

The **Telemetry** category controls anonymous usage reporting — see
[Anonymous Usage Telemetry](./telemetry.md) for exactly what's collected and how to opt out.

These settings control global application behavior and defaults. Settings configured here apply system-wide unless overridden at the user or show level.

### Users and RBAC

DigiScript allows you to create system-wide users and configure Role Based Authorization (RBAC) to control their access to shows and resources. This is an optional feature - the `admin` user created during application first launch has permissions to perform all actions and can be used as the sole administrator. However, adding users allows you to delegate specific permissions for tasks like configuring shows, editing scripts, or managing cues.

#### Managing Users

To configure users, a show must first be loaded. Navigate to the **System Config** page from the top navigation bar, then select the **Users** tab. This displays a table of all system users:

![](../images/config_user/users_overview_new.png)

The users table shows:
- Username
- Created on, Last login and Last seen timestamps
- User Type (Admin or Standard User)
- Actions (RBAC, Edit, Reset Password, Delete)

#### Creating Users

Click the **New User** button (or **New Admin** to create an admin account directly) to add a new user. You'll need to provide:
- Username (must be unique across the entire system)
- Password (8 to 72 characters)

If a user cannot be created or edited, the dialog stays open with what you entered, and a message tells you why.

Users are created at the system level and are not tied to individual shows. Their access to specific shows and resources is controlled through RBAC configuration.

#### Resetting a User's Password

Admins can reset another user's password from the Users table. DigiScript generates a temporary password made of four random words (for example `word-word-word-word`) and shows it once; the user must choose a new password (8 to 72 characters) the next time they log in.

![](../images/config_user/reset_password_modal.png)

#### Login Protection

To slow down password guessing, repeated failed logins are throttled. After 5 failed attempts for the same username (or 20 failed attempts from the same network address), further login attempts are refused with a "Too many failed login attempts" message for 30 seconds, which doubles with each additional failure up to 15 minutes. While a username or address is locked out, even the correct password is refused until the delay ends. The counters are only forgotten after a quiet period following the end of a lockout, so retrying the moment a lockout ends does not give a fresh set of attempts. A successful login clears the username's counter. The throttle is held in memory, so it resets when the server restarts.

> **Note:** DigiScript does not read forwarded-client-address headers (such as `X-Forwarded-For`), so if it is served through a reverse proxy, every client behind that proxy shares one address counter. The username counter is shared by everyone, so someone who repeatedly fails to log in as a user can briefly lock that user out; wait for the delay shown, then try again. If a lockout needs clearing immediately, restart the server.

#### Editing Users

To change a user's properties, click the **Edit** button next to their row. This opens a modal where you can:

- Toggle the user's account type between **Admin** and **Standard User**

> **Note:** You cannot edit your own account via this interface. Admin status changes take effect immediately — the user's next API request will reflect the updated role.

#### Configuring RBAC

Once users have been created, their permissions can be configured by clicking the **RBAC** button next to each user. This opens a detailed permissions interface where you can:
- Grant or revoke access to specific shows
- Set permissions per resource type (e.g., Shows, Scripts, Cue Types)
- Configure fine-grained permissions per specific resource (e.g., write access to lighting cues but not sound cues)

RBAC configuration determines what shows a user can access and what actions they can perform within those shows.

### Log Redaction

The **Enable Log Redaction** system setting is on by default. While it is on, passwords, tokens and other credentials are replaced with a placeholder in logged HTTP request bodies, and WebSocket messages are logged as their operation name and size only.

Turn it off to see the raw HTTP and WebSocket content while debugging. Request bodies and WebSocket messages are logged at debug level, so also set **Log Level** to `DEBUG` (the default is `INFO`). **Warning:** with redaction off, the logs contain credentials and authentication tokens, so only disable it temporarily and treat the log files as sensitive. A value you have saved is never changed by a later change to a setting's default.

### Log Viewer

The **Logs** tab (admin only) provides a real-time view of server and client log entries stored in the in-memory log buffer.

#### Sources

- **Server** — Application-level logs from the DigiScript backend: HTTP request access logs (successful 1xx-3xx responses are logged at `DEBUG`, client errors at `WARNING`, server errors at `ERROR`), request body and WebSocket message debug logs (only shown when the Log Level is `DEBUG`), WebSocket connection events, and general application messages. HTTP request metrics (`tornado_http_requests_total`, `tornado_http_request_duration_seconds`) are exposed on `/debug/metrics`; WebSocket upgrades (HTTP 101) are not counted in the request-status series.
- **Client** — Logs forwarded from connected browser clients via the `/api/v1/logs/batch` endpoint.

#### Username Attribution

All log entries are attributed to the logged-in user where one is present:

- **Server logs**: Each HTTP access log line and request-body debug line includes `[username]` in the message (e.g. `200 GET /api/v1/user/settings (127.0.0.1) [alice] 5.23ms`). WebSocket messages and close events also include the username once the connection has been authenticated.
- **Client logs**: The server extracts the username from the JWT token on each batch submission, so all client log entries are attributed even if the client sends no user information itself.
- **Client log limits**: Submitting client logs requires being logged in, so entries generated before login are held in the browser and sent after login. A single batch may contain at most 100 entries, messages are truncated at 4 KB, oversized extra data is dropped, and each IP address is limited to 600 entries per minute (further entries are rejected until the window resets).
- **Server file paths**: The database, log, compiled script and draft script locations are only shown to administrators (on the Settings tab); other users and logged-out visitors never receive them.

#### Authentication Audit Log

Security-relevant authentication actions are recorded as `AUDIT` lines (logger `DigiScript.Audit`) at the default `INFO` log level, independent of the **Enable Log Redaction** setting. Successes are logged at `INFO` and failures at `WARNING`. The covered events are login, logout, password change, admin password reset, token refresh, API token generation and revocation, and user creation, update (such as changing the admin flag) and deletion (on both the v1 and v2 APIs). For user management events the username is the acting administrator and `target_user_id` identifies the affected account; the creation of the very first user is logged without an actor. For example:

- `AUDIT user_delete success username="admin" user_id=1 ip=203.0.113.5 target_user_id=7`
- `AUDIT login failure username="alice" user_id=3 ip=203.0.113.5 reason=bad_password`
- `AUDIT login failure username="alcie" ip=203.0.113.5 reason=unknown_user` (no `user_id`, because no such account exists)
- `AUDIT login failure username="alice" ip=203.0.113.5 reason=throttled retry_after=300` (the client was locked out after repeated failed attempts, so the password was not checked)
- `AUDIT password_reset success username="admin" user_id=1 ip=203.0.113.5 target_user_id=4` (the username is the administrator who performed the reset)

A failed login records whether the username was unknown or the password was wrong, but the response sent to the client is identical in both cases. Passwords, tokens and API keys are never deliberately logged. The username of a failed login is recorded as typed, so text mistakenly entered into the username field (for example a password) will appear in the log; treat the log files as sensitive. Usernames typed by a client are stripped of control characters, truncated to 64 characters and quoted, and the client address is quoted unless it is a valid IP address. The events are also counted in the `digiscript_auth_events_total{event,result}` Prometheus metric (per event type and result, never per user; every combination is reported as `0` until it first occurs), which is useful for alerting on bursts of failed logins.

#### Filtering

Use the **Username** filter field to show only entries from a specific user. This filter applies to both Server and Client sources. Combined with the **Level** and **Search** filters, you can quickly isolate activity from a particular user across the full log stream.

### Security Settings

The **Security** category in the Settings tab contains authentication-related configuration.

#### JWT Token Lifetime

Controls how long JWT access tokens remain valid after they are issued. The available options are:

| Option | Duration |
|--------|----------|
| 1 hour | 1 hour |
| 6 hours | 6 hours |
| 12 hours | 12 hours |
| 1 day *(default)* | 24 hours |
| 1 week | 7 days |
| 1 month (30 days) | 30 days |

**Reducing the lifetime** takes effect immediately — any token whose issue time is older than the new limit will be rejected on the next request, even if the token's expiry date has not passed yet. Affected users are redirected to the login page.

**Increasing the lifetime** applies to newly-issued tokens. Active users automatically receive a refreshed token within 30 minutes, at which point the longer lifetime takes effect for their session.

Logging out invalidates the session token permanently, including across a server restart.

> **Note:** This setting applies to JWT browser session tokens only. API tokens (long-lived keys used for machine-to-machine access) are not subject to this lifetime limit.

### Backup Management

The **Backups** tab allows admin users to view and manage database backup files. DigiScript automatically creates a timestamped copy of the database file before running any database migration, ensuring you can recover data if a migration causes issues.

The tab displays:
- A summary line showing the total number of backups and combined disk usage
- A table listing each backup file with its filename, size, and creation date

To delete a backup, click the **Delete** button next to it and confirm the action. Deletion is permanent and cannot be undone.

> **Note:** Backup files accumulate over time as you upgrade DigiScript. Periodically reviewing and removing old backups helps reclaim disk space once you are confident the corresponding migrations completed successfully.

### RBAC Roles and Mappings

The current RBAC mappings are as follows:

* Shows:
  * Read: Unused
  * Write: Create, edit, delete show resources such as acts, scenes, characters etc
  * Execute: Start and stop show sessions (See [Live Show](./live_show.md))
* Cuetypes:
  * Read: Unused
  * Write: Create, edit and delete cues of a particular type
  * Execute: Unused
* Script:
  * Read: Unused
  * Write: Make changes to the script
  * Execute: Unused