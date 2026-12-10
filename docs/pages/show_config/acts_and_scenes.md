## Configuring a Show

### Acts and Scenes

A show is made up of acts and scenes, so these are the next things to configure. Going to the **Configure Acts** tab will allow you to start this process. When you first access this page, you'll see an empty acts list:

![](../../images/config_show/acts_overview_empty.png)

#### Adding Acts

Click the **Add** button to create a new act. You'll need to provide an act name and can optionally set the **Previous Act** field to establish the correct ordering of acts in the show. You can also configure whether there is an interval after this act.

After adding acts, you'll see them listed in the acts overview:

![](../../images/config_show/acts_overview.png)

You can use the **Edit** and **Delete** buttons to manage existing acts.

#### Configuring Scenes

With the acts configured, the next step is to set up the scenes. Going to the **Configure Scenes** tab will bring up the overview page of all scenes in the show. Initially, the scene list will be empty:

![](../../images/config_show/scenes_overview_empty.png)

Click **Add** to create a new scene. When creating a scene, you must specify which **Act** it belongs to, and you should set the **Previous Scene** field to establish the correct ordering of scenes within that act.

After adding scenes, they will appear in the scenes overview:

![](../../images/config_show/scenes_overview.png)

Scenes can be edited or deleted using the corresponding buttons. The scenes table displays which act each scene belongs to and their ordering within the show.

**Note**: Once a scene has script lines (in any script revision), it cannot be moved to another act; the change is refused. Changing the order of acts and scenes can also remove crew assignments for props and scenery (see [Crew Assignments and Changes to the Running Order](./stage_management.md#crew-assignments-and-changes-to-the-running-order)).

#### What deleting removes

Deleting a scene also deletes its script lines, and the cues on them, from **every** revision of the script, together with its microphone, prop and scenery allocations and stage crew assignments. Deleting an act deletes all of its scenes in the same way, and the interval records of past show sessions for that act. A delete counts as a change to the running order, so it also removes crew assignments for the props and scenery it affects (see the link above). The running order closes up around the deleted item. None of this can be undone.

Acts and scenes cannot be deleted, reordered, moved to another act or made the first scene while the script has an unsaved draft or someone has the script open for editing or cutting. You can still add new ones.

Deleting does not renumber the script's pages: pages that only held deleted lines are left empty.
