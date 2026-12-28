## User Settings

DigiScript provides personal settings that each user can configure for their own account. These settings are accessed by clicking on your username in the top-right navigation bar and are organized into six tabs: About, Settings, Stage Direction Styles, Cue Colour Preferences, Change Password, and API Tokens.

DigiScript also remembers the number of **Rows per page** you choose for each paginated table, and a change made in another tab or on another device also applies to the tables you already have open. If the choice cannot be saved, the table still changes, and a warning tells you that it was not remembered.

### About

The About tab displays information about your user account, including your username and assigned roles.

![](../images/user_settings/about_tab.png)

### Settings

The Settings tab allows you to configure personal preferences for your DigiScript experience:

![](../images/user_settings/settings_tab.png)

Press **Submit** to save. Only the settings you have changed are saved.

If your settings are saved somewhere else while you are editing, for example in another tab or on another device, the form updates to match. Fields you have changed but not yet submitted keep your value, even if that field was also changed elsewhere: **Submit** saves your value, and **Reset** shows the newer saved one.

Settings are also loaded again when DigiScript reconnects to the server, so changes saved while it was disconnected are picked up in the same way.

If your settings could not be loaded, the tab shows an error in place of the form, so that the stored values cannot be overwritten. DigiScript keeps trying to load them in the background, or you can press **Retry**. Until they load, DigiScript uses the default settings, so script autosave is on and the current cue footer is shown, even if you have turned them off.

#### Script Autosave

Configure the script autosave interval to automatically save your script changes while editing. You can set the autosave interval in minutes, or disable autosave entirely if you prefer manual saves.

#### Cue Position

Choose whether cues are displayed on the left or right side of the script during live shows. This allows you to customize the layout to match your workflow or screen arrangement.

#### Sort Characters by Most Recently Used

When enabled, the character and character group dropdown menus in the script editor are reordered so that the characters you have used most frequently appear at the top. The ordering is based on how many times you have selected each character across the last 5 pages you have edited, so characters that appear heavily in the current scene naturally rise to the top.

This setting is particularly useful when entering a scene with a known cast, as it reduces the need to scroll through the full character list. The ordering updates automatically as you make selections and resets when you load a different show.

#### Use Combined Character/Group Dropdown

When enabled, the separate Character and Character Group dropdowns in the script editor are merged into a single dropdown with two clearly labelled sections — **Characters** and **Character Groups**. Selecting an entry from either section automatically clears the other field, so you can switch freely between assigning a line to an individual character or a group.

When combined with the **Sort Characters by Most Recently Used** setting, each section is independently sorted by frequency so your most-used characters appear at the top of their respective section.

### Stage Direction Styles

DigiScript allows you to customize how stage directions appear in the script with personal colour and style preferences:

![](../images/user_settings/stage_direction_styles_tab.png)

#### Default Stage Direction Style

Stage direction lines with no specific style assigned use a default appearance (dark blue background with italic text). You can override this default to use any background and text colour that works best for you — this is especially useful for accessibility or colour blindness needs.

To customize the default style:

1. Click the **Customise** button in the **Default Stage Direction Style** section
2. Use the **Background Colour** picker to choose your preferred background colour
3. Optionally enable **Override text colour** and pick a custom text colour
4. A live preview updates as you make changes
5. Click **OK** to save. Only the colours you have changed are saved.

To revert to the original dark blue default, click **Reset to Default**.

As on the **Settings** tab, if your settings could not be loaded, this section shows an error and a **Retry** button in place of the style preview and the **Customise** and **Reset to Default** buttons.

#### Per-Style Overrides

You can also override the colour and font style choices for specific named stage direction styles. This is useful when you need different visual contrast for particular style categories without affecting others.

Click **New Override** to select a named style and configure your personal override for it. Use **Edit** or **Delete** on existing rows to manage your overrides.

### Cue Colour Preferences

DigiScript allows you to personalize the colours of cue buttons to meet your accessibility needs without affecting other users:

![](../images/user_settings/cue_colour_preferences_tab.png)

This feature is particularly useful for:
- Users with colour blindness or visual impairments
- Adapting to different lighting conditions (bright stage lights, dark control booths)
- Personal colour preferences for better readability and contrast

#### Creating a Cue Colour Override

1. Click the **New Override** button
2. Select the cue type you want to customize from the dropdown menu
3. Use the colour picker to choose your preferred colour
4. Preview how the cue button will look with your selected colour
5. Click **OK** to save the override

Each cue type can have one override. To change its colour, edit the existing override.

The preview shows the cue button with automatic text colour adjustment to ensure readability - the text colour is automatically calculated to provide optimal contrast against your chosen background colour.

#### Managing Your Overrides

- **Edit**: Modify the colour of an existing override
- **Delete**: Remove an override and revert to the show's default cue colour

**Note**: These colour overrides are personal to your account only. Other users will continue to see the show's default cue colours. Your overrides apply in both the live performance view and the configuration views.

### Change Password

Change your own account password from this tab, without needing an admin reset:

![](../images/user_settings/change_password_tab.png)

Enter your **Current Password**, then a **New Password** (8–72 characters) and confirmation, and click **Change Password** to apply it immediately.

### API Tokens

API tokens allow external applications to authenticate with DigiScript and perform actions on your behalf:

![](../images/user_settings/api_token_tab.png)

#### Generating an API Token

1. Click the **Generate Token** button
2. A new token will be created and displayed
3. **Important**: Copy this token immediately - for security reasons, you won't be able to view it again after leaving this page

#### Managing Tokens

- **Regenerate**: Creates a new token, invalidating the previous one
- **Revoke**: Permanently removes the token and prevents it from being used

If DigiScript cannot tell whether you have a token, for example because the server cannot be reached, it shows a **Retry** button instead of offering to generate one.

Tokens are sent unchanged in the `X-API-Key` header. DigiScript stores only a one-way hash of the token. Tokens created by earlier versions of DigiScript keep working and are upgraded to the new storage format automatically the first time they are used.

API tokens should be treated like passwords and kept secure. If you believe a token has been compromised, regenerate or revoke it immediately.