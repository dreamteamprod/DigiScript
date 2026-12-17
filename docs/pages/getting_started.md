## Getting started with DigiScript

When DigiScript is first loaded, you will see a page similar to the following:

![](../images/getting_started/first_look.png)

As you can see, before being able to continue you will first need to create an Administrator user.
To do this, enter a password (8 to 72 characters) and press `save`, and a new user with the username `admin` will be 
created. This screen also offers a pre-checked option to send anonymous usage telemetry — see
[Anonymous Usage Telemetry](./telemetry.md) for exactly what that means and how to opt out later.

From here, you will need to log in with the new `admin` user that has just been created. Clicking 
on the `login` button in the top right of the navigation pane will allow you to enter the `admin`
username and password from the previous step:

![](../images/getting_started/user_login.png)

> **Note:** Anyone who can reach the server before the first administrator exists can create that account, so complete this step promptly after starting a new installation, especially on a network others can reach.

For more information on how to create users for a show, see [Users and RBAC](./user_config.md).

Once the admin user has been created and you have logged in, you will see the home page with no show loaded:

![](../images/getting_started/home_no_show.png)

The first thing to do is set up a new show by going to the **System Config** navigation option, then clicking the **Setup New Show** button. This will open up a form to enter the details about your show, including the name, start date and end date:

![](../images/getting_started/create_show.png)

Now that we have a show created, we need to load this show as the current one (since DigiScript can store multiple shows in the single database). Use the **Load Show** button to achieve this:

![](../images/getting_started/load_show.png)

At this point, we've set up and loaded a new show, and we can now move on to 
[Show Configuration](../pages/show_config.md).

### Where the standalone executable keeps its data

If you run DigiScript using the downloadable executable, your database, settings, compiled scripts
and unsaved script drafts are kept in your user profile, so they survive restarts and upgrades. Your
data is in the `conf` subfolder of the location below, and logs are in the `logs` subfolder.

| Platform | Location |
|----------|----------|
| Windows | `%APPDATA%\DigiScript` |
| macOS | `~/Library/Application Support/DigiScript` |
| Linux | `~/.config/DigiScript` |
