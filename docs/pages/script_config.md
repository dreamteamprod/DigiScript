## Configuring the Script

Heading over to the **Script** section in the left sidebar will take you to the page where you can configure script revisions and the script itself.

### Script Revisions

The **Revisions** tab is where you can manage script revisions. The table shows all revisions of the script and allows you to Add, Delete, Edit, or Load a revision.

![](../images/config_show/script_revisions.png)

The **Live** column shows whether each revision is ready to be used for a live show. A revision which is **Not ready** lists what is wrong with it, and a session cannot be started while it is the current one. See [Readiness for Live Shows](#readiness-for-live-shows).

**With collaborative editing on**: when the current revision changes, anyone who is only viewing the script is moved to the new one.

**With collaborative editing on**: if the current revision has an unsaved collaborative draft, loading, creating, or deleting revisions is blocked (with a tooltip explaining why) until the draft is saved or discarded. A banner at the top of this page offers a **Discard Draft** button for exactly this case — it warns if anyone is currently editing, since discarding reverts everyone's unsaved work, not just yours.

![](../images/config_show/script_collab_discard_draft_banner.png)

**While anyone is editing or cutting the script**, in either editor, the current revision cannot be changed: loading another revision, creating one which becomes current, and deleting the current one are all refused with a message. This includes you, if you left the Script tab without clicking **Stop Editing** or **Stop Cutting**. Branching from another revision without making it current, and deleting a revision which is not current, do not change the current revision, so the server still allows them. The page nevertheless disables those buttons while another browser tab is editing in the classic editor, or while the current revision has a collaborative draft.

#### Understanding Script Revisions

Script revisions function similar to version control systems like Git - they track the state of your script at different points in time. This allows you to:
- Roll back the script to a previous version if needed
- Compare what has changed between revisions
- Maintain different versions of the script for different performances

#### Revision Branch Graph

The **Revision Branch Graph** provides a visual representation of your script's revision history, showing how revisions branch and evolve over time.

![](../images/config_show/script_revision_graph_branched.png)

The graph displays:
- **Blue nodes**: Regular revisions
- **Green nodes**: The current active revision (with animated pulse effect)
- **Lines with arrows**: Show the parent-child relationship between revisions

##### Interacting with the Graph

You can interact with the revision graph in several ways:

**Clicking on Nodes**: Click any node in the graph to open a detailed modal showing:
- Revision metadata (number, description, dates)
- Previous (parent) revision
- Child revisions (branches created from this revision)
- Actions: Load This Revision, Create Branch From Here

![](../images/config_show/script_revision_detail_modal.png)

**Pan and Zoom**: Use your mouse or trackpad to pan around the graph and see all revisions. The zoom controls in the top-right corner allow you to:
- Zoom in (+)
- Zoom out (-)
- Reset zoom (↻)

**Collapse the Graph**: Click the chevron icon in the graph header to collapse/expand the graph card, saving screen space when not needed.

##### Creating Branches

You can create alternative versions of your script by branching from any revision:

1. Click on the revision you want to branch from
2. Click **Create Branch From Here** in the detail modal
3. Enter a description for the new branch
4. Click **OK**

![](../images/config_show/script_create_branch_modal.png)

**Important**: When creating a branch from the current revision, the new revision becomes the active revision. When branching from a non-current revision, the new branch is created as an alternative version without changing which revision is currently loaded.

#### Creating a New Revision

Click **New Revision** to create a new revision. You'll need to provide a description for the revision to help identify it later.

When you create a new revision, its base state is copied from the currently loaded revision. Any changes you make to the script after that point will only affect the active revision - other revisions remain unchanged, preserving the complete history of your script.

### Stage Direction Styles

The **Stage Direction Styles** tab lets you define the visual appearance of stage direction lines throughout your script. Each style controls the text formatting applied when that style is assigned to a stage direction line.

#### Creating a New Style

Click **New Style** to open the style editor. You can configure:

- **Description** — a name for the style (e.g. "Narrator", "Whisper")
- **Default Styles** — toggle Bold, Italic, and Underline
- **Default Text Format** — Default, Uppercase, or Lowercase
- **Text Colour** — a colour picker for the text colour
- **Background Colour** — optionally enable and choose a background highlight colour

A live preview of the style is shown at the top of the editor so you can see how it will appear in the script before saving.

#### Importing Styles from Another Show

Click **Import Style** to open the import modal. This shows all stage direction styles from every other show in your DigiScript instance, grouped by show name. Each style is displayed with its live preview so you can see exactly what it will look like.

Click **Import** next to any style to copy it into the current show. The import creates an independent copy — changes to the imported style will not affect the original show, and vice versa. The modal stays open so you can import multiple styles in a single session.

If no other shows have stage direction styles defined, a message is shown indicating there are no styles available to import.

### Script Content

The **Script** tab is where you edit the actual script content. When you first navigate to this tab, you'll see an empty script interface:

![](../images/config_show/script_empty.png)

#### Editing the Script

DigiScript has two script editing experiences, chosen for the whole server by an admin via the **Collaborative Script Editing** setting (Settings page, General section). It cannot be changed while anyone is editing or cutting the script, a collaborative session has people in it, or an unsaved draft exists.

- **Off (default): Classic editing.** One person edits at a time, over a simple save/discard model. See [Classic Editing](#classic-editing) below.
- **On: Collaborative editing.** Several people can edit the script at once, with changes merging live and a shared autosaved draft. See [Collaborative Editing](#collaborative-editing) below.

Whichever mode is active, the rest of this page — line types, multi-part lines, page navigation — works the same way; only how you get into edit mode, and how you save, differs.

##### Classic Editing

To begin editing, click the **Begin Editing** button. This requests exclusive edit access from the backend, ensuring only one person can edit the script at a time to prevent conflicting changes.

Your edit access belongs to the browser tab you started editing in: each tab has its own connection identity, so another tab does not share it. (A tab created with the browser's **Duplicate tab** command is the exception: it starts as a copy of the original tab and shares its edit access.) If a different user logs in on a tab, that tab is given a new connection identity: the previous user's edit access never passes to them, and it is released after the usual grace period. Edit access survives a page reload: if you refresh the page, or your connection drops briefly, while editing, you come back still in edit mode, as long as you are still logged in as the same user. Unsaved changes in the script editor are lost on reload, so save before refreshing. If you close the browser, or it loses its connection for good, the lock is released a few seconds later and then other users can begin editing. Logging out normally releases it straight away. If your login had already expired, the lock is instead released once that page reloads or closes and its grace period ends, because an expired login can no longer use the lock.

If the connection is lost for longer, the tab keeps your unsaved changes but no longer holds edit access, and a scene can be moved to another act in the meantime. When you click **Edit** again and save, lines in that scene are saved under its new act. If that would leave the script going back and forth between acts, the page is not saved and the message says which scene or page is the problem: tick the lines, use **Move to Scene** to put them in a scene of the right act, then save again. A save is also refused if a line you add, or move to another act, at the top of a page would start it in an earlier act than the page before ends.

Once you have edit access, you'll see options to **Save** the script, along with a row of **Add Dialogue** / **Add Direction** / **Add Cue** / **Add Gap** buttons at the end of the page, and a **+ Add Line Here** divider between every pair of existing lines for inserting one in the middle.

##### Collaborative Editing

Click **Edit** to join the shared draft as an editor. Unlike classic editing, several people can click **Edit** at the same time and edit different (or the same) lines together — concurrent changes merge automatically rather than overwriting each other. Everyone else viewing the script (not editing) sees the last *saved* content only; they won't see edits live until they join as an editor themselves.

![](../images/config_show/script_collab_editing.png)

Once editing, you get the same add-line controls and line selection (tick line numbers to **Set Character or Group** or **Move to Scene** across several lines at once — see [Selecting Several Lines](#selecting-several-lines) below) as classic editing, plus:

- **Save** writes the shared draft to the database, visible to everyone (including non-editors) once it completes. Save is disabled while any line is still open for editing, or while the draft has a line that fails validation (the reason is shown as a tooltip) — fix or finish that line first.
- **Stop Editing** leaves the draft. If it has unsaved changes, a confirmation dialog asks you to choose **Keep Editing** (cancel and stay in the draft), **Keep Draft** (leave the unsaved draft in place — anyone, including you, can resume editing it later), or **Discard** (revert to the last saved content for everyone currently in the draft, not just you).

  ![](../images/config_show/script_collab_stop_editing_modal.png)
- If auto-save is enabled (User Settings), the draft saves itself periodically as a quiet toast notification rather than the classic editor's blocking "Saving Script" dialog — the collaborative draft is already synced to every other editor and checkpointed server-side, so a missed autosave tick is lower-stakes than classic's REST-only autosave. It silently skips a tick if the draft currently has an invalid line somewhere, rather than showing an error on every editor's screen — it catches up once that line is fixed.
- An **● Unsaved draft** indicator next to the page number tells everyone, editor or not, that there is unsaved work in progress, even if they aren't editing right now.

  ![](../images/config_show/script_collab_unsaved_draft.png)
- A **"Here now"** presence button next to the page number shows a stack of avatars (up to four, then a **+N** overflow) and how many people are here. Click it to open the full list: everyone currently viewing or editing the script, including you (marked with a **You** pill), with their role — **editor**, **viewer**, or **cutting** (a viewer who has joined to cut — see Cut Mode below) — and, for anyone with the live draft open, which page they're on and how many lines they have open. It updates live as people join, leave, or move around.

  Click **Jump to** on anyone else's row to go straight to them: if they're on a different page, you're taken there; if they're already on your page with a line open, that line scrolls into view and briefly highlights.
- An avatar with a user's name appears directly on any line that a connected session currently has open for editing — including your own session in another tab, not just other people's. The avatar carries a small pencil badge, and the line itself gets a highlighted border, matching the "editing" colour used elsewhere on this page. It appears even on a line you yourself also have open at the same time (shown instead as a note on your own open editor, so it doesn't collide with your own controls), and clears as soon as they close that line (or disconnect).

  ![](../images/config_show/script_collab_line_badge.png)
- If your connection briefly drops a change and your editor notices (e.g. a garbled update from another session), it quietly asks the server for a fresh copy of the draft to recover, rather than needing you to rejoin by hand — you may still see a brief "Failed to apply an update" notice while this happens.
- If one of your own edits ever leaves a page corrupted (extremely rare — e.g. a connection glitch mid-edit), you'll see a warning naming the affected page: that page has been reset to empty, and whatever content it held is lost. Everyone else only sees the page reset itself, with no warning, since it wasn't their change.

The draft is written to disk every 30 seconds, when the last person leaves it, and when the server is shut down normally. A crash or power cut can lose the edits made since the last of these. If the draft cannot be written as it closes, for example because the disk is full, the people in it, and those who made the edits and are still connected, are told that the latest changes have been lost.

While the server cannot write the draft to disk, everyone editing it sees a warning at the top of the editor, including anyone who joins in the meantime. **Save** the script straight away, as unsaved changes could otherwise be lost, and ask an administrator to check the server's disk space and logs. The **Stop Editing** dialog repeats the warning, since choosing **Keep Draft** then would leave your latest changes only in the server's memory, where they are lost when the last person leaves the script or the server restarts. The warning goes once the draft is written or saved again. Saving does not fix the cause, so if the server still cannot write the draft, the warning returns after further edits.

![](../images/config_show/script_collab_checkpoint_warning.png)

Cut mode (see below) is unavailable while a draft exists, and vice versa — editing and cutting are mutually exclusive in both modes.

![](../images/config_show/script_collab_cut_mode.png)

#### Line Types

DigiScript supports four types of script lines, each serving a specific purpose. You add any of them from the end-of-page row of buttons, or from a **+ Add Line Here** divider between two existing lines:

##### Dialogue Lines

The default line type for character speech. Dialogue lines:
- Require a character or character group assignment
- Can contain up to 4 parts (multi-part lines) in FULL mode

![](../images/config_show/script_dialogue_line_editing.png)

To create a dialogue line:
1. Click **Add Dialogue** (at the end of the page, or from an **+ Add Line Here** divider between two existing lines)
2. Choose the **Character** or **Character Group** speaking the line
3. Enter the line content
4. Click **Done**, or press **Enter** to finish the line and open a new blank dialogue line right below it

A brand-new line also has a **Dialogue / Direction / Cue / Gap** switch, so you can change your mind about its type before finishing it (an already-saved line keeps its type). The Act and Scene are inherited automatically from the line it was added next to, rather than chosen per line — the only exception is the very first line of an empty script, where Act and Scene selects are shown directly since there is nothing to inherit from. To move existing lines into a different act or scene, select them and use **Move to Scene** — see [Selecting Several Lines](#selecting-several-lines) below.

##### Stage Direction Lines

Non-dialogue text for describing actions, movements, or technical directions. Stage direction lines:
- Contain a single text field
- Display in italic formatting with customizable styling
- Can be styled with Stage Direction Styles (system-level or user preferences)
- Optionally tagged to a character or character group (see below)

![](../images/config_show/script_stage_direction_editing.png)

To create a stage direction, click **Add Direction**.

###### Tagged Stage Directions

A stage direction can optionally be tagged to a **Character** or **Character Group**. This is useful when a stage direction is specific to a character and should appear visually under that character's heading in the script — for example, a move or action described directly after a character speaks.

To tag a stage direction:
1. In the line editor, use the **Character** or **Character Group** dropdown to select who the stage direction belongs to. Leave both as "N/A" for a generic (untagged) stage direction.
2. Only one of character or character group can be set — not both.

When a tagged stage direction is displayed in the script, a character heading appears above it (just as one does above dialogue) whenever the character has changed since the previous line. In the compact live view, the character name appears in the left-hand character column.

##### Cue Lines

Special lines designed for placing technical cues without associated dialogue. Cue lines:
- Have no editable content (displayed as "Cue Lines have no editable content")
- Provide a clean attachment point for cues (LX, SND, etc.)
- Are useful for cues that occur between dialogue or during pauses

![](../images/config_show/script_cue_line_editing.png)

To create a cue line, click **Add Cue**.

##### Spacing Lines

Blank lines that add vertical spacing in your script. Spacing lines:
- Have no editable content (displayed as "Spacing Lines have no editable content")
- Are automatically hidden in live shows

![](../images/config_show/script_spacing_line_editing.png)

To create a spacing line, click **Add Gap**.

#### Editing a Line

The script page looks like the finished script: click anywhere on a line (or its **Click to edit** link, which appears on hover) to open it in place. While editing:

- **Done** finishes the line and closes it — nothing more happens.
- **Enter** (in the line's text field) finishes the line and opens a new blank dialogue line immediately below it, for typing a scene straight through.
- **Esc** is the same as Done.
- **↑** and **↓** move to the previous or next line without losing your place.
- **Delete Line** removes the line entirely.

**Enter** and **↑**/**↓** act while the "What they say" text field has focus, and **Esc** works from anywhere inside the open line. A Cue or Gap line has no text field, so in both the classic and collaborative editors the line's own card takes focus instead: **Esc** and **↑**/**↓** still work there, while **Enter** does nothing. The same applies if you switch an unsaved line to a Cue or Gap with the line type buttons. The hint under the open line lists the keys that currently apply.

**Esc**/**Enter** only close a line that currently passes validation — an incomplete line stays open until you either finish it or click **Delete Line**. **↑**/**↓** are navigation rather than "I'm finished", so they move to the neighbouring line even if the current one is incomplete; **Save** stays disabled, naming the offending line, until it is fixed. While an input method editor (IME) is composing text, **↑**/**↓** are left to the IME.

The script cannot be saved while any line is still open for editing.

#### Selecting Several Lines

While editing, every line shows a checkbox beside its number. Ticking it selects that line; ticking another line extends the selection to cover both. The selection is always one contiguous block, so while hovering or keyboard-focusing a checkbox, any line whose selected state would flip if you clicked now is outlined to preview the change. Ticking either end of the current selection shrinks it by one from that end, keeping the rest selected; ticking a line in the middle of the selection instead collapses the whole thing down to just that line, since removing a middle line can't keep the rest in one contiguous block either way. The selection is confined to the current page, and clears when you change page or complete any of the actions below. Saving, including autosave, keeps the same lines selected. A bar appears above the script showing how many lines are selected, with:

- **Set Character or Group** — reassign the speaker (or character group) across every selected line that has a part at the chosen position, with a preview of what will change before you confirm. Choose which **Part** (1-4) the new assignment targets.
- **Move to Scene** — move every selected line into a different act and scene.
- **Delete n Lines** — remove the whole selection.
- **Clear Selection** — deselect everything without changing anything.

![](../images/config_show/script_collab_selection_bar.png)


#### Multi-Part Lines

Dialogue lines can be made up of multiple parts (up to 4 per line) in **FULL mode**. This is useful for:
- Songs where multiple characters sing simultaneously
- Scenes where characters talk over each other
- Parallel dialogue

Click the green plus button in the line editor to add additional line parts. These will display as multiple columns in the script view.

![](../images/config_show/script_multi_part_dialogue_full_mode.png)

**Note**: In COMPACT mode, multi-part lines are not available as the layout is optimized for single-column display. The add button for additional parts will not be visible when editing shows configured with COMPACT mode.

#### Page Navigation

Use the **Prev Page** and **Next Page** buttons at the top of the editor to navigate between pages of your script as it grows, or **Go to Page** to jump straight to one. Page numbers are whole numbers starting at 1.

In the classic editor, a page which cannot be loaded is not opened for editing: you stay on the page you were on. If it is the page the editor is opening on, or reloading after you save it or stop editing, you are shown **Unable to load page** with a **Retry** button instead.

#### Cut Mode

Instead of editing, you can click **Cuts** to mark line parts as cut for the live show, without changing the script content itself. Cut mode is exclusive with editing: it's blocked while anyone is editing or has an unsaved draft, and editing is blocked while someone is cutting. Saving cuts does not create a new script revision.

Saving replaces the whole set of cuts, so DigiScript fetches the latest cuts each time you enter Cut Mode, and lines only become clickable once they have arrived. If they cannot be loaded, a message is shown and Cut Mode is closed; click **Cuts** to try again. Cut Mode is also closed, with a message, if the connection is interrupted for long enough that the server releases it, and any unsaved cuts are discarded. If DigiScript cannot confirm that you are cutting, for example because of a network problem, it tries again for a few seconds and then closes Cut Mode with a message. If the connection to the server is down at that point, you stay in Cut Mode and DigiScript checks again once it reconnects. The same applies to **Edit** in either editor: if DigiScript cannot confirm that you are editing, it releases the edit access and tells you to try again. In the collaborative editor, reloading the page while cutting brings you back into Cut Mode, though cuts you had not saved are lost. A tab created with **Duplicate tab** shares the original's cut access, so it opens in Cut Mode too, and the last save wins.

The server only accepts cuts from the browser tab which holds the cut lock (in the classic editor, the edit lock). Cuts cannot be saved through the API using an [API token](user_settings.md#api-tokens) on its own.

You cannot stop cutting while your cuts are still being saved.

In both editors, DigiScript asks before you leave the page, reload it or close the tab while there are unsaved cuts or a cut save is still running. It does not ask when it has to move you itself, such as when a live show starts or the current show is changed.

#### Saving Your Work

**Classic editing**: when you're ready to save, ensure no lines are in edit mode, then click the green **Save Script** button. Your changes will be saved to the currently loaded revision.

In the classic editor, if a page cannot be saved, the message says why, which pages were saved and which still have unsaved changes. Your changes stay in the editor. If the server rejected the page (for example, a live show has started, or you no longer have permission), autosave pauses until you save successfully, or stop editing and start again. Leaving the page and returning does not resume it. It also pauses if the connection is lost while a page is being saved, because the page may already have been saved: check the saved script (for example in a new tab) before saving again, or lines could be added twice. After a server error, autosave carries on trying.

In the classic editor, a save carries on if you move to another page within DigiScript before it finishes. If you return while it is still running, editing is disabled until it completes. Reloading or closing the tab stops the save part way, so wait for it to finish first.

**Collaborative editing**: click **Save** at any time while editing (see [Collaborative Editing](#collaborative-editing) above) — there's no separate "finish editing first" step, since a draft can be saved while other editors keep working on it.

#### Readiness for Live Shows

A script is checked before it can be used in a live show, so that a fault is found beforehand and not during a performance. A revision is ready when:

- every line has a page number;
- the lines follow one another in a single unbroken order, from the first line of the script to the last, without going back to an earlier page;
- every stored value of each line can be read.

Empty pages and an empty script are allowed. The result is shown in the **Live** column of the Revisions tab, and **Start Session** is refused if the current revision is not ready. A revision which is not ready shows **Not ready** with the number of problems: click it to list them. A compiled copy is not made of a revision which is not ready.

The script editors stop new faults being saved, so a revision is normally only unready because of data saved by an older version of DigiScript. When DigiScript is upgraded it repairs the revisions where the correct order can be worked out. If a session is live during an upgrade on a revision which is not ready, the session is ended and the reason is written to the server log.

#### Broken Line Order

DigiScript stores which line follows which across the whole script. If that order is broken, DigiScript cannot know the right order for you, so it shows you the problems and you fix them.

In the example below, the lines of page 3 have lost their order, and page 5 is no longer linked to page 4.

To repair a revision:

1. To keep a copy of the script as it is, create a new revision first. The new revision has the same faults, and you can repair either one.
2. On the **Revisions** tab, click the **Not ready** button to see every problem, grouped by page, then click **Repair revision**. The **Repair** button beside the revision does the same. It does not need to be the current revision. If you are editing the script, click **Stop Editing** first.

   ![](../images/config_show/script_revision_not_ready.png)

   ![](../images/config_show/script_revision_problems.png)

3. The repair page opens the first page to save. It shows how many pages are left, **What to do** on this page and why it is listed. **Previous to fix**, **Choose page** and **Next to fix** move between those pages, and **All problems** lists every problem.

   The lines are shown in the best order which can be worked out from what is stored. Where nothing says what comes next, a divider reads **Order unknown here. Does the next line follow on?** The greyed lines above and below are the end of the page before and the start of the page after. A line with no page number is outlined.

   ![](../images/config_show/script_repair.png)

4. Put the lines right: move them up or down, edit or delete them. Deleting a line also removes its cues. Lines cannot be added here: once the revision is ready, add any which are missing in the script editor.

   ![](../images/config_show/script_repair_reordered.png)

5. Click **Save page** at the bottom of the window. The next page to save opens.
6. A page which is only missing its link to another page often needs no changes. Check that it follows on from the greyed lines, then save it, as saving is what links it to the pages either side.

   ![](../images/config_show/script_repair_context.png)

7. When no pages are left, the revision is ready for a live show.

   ![](../images/config_show/script_repair_ready.png)

The revision is ready once no problems are left. Saving one page can change the problems of the pages next to it.

Check the order carefully, especially at each divider. Where the stored order says nothing at all, the lines are roughly in the order they were created, which may not be the order of the script.

The repair page works in both classic and collaborative editing. While the repair page is open nobody else can edit or cut the script, and it cannot be used during a live session, or while the revision has an unsaved collaborative draft: save or discard the draft first.

The **Repair** button is not offered if a line holds a value which cannot be read. Load an earlier revision which is ready, or have the database corrected.

While a page is damaged, the classic script editor and the cue editor do not load it, and collaborative editing refuses to open a script with a broken order. Use the repair page instead. Collaborative editing can still open a script whose only fault is lines with no page number, and saving it gives them one.

The classic editor also refuses to save a page which was changed since you loaded it, and shows **Unable to save script**. Reload the page and make your changes again.

#### View Mode

After saving, you can switch to view mode to see how the script will appear during a live show:

![](../images/config_show/script_view_mode.png)

View mode provides a clean reading interface without the editing controls, similar to what you will see during the show.

Once the script has been configured, you can [Configure Cues](./cue_config.md) or learn how to run a [Live Show](./live_show.md).