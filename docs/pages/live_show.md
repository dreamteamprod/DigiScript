## Running a Live Show

Going to the **Sessions** tab in the Show Config page will show the history of previous live sessions, as well as allowing you to start a new session.

![](../images/config_show/sessions.png)

Click the **Start Session** button to begin a new live session. This will automatically navigate you, and all other connected clients, to the live show page.

While a session is live, a different show can't be loaded. The **Shows** page in System Config disables **Load Show**, **Delete** and **Save and Load** until the session is stopped; a new show can still be set up with **Save**.

A client which was disconnected when the session started or stopped catches up when it reconnects: it shows the session as running, or finished, without you reloading the page. It stays on the page it was on, so use the **Live** link to join a session which started while it was away. The live show page is the exception: if its session finished while the client was away, it returns to the home page, and if a new session had started by then, it reloads.

### Live Show Interface

The live show page displays your script with cues, along with session information. The interface shows:
- Current run time of the session
- Page number of the current script position
- Script content with associated cues
- **End Show** button to stop the current session

When script content is loaded, you'll see the lines and their associated cues:

![](../images/live_show/live_with_script.png)

#### Damaged Pages

If the stored line order of a page is broken, the live view shows a warning above it: **Page N is damaged: its lines may be incomplete or out of order.** The show can carry on, but check that page against another copy of the script. See [Broken Line Order](./script_config.md#broken-line-order).

#### Pages Which Fail to Load

If a page of the script can't be fetched, for example because the network dropped, the live view shows a warning where that page belongs: **Page N could not be loaded. Retrying…** It keeps trying by itself, first after 2 seconds and then less often, up to every 15 seconds, so there is nothing to click. When the page arrives it replaces the warning and the view stays where it was, unless it was waiting for a line on that page (where the show is, or the leader's line if you are following), in which case it moves there.

In Leader Mode, the arrow keys, Page Up, Page Down and the mouse wheel stop at a missing page until it has loaded, in both directions, so followers are not taken past lines you have not seen.

### Script Display Modes

Your show's script mode (selected during show creation) affects how the script appears during live shows:

#### FULL Mode

In FULL mode, the script displays in a multi-column layout where:
- Multiple characters can speak simultaneously (up to 4 parts per line)
- Multi-part dialogue appears in separate columns side-by-side

![](../images/live_show/live_show_full_mode_with_cues.png)

#### COMPACT Mode

In COMPACT mode, the script displays in a single-column layout where:
- Only one character speaks per line
- The layout is streamlined for dialogue-heavy shows

![](../images/live_show/live_show_compact_mode_with_cues.png)

### Show Modes

The live show supports three modes:

#### Leader Mode
The user who starts the show session becomes the **leader** for that session. The leader controls the script position, and all other clients automatically follow their view. This is indicated at the top of the page.

#### Follower Mode
All other connected clients (whether logged in or not) will automatically follow the leader's script position. They see the same script content and position as the leader.

#### Manual Mode
If the leader's page is reloaded, or its connection drops for a moment, it keeps its leadership. The server holds the leader's place for a few seconds, the reconnecting page picks it up again, and followers are not interrupted. This also holds when the leader user has the live view open in more than one tab, browser or device and all of them reload at once (for example after **Jump To Page** or **Reload Clients**): the one that was leading stays the leader. (Each tab has its own connection identity. A tab made with the browser's **Duplicate tab** command starts as a copy of the original, so the two count as one.) Leadership is only kept by a page that is still logged in as the leader user, and logging out normally hands it on. If a different user logs in on the leader's tab, that tab is given a new connection identity and leadership is handed on after the grace period; it never passes to the other user. (If the login had already expired, it is handed on once that page reloads or closes and its grace period ends.)

If the leader's client stays disconnected for longer than that, leadership passes to another connected tab or device logged in as the same user, if there is one. If there isn't, all other clients become "orphaned" and switch to manual mode, where they can control their own script position independently. If the original leader's client then reconnects while nobody else has taken over, it automatically resumes leadership, and all orphaned clients return to follower mode.

### Current Cue Footer

A "Current Cues" footer bar at the bottom of the script area shows the last cue that has been passed for every cue type, updating automatically as the script scrolls. This gives a quick "where are we" reference without needing to keep the script's cue column in view. Cues are displayed using the same colours and labels as they appear in the script itself.

The footer is shown by default, including to people watching without logging in. Each logged-in user can turn it off independently from the **Settings** tab of the User Settings page (**Show current cue footer in Live view**). The preference is saved to your account and persists across sessions and devices.

### Jumping to a Page

Users with the show **Execute** role (and admins) can move the live show to a specific page: click **Live Config** in the navigation bar, select **Jump To Page** and enter a page number. Every connected client reloads at the new page. You do not need to be the leader to do this, but the page must be a whole number of 1 or more, and requests from users without the Execute role are ignored.

![](../images/live_show/live_jump_to_page_modal.png)

### Act Intervals

If an act has **Interval After** set, an interval banner appears between the last line of that act and the first line of the next, in every script mode. The banner is a solid amber block reading, for example, "Act 1 - Interval". Acts without **Interval After** get no banner and no **Start Interval** button. The interval will only display if there is script content in both acts surrounding the interval.

In the full view the banner spans the script column, level with the **Start Interval** button in the cue column; in the compact view it spans the full width with **Start Interval** below it. Only the script leader sees the **Start Interval** button.

### Stage Manager Pane

During a live show, you can enable a Stage Manager pane that displays props and scenery allocations for each scene. This provides a quick reference for stage management during performances.

To enable the Stage Manager pane:

1. Click on the **Live Config** dropdown in the navigation bar
2. Select **Enable Stage Manager**

The Stage Manager pane will appear on the right side of the screen:

![](../images/live_show/live_stage_manager_pane.png)

#### Stage Manager Features

- **Scene List**: Shows all scenes in the show as collapsible cards
- **Current Scene**: The scene cards can be expanded to show allocated items
- **Scenery Section**: Lists all scenery items allocated to each scene, grouped by type
- **Props Section**: Lists all props allocated to each scene, grouped by type
- **Plan Button**: Opens a planning modal showing which items are being set (brought on stage) and struck (removed) for the selected scene, with crew names listed beneath each assigned item
- **Auto-scroll**: The current scene card is automatically expanded, and the pane scrolls to keep it visible as the show progresses

![](../images/live_show/live_plan_modal_crew.png)

Click on a scene header to expand or collapse its details. The Stage Manager pane provides a quick at-a-glance view of what items are needed for each scene, helping the stage management team track prop and scenery requirements throughout the performance.

To disable the Stage Manager pane, click **Live Config** and select **Disable Stage Manager**.