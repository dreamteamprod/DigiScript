## Configuring Cues

Go to the **Cues** section in the left sidebar to add cues to your script and configure cue types. It has three tabs: **Script Cues** (where you place cues, and the first tab), **Cue Types** and **Cue Counts**.

### Cue Types

The **Cue Types** tab lists the kinds of cue used in this show. Common examples include Lighting (LX), Sound (SND), or other technical cues specific to your production. When a show has none yet, the tab offers **New Cue Type** and **Import from Another Show**:

![](../images/config_show/cue_types_empty.png)

Only people who can edit the show can add, change or delete cue types. Everyone else sees the list, with a note saying so. While a show is running, cue types cannot be changed at all: the buttons are switched off and a banner says why.

#### Creating Cue Types

Click **New Cue Type** to open the new cue type panel beside the list (below it on a narrow screen). For each cue type you need to give:

- **Prefix**: A short identifier of up to 5 characters (e.g., "LX" for lighting, "SND" for sound). Required.
- **Description**: A fuller name, up to 100 characters. Optional.
- **Colour**: Required. Choose one of the eight swatches, or **Other Colour** to pick any colour. No colour is chosen to begin with.

The panel shows how the cue type will look as a cue in the Script Cues tab, and in the compact live view. **Save Cue Type** stays off until there is a prefix and a colour. If saving fails, the panel stays open with what you typed and says so.

![](../images/config_show/cue_type_new.png)

If you came from one of the suggestions on the Script Cues tab, the panel opens with that type filled in.

After saving, the cue type appears in the list. The list shows a sample cue in the type's colour, the prefix and description, and how many cues of that type are in the current script revision:

![](../images/config_show/cue_types.png)

The colour you choose is used throughout DigiScript to make cue types easy to recognise during configuration and live shows. Each person can override it for themselves in User Settings.

#### Editing Cue Types

Click **Edit** on a row to change that cue type in the same panel. The row being edited is highlighted. **Cancel** closes the panel without saving.

![](../images/config_show/cue_type_edit.png)

#### Deleting Cue Types

Click **Delete** on a row. The dialog tells you how many cues of that type are in the current script revision, including none, and always warns that the type's cues and cue groups in every other revision are deleted too. The **Delete** button only works once you tick **I want to delete these cues**.

![](../images/config_show/cue_type_delete.png)

#### Importing Cue Types from Another Show

If you have already set up cue types for another show, click **Import from Another Show** to copy them. The dialog lists the cue types of your other shows, grouped by show, with a tick box for each. Cue types are copied on their own: they are independent of the other show, and cues are not copied.

A cue type whose prefix this show already has (ignoring capitals) starts unticked, with a note, but you can still tick it. The button shows how many you have ticked, such as **Import 3 Cue Types**, and is off when none are. The types are added one at a time and you get one message when they are done. If some could not be added, the dialog says which, and offers to try just those again.

![](../images/config_show/cue_type_import.png)

### Adding Cues to the Script

The **Script Cues** tab is where you place cues in your script. It is the first tab, and it opens by default. It shows your script in the same layout as the live view: character names above their lines, the act and scene as a heading wherever they change, and your cues in a column on the left. When you first open it, your script has no cues:

![](../images/config_show/cue_configuration_empty.png)

There is no edit mode and no Save button for the page. Every change saves as soon as you make it, and anyone else working on the show sees it straight away.

If the show has no cue types yet, the tab asks you to add some first. Choose one of the common types (LX, SND, FLY or VID) to open the new cue type panel with it filled in, or use **New Cue Type** or **Import from Another Show** to go to the Cue Types tab. If you do not have permission to edit the show, the tab asks you to ask someone who does.

#### Moving around

At the top of the page:

- **Go to Page** opens a box to jump to a page number.
- **Prev Page** and **Next Page** move one page at a time. The current page is remembered.
- The **Find** box searches for a cue by its type and number (see [Finding a cue](#finding-a-cue)).
- **Show cues** lets you show only one cue type. **All** shows every type. The cues of other types, and their groups, are hidden while a type is chosen, but **+ Cue** stays on every line. The choice is remembered. If you add a cue of a hidden type, the filter goes back to **All** so you can see it.

This header stays in view as you scroll.

##### Cue Placement on Line Types

Cues can be attached to most line types in your script:

- **Dialogue Lines**: Standard placement for cues that occur during character speech
- **Stage Direction Lines**: Useful for cues that occur during action sequences or scene changes
- **Cue Lines**: Dedicated lines for placing cues without associated dialogue, particularly useful for cues between dialogue

Spacing lines do not support cues, as they are designed purely for visual spacing and are hidden during live shows, so they have no **+ Cue** button. If a whole line is cut, its **+ Cue** button is switched off and the cue column says **Line cut**; cues already on it can still be opened. If only part of a line is cut, you can still add cues to it.

##### Adding a Cue

Every line has a **+ Cue** button at the right of its cue column. To add a cue:

1. Click **+ Cue** on the line where the cue should happen. A card opens directly under the line, and the button reads **Adding…** while it is open.
2. Choose the **cue type**. The types you can change come first; any you cannot change are marked **View only**. If you have chosen a type in the **Show cues** filter, or used one recently, it is already chosen.
3. Check the **cue number**. DigiScript suggests the next number: the next whole number when there is room, or a decimal such as 13.5 when the cue goes between two neighbours. Type over it to use another number.
4. Click **Add LX 13.5** (it names the cue you are adding), or press **Enter**.

![](../images/config_show/cue_add_card.png)

The card also shows the **nearest cues** of the same type, above and below, so you can see where the new cue sits. The cue number can be any text up to 50 characters (for example `13.5`, `A` or `INTRO`). If the number is already used by another cue of the same type, you are warned and told which page it is on, but you can still save.

**Add and Stay Open** adds the cue, keeps the card open and offers the next number, ready to type over. This is quick for placing a run of cues on one line. Press **Esc** or **Cancel** to close the card without adding anything. Only one card is open at a time; opening another, or changing page, closes the open one.

If a cue cannot be saved, the card stays open with an error and what you typed, so you can try again.

You can use the whole page without a mouse: **+ Cue**, the cue chips, the type buttons (arrow keys move between them) and the card's buttons can all be reached with Tab, and focus returns to the button you started from when the card closes.

After adding cues, they appear as coloured buttons in the cue column next to their lines:

![](../images/config_show/cue_configuration_with_cues.png)

The colour of each cue matches the colour of its cue type (or your own colour for it, if you have set one in your user settings), and a cue always shows its type's prefix, so you do not have to rely on colour alone.

##### Editing and Deleting a Cue

Click a cue to open it in a card under its line. You can change its type and number, then click **Save Cue**, or click **Delete Cue**. Deleting asks you to confirm and removes the cue from the current script revision only; other revisions keep it. Cues cannot be moved to another line. If someone else changes the cue while your card is open and you have not typed anything, the card updates to show their version. If you have already made changes, the card keeps them and warns you that saving will replace the other change; **Use Their Version** drops your changes and shows theirs. This also applies when the other change replaces the cue with a new one, which happens the first time a cue that several script revisions share is edited. If the cue is deleted, or the line it was on is changed, the card closes and says so.

If you do not have permission to change a cue's type, clicking it shows a note naming that cue's type instead, such as **View only. You do not have permission to change LX cues.** If you cannot change any cue type, you can still look at every cue, but there is no **+ Cue** button.

##### Cue Groups

When a song or sequence has many cues on the same script line (e.g., 100 LX cues for a timecoded intro), adding them all as individual buttons becomes unworkable. **Cue Groups** solve this by bundling multiple cues into a single button with an abbreviated label such as `LX 1 - LX 100` or `LX - Music Intro`.

To create a cue group:
1. Click **+ Cue** on a line, then **Group of Cues** at the top of the card. The cue type you chose is kept.
2. Choose the **cue type** (all cues in a group share one type).
3. Add cues with **Add Range**: enter whole numbers in **From number** and **To number** (for example 15 and 26) and click **Add Range** or press **Enter**. A range can hold up to 10,000 cues, and adding another range appends to the list. **From** starts at the suggested number when it is a whole number. **Add One Cue** adds a single empty cue to fill in.
4. Reorder the cues by dragging them, or with the **‹** and **›** buttons on each cue; the order decides the first and last numbers shown in the label. Use **×** to remove a cue.
5. Optionally enter a **Group name** (up to 100 characters), such as "Storm build". If you leave it blank, the label comes from the first and last cue. The card shows how the group will look in the script.
6. Click **Add Group of 12** (it shows the number of cues).

![](../images/config_show/cue_group_card.png)

The group appears in the cue column as a button with a **dashed border**, making it visually distinct from individual cues.

Click a group to edit it in a card. You can change the name, and add, reorder or remove cues; the cue type is fixed once a group exists. **Delete Group** removes the group and all its cues after you confirm. If you have changed a group card and then try to close it, change page or open another card, DigiScript asks whether to discard your changes first.

A script line can freely mix individual cues and groups simultaneously.

##### Finding a Cue

Type a cue's type and number in the **Find** box, such as `LX 12`. After a short pause the matching cues are listed under the box, so you can see what you are about to jump to; nothing moves until you choose one. Press **Enter** or click **Find** to go straight to the cue without waiting. The search is not case-sensitive.

- If exactly one cue matches, **Enter** or **Find** opens its page, marks the line briefly and tells you where you went. While you are still typing, that one match is listed instead, so typing `LX 1` on the way to `LX 14` does not take you away from the page.
- If several cues match, they are listed with their page, act, scene and the start of their line. Use the up and down arrow keys to choose one and **Enter** to go to it, or click it. **Esc** closes the list.
- If none match, you are shown the closest numbers (**Did you mean:**), or told that no cues were found.
- If you type a number without a cue type, you are asked which type it is.

![](../images/config_show/cue_find.png)

##### During a Live Show

While a show is running, you can still add cues, but changing and deleting cues is switched off until the session ends, and a banner at the top of the page says so. Open cards update as soon as a show starts or ends.

### Cue Counts

The **Cue Counts** tab shows how many cues of each type there are in each scene, for the current script revision. Scenes run across the table, grouped under their act, in the order set on the Acts & Scenes page. Each cue type has a row with its colour, prefix and description, and a **Total**; the last row, **All cues**, totals each scene. A dash means none. The first column stays in view when the table is wide enough to scroll sideways.

![](../images/config_show/cue_counts.png)

Select a number to see the cues behind it. They are listed under the table in script order, with each cue group as one chip, so the chips normally add up to the number you selected. Select the number again to put the list away.

- **Show in Script** opens the Script Cues tab at the first of those cues, with the script filtered to that cue type. Choose **All** in the filter to see every type again.
- Selecting a cue in the list opens the script at that cue's line, without setting the filter. (A filter on a different cue type is cleared, so that the cue is visible.)

The counts update when you show the tab and while it is open, as cues are added, changed and deleted by you or anyone else. If something is not ready, the tab says what to do:

- **Cue counts need an act and scene order**: set the first act and the order of acts and scenes, then come back. **Go to Acts & Scenes** takes you there.
- **No cue types yet**: **Go to Cue Types** takes you to the Cue Types tab.
- **No cues in the script yet**: the table shows dashes and totals of 0, and **Go to Script Cues** takes you to the script.
- **Unable to load cue counts**: **Try Again** loads them again.

### Cues and Script Revisions

Cues are tied to script revisions - when you add or modify cues, the changes only affect the currently loaded revision. This allows you to maintain different cue configurations for different versions of your script.

Once you've configured your cues, you're ready to run a [Live Show](./live_show.md).