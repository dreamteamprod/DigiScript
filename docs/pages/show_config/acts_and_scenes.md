## Configuring a Show

### Acts and Scenes

A show is made up of acts and scenes, so these are the next things to configure. Going to the **Configure Acts** tab will allow you to start this process. When you first access this page, you'll see an empty acts list:

![](../../images/config_show/acts_overview_empty.png)

#### Adding Acts

Click the **Add** button to create a new act. You'll need to provide an act name and can optionally set the **Previous Act** field to establish the correct ordering of acts in the show. You can also configure whether there is an interval after this act.

After adding acts, you'll see them listed in the acts overview:

![](../../images/config_show/acts_overview.png)

You can use the **Edit** and **Delete** buttons to manage existing acts.

An act can't be deleted while the script has lines in it or in any of its scenes. This includes lines in older [script revisions](../script_config.md), and the message names the revisions which have them.

To delete such an act, the lines first have to be deleted, or moved with **Move to Scene** in the script editor, in each revision which has them. **Move to Scene** works on one page at a time, and only offers acts between that of the line before your selection and that of the line after it. You can only edit the current revision, so load each one in turn on the **Revisions** tab, or delete the revisions you no longer need. The first revision can't be deleted.

An act also can't be deleted while anyone is editing the script [collaboratively](../script_config.md), or while there is an unsaved draft. Save or discard the changes and stop editing first.

When you delete an act, its scenes are deleted with it and the acts on either side of it are joined up. If it was the [first act](./first_act.md), the next one takes its place. If the order was broken and two acts followed the deleted one, check the order of the acts, and set the first act if it is now empty.

The show's first act can't be given a **Previous Act**. To move another act in front of it:

1. Edit the act you are moving and clear its **Previous Act**.
2. [Make it the first act](./first_act.md).
3. If an act followed it, edit that one and set its **Previous Act** to the act the moved one used to follow.
4. Edit the old first act and set its **Previous Act** to the moved act.

When upgrading, DigiScript repairs act and scene orders where two entries followed the same one. Each branch is kept together and they are joined one after another, oldest first. It also moves a first act or scene back to the start of its order, and removes one which belongs to another show or act, or is part of an order which loops. If you have edited acts or scenes in an earlier version, check the order on the Acts & Scenes page and the first act on the show config page.

#### Configuring Scenes

With the acts configured, the next step is to set up the scenes. Going to the **Configure Scenes** tab will bring up the overview page of all scenes in the show. Initially, the scene list will be empty:

![](../../images/config_show/scenes_overview_empty.png)

Click **Add** to create a new scene. When creating a scene, you must specify which **Act** it belongs to, and you should set the **Previous Scene** field to establish the correct ordering of scenes within that act.

After adding scenes, they will appear in the scenes overview:

![](../../images/config_show/scenes_overview.png)

Scenes can be edited or deleted using the corresponding buttons. The scenes table displays which act each scene belongs to and their ordering within the show.

As with acts, a scene can't be deleted while any script revision has lines in it, or while the script is being edited collaboratively or has an unsaved draft.

When you delete a scene, the scenes on either side of it are joined up. If it was its act's first scene, the next one takes its place. If the order was broken and two scenes followed the deleted one, check the **First Scene** table and set the act's first scene if it is empty. Then edit any scene that is still out of order and set its **Previous Scene**.

You can move a scene to a different act by editing it and changing its **Act**. The scenes on either side of it in the old act are joined up, and if it was that act's first scene, the next one takes its place. In the new act it goes after the **Previous Scene** you choose. If you leave **Previous Scene** empty, it goes at the end of the new act, or becomes its first scene if the act has none. If the new act's scene order loops back on itself or leads into another act, there is no end to add it to and the move is refused: choose a **Previous Scene**, or repair that act's order first.

Changing **Previous Act** or **Previous Scene** doesn't move any script lines, so a change which would make the order say the opposite of the script is refused: if any script revision has lines in scene A before lines in scene B, B can't be put before A (the same goes for acts). The message names the two and the revisions which have them that way; to allow the change, load each of those revisions and move the lines. Where the script itself goes both ways, for example from A to B and back again, or two revisions disagree, no order could match it, so either is allowed.

Changing **Previous Act** or **Previous Scene** is also refused while someone is editing the script or there is an unsaved draft. Renaming is not affected.

An act's first scene can't be given a **Previous Scene** within the same act. To move another scene in front of it:

1. Edit the scene you are moving and clear its **Previous Scene**.
2. Set it as the act's first scene in the **First Scene** table.
3. If a scene followed it, edit that one and set its **Previous Scene** to the scene the moved one used to follow.
4. Edit the old first scene and set its **Previous Scene** to the moved scene.

A scene can't be moved to another act while any script revision has lines in it, as the lines would keep their place in the script and leave it going back and forth between the acts. The message names the revisions which have them. The lines have to be deleted, or moved with **Move to Scene** as described above, in each of those revisions first. A scene also can't be moved while anyone is editing the script, in either editor, or while it has an unsaved draft. Save or discard the changes and stop editing first.

When upgrading, DigiScript removes links between scenes in different acts and repairs the order where it can. If you moved scenes between acts in an earlier version, check that each act has the right scene in the **First Scene** table and that the **Previous Scene** column is correct.

When upgrading, DigiScript also puts script lines back on the act of their scene, where an earlier scene move had left them on the old act. Lines which were already lost by deleting an act or scene can't be recovered.
